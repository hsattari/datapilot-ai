"""URL connector: fetch a file from a web address on demand or on a schedule and hand it to the normal intake.

Only public https addresses (see netguard). The address may be a pre-signed link; it is shown to administrators and
writers of the organisation only, and audit logs record the host and path, never the query string (which may hold a
token). Optional credentials (bearer token, basic, or one custom header) are sealed at rest (services/secretbox), write-only
through the API, and sent only to the original host over https, never to a redirect target.
"""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from . import malware, netguard, quotas, secretbox
from .storage import get_storage, safe_filename
from .validation import ALLOWED, UploadRejected, validate_upload

TYPES = {"text/csv": ".csv", "application/json": ".json", "application/x-ndjson": ".jsonl", "text/plain": ".txt",
         "application/xml": ".xml", "text/xml": ".xml",
         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx"}


class SyncFailed(Exception):
    """Safe to show to the person."""


def redact(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.hostname}{u.path}"[:300]


def seal_credential(kind: str, *, token: str = "", username: str = "", password: str = "", header: str = "", value: str = "") -> tuple[str, str]:
    """Returns (sealed, hint). Raises ValueError for unusable input."""
    import base64
    import re
    if kind == "bearer" and token:
        h, hint = {"Authorization": f"Bearer {token}"}, "Bearer token"
    elif kind == "basic" and username and password:
        h, hint = {"Authorization": "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()}, f"Basic ({username})"
    elif kind == "header" and header and value:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,60}", header) or header.lower() in {"host", "content-length", "connection", "transfer-encoding"}:
            raise ValueError("That header name is not allowed.")
        h, hint = {header: value}, f"Header {header}"
    else:
        raise ValueError("Fill in every field for the chosen kind of credential.")
    if any(c in v for v in h.values() for c in "\r\n"):
        raise ValueError("Credentials cannot contain line breaks.")
    return secretbox.seal("connector", {"headers": h}), hint


def _auth_headers(source: m.DataSource) -> dict | None:
    if not source.credential_enc:
        return None
    got = secretbox.unseal("connector", source.credential_enc)
    if got is None:
        raise SyncFailed("The saved credentials can no longer be read (the encryption key changed). Enter them again.")
    return got["headers"]


MAX_PAGES = 50


def validate_pagination(raw: dict | None) -> dict | None:
    """A paginated JSON API: where the records are and how to get the next page. Nothing is evaluated, only named."""
    import re
    if raw is None:
        return None
    ident = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,59}$")
    kind = raw.get("type")
    if kind not in ("next_url", "page", "cursor") or set(raw) - {"type", "records_field", "next_field", "param", "start", "cursor_field", "max_pages"}:
        raise ValueError("Pagination type is next_url, page or cursor.")
    rf = raw.get("records_field", "")
    if rf and not ident.match(rf):
        raise ValueError("records_field must be a plain field name (use dots for nested, e.g. data.items).")
    out = {"type": kind, "records_field": rf, "max_pages": int(raw.get("max_pages", 20))}
    if not 1 <= out["max_pages"] <= MAX_PAGES:
        raise ValueError(f"max_pages must be between 1 and {MAX_PAGES}.")
    if kind == "next_url":
        out["next_field"] = raw.get("next_field", "next")
        if not ident.match(out["next_field"]):
            raise ValueError("next_field must be a plain field name.")
    else:
        out["param"] = raw.get("param", "page" if kind == "page" else "cursor")
        if not ident.match(out["param"]):
            raise ValueError("param must be a plain name.")
        if kind == "page":
            out["start"] = int(raw.get("start", 1))
            if not 0 <= out["start"] <= 1:
                raise ValueError("start is 0 or 1.")
        else:
            out["cursor_field"] = raw.get("cursor_field", "next_cursor")
            if not ident.match(out["cursor_field"]):
                raise ValueError("cursor_field must be a plain field name.")
    return out


def _dig(obj, path: str):
    for part in [x for x in path.split(".") if x]:
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def _with_param(url: str, name: str, value) -> str:
    u = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k != name] + [(name, str(value))]
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))


