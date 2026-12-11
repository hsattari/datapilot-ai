"""URL connector: connect a data source to a public https address, fetch now, or on a schedule."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import models as m
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, require_writer
from ..services import connectors, netguard, ratelimit
from ..services.common import audit, owned

router = APIRouter(prefix="/api/v1")


class CredentialIn(BaseModel):
    kind: Literal["bearer", "basic", "header"]
    token: str = Field(default="", max_length=2000)
    username: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=500)
    header: str = Field(default="", max_length=60)
    value: str = Field(default="", max_length=2000)


class ConnectionIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    credential: CredentialIn | None = None   # write-only; omit to keep what is saved
    pagination: dict | None = None           # a paged JSON API: {type: next_url|page|cursor, records_field, ...}; omit for a plain file
    sync_every_hours: int | None = Field(default=None, ge=1, le=24 * 31)   # empty = only when you press Fetch now


@router.put("/data-sources/{source_id}/connection")
def set_connection(source_id: str, body: ConnectionIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    cfg = get_settings()
    try:   # fail early with the reason; the same checks run again on every fetch
        _, host, port = netguard.check_url(body.url.strip(), cfg.connector_allow_http)
        netguard.check_host(host, port)
    except netguard.UrlRejected as e:
        audit(db, p, "source.connection_rejected", source_id=s.id, address=connectors.redact(body.url.strip()), reason=str(e))
        db.commit()
        raise HTTPException(422, str(e)) from None
    if body.credential is not None:
        try:
            s.credential_enc, s.credential_hint = connectors.seal_credential(**body.credential.model_dump())
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
    try:
        s.pagination = connectors.validate_pagination(body.pagination)
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from None
    s.url, s.sync_every_hours, s.kind = body.url.strip(), body.sync_every_hours, "url"
    s.db_config = None
    s.last_sync_error = None
    audit(db, p, "source.connected", source_id=s.id, address=connectors.redact(s.url), sync_every_hours=s.sync_every_hours,
          credential=s.credential_hint)   # the kind only, never the value
    db.commit()
    return {"id": s.id, "url": s.url, "sync_every_hours": s.sync_every_hours, "credential": s.credential_hint,
            "pagination": s.pagination}


class DatabaseIn(BaseModel):
    host: str = Field(max_length=253)
    port: int = 5432
    database: str = Field(max_length=63)
    query: str = Field(max_length=5000, description="A table name (schema.table) or one SELECT query")
    username: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None, max_length=500)         # write-only; omit both to keep the saved login
    sync_every_hours: int | None = Field(default=None, ge=1, le=24 * 31)


@router.put("/data-sources/{source_id}/database")
def set_database(source_id: str, body: DatabaseIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    try:
        cfg = connectors.validate_database(body.model_dump())
        if body.username or body.password:
            sealed, hint = connectors.seal_db_login(body.username or "", body.password or "")
        elif s.db_config and s.credential_enc:
            sealed, hint = s.credential_enc, s.credential_hint
        else:
            raise ValueError("Enter the database user name and password.")
    except netguard.UrlRejected as e:
        raise HTTPException(422, str(e)) from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    s.db_config, s.credential_enc, s.credential_hint = cfg, sealed, hint
    s.url, s.sync_every_hours, s.kind, s.pagination, s.last_sync_error = f"postgresql://{cfg['host']}:{cfg['port']}/{cfg['database']}", body.sync_every_hours, "database", None, None
    audit(db, p, "source.database_connected", source_id=s.id, host=cfg["host"], database=cfg["database"], sync_every_hours=s.sync_every_hours)  # never the login or query text
    db.commit()
    return {"id": s.id, "database": {k: cfg[k] for k in ("engine", "host", "port", "database", "query")}, "login": hint, "sync_every_hours": s.sync_every_hours}


@router.get("/data-sources/{source_id}/connection")
def get_connection(source_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    return {"id": s.id, "url": s.url, "sync_every_hours": s.sync_every_hours, "credential": s.credential_hint, "pagination": s.pagination, "database": s.db_config,
            "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None, "last_sync_error": s.last_sync_error}


@router.delete("/data-sources/{source_id}/connection", status_code=204)
def remove_connection(source_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    s.url = s.sync_every_hours = s.last_sync_at = s.last_sync_error = s.credential_enc = s.credential_hint = s.pagination = s.db_config = None   # credentials go with the connection
    s.kind = "file"
    audit(db, p, "source.disconnected", source_id=s.id)
    db.commit()


@router.post("/data-sources/{source_id}/sync", status_code=202,
             dependencies=[ratelimit.by_user("sync", "rate_sync_per_minute")])
async def sync_now(source_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    if not s.url:
        raise HTTPException(409, "This data source has no web address. Connect one first.")
    try:
        return await run_in_threadpool(connectors.sync, db, s)
    except connectors.SyncFailed as e:
        raise HTTPException(422, str(e)) from None
