"""URL connector: fetch a file from a web address on demand or on a schedule and hand it to the normal intake.

Only public https addresses (see netguard). The address may be a pre-signed link; it is shown to administrators and
writers of the organisation only, and audit logs record the host and path, never the query string (which may hold a
token). Optional credentials (bearer token, basic, or one custom header) are sealed at rest (services/secretbox), write-only
through the API, and sent only to the original host over https, never to a redirect target.
"""
import hashlib
import json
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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _filename(source: m.DataSource, final_url: str, ctype: str) -> str:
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
            if source.pagination:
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