def fetch_paged(source: m.DataSource, cfg, transport, headers) -> netguard.Fetched:
    """Walk the pages (each page goes through the same address checks and size cap) and return the records as JSON lines."""
    pg = source.pagination
    url, records, total, pages = source.url, [], 0, 0
    page_no, seen = pg.get("start", 1), set()
    if pg["type"] == "page":
        url = _with_param(url, pg["param"], page_no)
    while pages < pg["max_pages"]:
        if url in seen:
            break                                    # a server that loops back to a page it already sent
        seen.add(url)
        got = netguard.fetch(url, max_bytes=cfg.max_upload_mb * 1024 * 1024 - total, timeout=cfg.connector_timeout_seconds,
                             allow_http=cfg.connector_allow_http, transport=transport, auth_headers=headers)
        total += len(got.data)
        pages += 1
        try:
            doc = json.loads(got.data)
        except ValueError:
            raise SyncFailed(f"Page {pages} is not valid JSON.") from None
        recs = doc if isinstance(doc, list) and not pg["records_field"] else _dig(doc, pg["records_field"]) if pg["records_field"] else None
        if not isinstance(recs, list):
            raise SyncFailed(f"Page {pages}: could not find a list of records" + (f" in '{pg['records_field']}'." if pg["records_field"] else "; set records_field."))
        if not recs:
            break
        records += [r for r in recs if isinstance(r, dict)]
        if pg["type"] == "next_url":
            nxt = _dig(doc, pg["next_field"]) if isinstance(doc, dict) else None
            if not nxt or not isinstance(nxt, str):
                break
            from urllib.parse import urljoin
            url = urljoin(url, nxt)
            if urlsplit(url).netloc.lower() != urlsplit(source.url).netloc.lower():
                raise SyncFailed("The API pointed to a page on a different server; that is not followed (credentials stay with one server).")
        elif pg["type"] == "page":
            page_no += 1
            url = _with_param(source.url, pg["param"], page_no)
        else:
            cur = _dig(doc, pg["cursor_field"]) if isinstance(doc, dict) else None
            if cur in (None, ""):
                break
            url = _with_param(source.url, pg["param"], cur)
    if not records:
        raise SyncFailed("The API returned no records.")
    body = "\n".join(json.dumps(r, separators=(",", ":"), default=str) for r in records).encode()
    return netguard.Fetched(body, source.url, "application/x-ndjson")


# ------------------------------------------------------------------------------------------------ PostgreSQL source
# The customer's own database, read with a read-only user they create. Safeguards: the host must be public (checked now and
# again at every connection, and the connection goes to the checked address so a changed DNS answer cannot redirect it),
# TLS is required, the session is read-only with a statement timeout, only one SELECT is accepted, and the result is capped
# by the same size limit as an upload. The password is sealed at rest and never returned.
DB_TIMEOUT_MS = 30_000
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
_DENY = ("Into", "Command", "Insert", "Update", "Delete", "Create", "Drop", "Alter", "Copy", "Lock", "Merge", "TruncateTable", "Set", "Use", "Transaction")


def validate_query(raw: str) -> str:
    """A table name (schema.table) or exactly one read-only SELECT. Returns the SQL to run."""
    import sqlglot
    from sqlglot import exp
    raw = (raw or "").strip().rstrip(";").strip()
    if not raw or len(raw) > 5000:
        raise ValueError("Give a table name or a SELECT query (up to 5000 characters).")
    parts = raw.split(".")
    if len(parts) <= 2 and all(_IDENT.match(x) for x in parts):
        return "SELECT * FROM " + ".".join('"' + x + '"' for x in parts)
    try:
        trees = sqlglot.parse(raw, dialect="postgres")
    except sqlglot.errors.ParseError as e:
        raise ValueError(f"That query could not be read: {str(e)[:120]}") from None
    if len(trees) != 1 or trees[0] is None or not isinstance(trees[0], (exp.Select, exp.Union)):
        raise ValueError("Only a single SELECT query is allowed.")
    for node in trees[0].walk():
        n = node[0] if isinstance(node, tuple) else node
        if type(n).__name__ in _DENY:
            raise ValueError(f"A read-only SELECT is needed ({type(n).__name__.upper()} is not allowed).")
    return raw


def validate_database(raw: dict, existing: dict | None = None) -> dict:
    host = str(raw.get("host", "")).strip().lower()
    if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", host):
        raise ValueError("Enter the server address (a host name or public IP address).")
    try:
        port = int(raw.get("port", 5432))
    except (TypeError, ValueError):
        raise ValueError("The port must be a number.") from None
    if not 1024 <= port <= 65535 and port != 5432:
        raise ValueError("The port must be between 1024 and 65535.")
    db = str(raw.get("database", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.$-]{1,63}", db):
        raise ValueError("Enter the database name.")
    netguard.check_host(host, port)          # raises UrlRejected for private, loopback and metadata addresses
    return {"engine": "postgresql", "host": host, "port": port, "database": db, "query": validate_query(raw.get("query", ""))}


def seal_db_login(username: str, password: str) -> tuple[str, str]:
    if not username or not password or len(username) > 100 or len(password) > 500 or any(c in username + password for c in "\r\n\x00"):
        raise ValueError("Enter the database user name and password.")
    return secretbox.seal("connector", {"db": {"username": username, "password": password}}), f"Database user {username}"


def _run_query(params: dict, sql: str):
    """Default driver (psycopg2). Yields the column names, then lists of rows. Replaced in tests."""
    import psycopg2
    conn = psycopg2.connect(host=params["host"], hostaddr=params.get("hostaddr"), port=params["port"], dbname=params["database"],
                            user=params["username"], password=params["password"], sslmode=params.get("sslmode", "require"),
                            connect_timeout=10, application_name="DataPilotAI-sync",
                            options=f"-c statement_timeout={DB_TIMEOUT_MS} -c default_transaction_read_only=on")
    try:
        conn.set_session(readonly=True, autocommit=False)
        cur = conn.cursor(name="dp_sync")                      # server-side cursor: rows stream, nothing is loaded at once
        cur.itersize = 2000
        cur.execute(sql)
        first = cur.fetchmany(2000)
        yield [d[0] for d in cur.description]
        batch = first
        while batch:
            yield batch
            batch = cur.fetchmany(2000)
    finally:
        conn.rollback()
        conn.close()


def fetch_database(source: m.DataSource, cfg) -> netguard.Fetched:
    sealed = secretbox.unseal("connector", source.credential_enc) if source.credential_enc else None
    login = (sealed or {}).get("db")
    if not login:
        raise SyncFailed("The saved database login can no longer be read. Enter the user name and password again.")
    c = source.db_config
    try:
        ip = netguard.check_host(c["host"], c["port"])     # checked again now: DNS may have changed since it was saved
    except netguard.UrlRejected as e:
        raise SyncFailed(str(e)) from None
    sql = validate_query(c["query"])
    out, limit, size = io.StringIO(), cfg.max_upload_mb * 1024 * 1024, 0
    w = csv.writer(out, lineterminator="\n")
    try:
        gen = _run_query({**c, **login, "hostaddr": ip}, sql)
        w.writerow(next(gen))
        for batch in gen:
            for row in batch:
                w.writerow(["" if v is None else (v.isoformat() if hasattr(v, "isoformat") else v) for v in row])
            size = out.tell()
            if size > limit:
                raise SyncFailed(f"The query returned more than {cfg.max_upload_mb} MB. Add a WHERE or LIMIT, or select only the columns you need.")
    except SyncFailed:
        raise
    except Exception as e:  # noqa: BLE001 - driver errors carry host/user details; show a short, safe reason
        text = str(e).lower()
        reason = ("the server refused the user name or password" if "password authentication" in text or "authentication failed" in text
                  else "the query took longer than 30 seconds" if "statement timeout" in text or "canceling statement" in text
                  else "the server did not answer (check the address, port and that it allows connections from the internet)" if "timeout expired" in text or "could not connect" in text or "connection refused" in text
                  else "the query was rejected by the database (check the table or column names)" if "does not exist" in text or "syntax error" in text
                  else "see the server log for details")
        raise SyncFailed(f"Could not read from the database: {reason}.") from None
    return netguard.Fetched(out.getvalue().encode(), f"postgresql://{c['host']}:{c['port']}/{c['database']}", "text/csv")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _filename(source: m.DataSource, final_url: str, ctype: str) -> str:
    if source.db_config:
        return safe_filename(f"{source.name}.csv")
    if source.pagination:
        return safe_filename(f"{source.name}.jsonl")
    from pathlib import PurePosixPath
    base = PurePosixPath(urlsplit(final_url).path).name
    if base and PurePosixPath(base).suffix.lower() in ALLOWED:
        return safe_filename(base)
    ext = TYPES.get(ctype)
    if ext is None:
        raise SyncFailed(f"The server sent '{ctype or 'unknown'}' and the address has no file extension; "
                         f"use an address ending in one of {sorted(ALLOWED)}.")
    return safe_filename(f"{source.name}{ext}")


def _event(db: Session, source: m.DataSource, action: str, **detail) -> None:
    db.add(m.AuditEvent(tenant_id=source.tenant_id, user_id=None, action=action,
                        detail={"source_id": source.id, "address": redact(source.url or ""), **detail}))


def sync(db: Session, source: m.DataSource, *, transport: httpx.BaseTransport | None = None) -> dict:
    """Fetch now. Returns {status: 'queued'|'unchanged', ...}; raises SyncFailed. Always records the outcome."""
    cfg = get_settings()
    try:
        if not source.url:
            raise SyncFailed("This data source has no web address.")
        quotas.enforce(db, source.tenant_id, "uploads")
        quotas.enforce(db, source.tenant_id, "rows")
        try:
            if source.db_config:
                got = fetch_database(source, cfg)
            elif source.pagination:
                got = fetch_paged(source, cfg, transport, _auth_headers(source))
            else:
                got = netguard.fetch(source.url, max_bytes=cfg.max_upload_mb * 1024 * 1024,
                                     timeout=cfg.connector_timeout_seconds, allow_http=cfg.connector_allow_http,
                                     transport=transport, auth_headers=_auth_headers(source))
        except netguard.UrlRejected as e:
            raise SyncFailed(str(e)) from None
        name = _filename(source, got.final_url, got.content_type)
        try:
            validate_upload(name, got.data, cfg.max_upload_mb)
        except UploadRejected as e:
            raise SyncFailed(str(e)) from None
        if malware.enabled():
            try:
                verdict = malware.scan_bytes(got.data)
            except malware.ScannerUnavailable:
                if not cfg.malware_scan_fail_open:
                    raise SyncFailed("File scanning is temporarily unavailable; nothing was stored.") from None
            else:
                if verdict.status == "infected":
                    raise SyncFailed("The file was rejected by the malware scan and was not stored.")
        sha = hashlib.sha256(got.data).hexdigest()
        last = db.scalar(select(m.SourceFile).where(m.SourceFile.tenant_id == source.tenant_id,
                                                    m.SourceFile.source_id == source.id)
                         .order_by(m.SourceFile.created_at.desc()))
        source.last_sync_at, source.last_sync_error = _now(), None
        if last is not None and last.sha256 == sha:
            _event(db, source, "source.sync_unchanged", sha256=sha)
            db.commit()
            return {"status": "unchanged", "sha256": sha, "file_id": last.id}
        version = 1 + (db.scalar(select(m.SourceFile.version).where(
            m.SourceFile.tenant_id == source.tenant_id, m.SourceFile.source_id == source.id,
            m.SourceFile.filename == name).order_by(m.SourceFile.version.desc())) or 0)
        sf = m.SourceFile(tenant_id=source.tenant_id, source_id=source.id, filename=name, sha256=sha,
                          size_bytes=len(got.data), storage_key="", version=version)
        db.add(sf)
        db.flush()
        sf.storage_key = f"tenants/{source.tenant_id}/{source.id}/{sf.id}/{name}"
        get_storage().put(sf.storage_key, got.data)
        job = m.IngestionJob(tenant_id=source.tenant_id, file_id=sf.id)
        db.add(job)
        _event(db, source, "source.sync_accepted", file_id=sf.id, sha256=sha, bytes=len(got.data))
        db.commit()
        return {"status": "queued", "file_id": sf.id, "job_id": job.id, "sha256": sha, "version": version}
    except SyncFailed as e:
        db.rollback()
        source = db.get(m.DataSource, source.id)
        source.last_sync_at, source.last_sync_error = _now(), str(e)[:500]
        _event(db, source, "source.sync_failed", reason=str(e)[:300])
        db.commit()
        raise


def run_due(db: Session, now: datetime | None = None) -> int:
    """Worker: sync every source whose schedule is due. One failing source never stops the others."""
    now = now or _now()
    n = 0
    for s in db.scalars(select(m.DataSource).where(m.DataSource.url.is_not(None), m.DataSource.sync_every_hours.is_not(None))).all():
        last = s.last_sync_at
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last is not None and now - last < timedelta(hours=s.sync_every_hours):
            continue
        try:
            sync(db, s)
            n += 1
        except SyncFailed:
            n += 1
        except Exception:  # noqa: BLE001
            db.rollback()
    return n
