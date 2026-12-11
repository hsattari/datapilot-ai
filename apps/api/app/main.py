import hashlib
from typing import Annotated, Literal
from datetime import date, datetime, timezone

from starlette.concurrency import run_in_threadpool
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .db import Base, engine, get_db
from .deps import Principal, get_principal, require_admin, require_writer
from .routers.knowledge import router as knowledge_router
from .routers.auth import router as auth_router
from .routers.invitations import router as invitations_router
from .routers.kpis import router as kpis_router
from .routers.workspaces import router as workspaces_router
from .routers.workspace import router as workspace_router
from .routers.lineage import router as lineage_router
from .routers.monitoring import router as monitoring_router
from .routers.dashboards import router as dashboards_router
from .routers.connectors import router as connectors_router
from .routers.lifecycle import router as lifecycle_router
from .routers.conversations import router as conversations_router
from . import observability
from .services import ratelimit
from .schemas import ApproveIn, QuestionIn, RegisterIn, SourceIn
from .security import create_token, hash_password
from .services.backends import get_backend
from .services.common import audit, owned, preview_plan, run_plan
from .services import aibudget, answering, classification, product_analytics as product_analytics_, insights, modelling, quality, quotas, semantic, sources
from .services.planner import make_plan
from .services.query_engine import QueryRejected
from .services.storage import get_storage, safe_filename
from .services import malware
from .services.validation import UploadRejected, validate_upload

def check_production_config() -> None:
    """Fail fast rather than run a production deployment with development secrets."""
    s = get_settings()
    if s.environment.lower() == "production":
        problems = []
        if s.jwt_secret == "change-me-in-production" or len(s.jwt_secret) < 32:
            problems.append("JWT_SECRET must be set to a random value of at least 32 characters")
        if not s.mfa_encryption_key or len(s.mfa_encryption_key) < 32:
            problems.append("MFA_ENCRYPTION_KEY must be set (32+ characters, separate from JWT_SECRET)")
        if not s.rate_limit_enabled:
            problems.append("RATE_LIMIT_ENABLED must stay on in production")
        if s.malware_scan.lower() != "clamav":
            problems.append("MALWARE_SCAN must be 'clamav' in production")
        if s.malware_scan_fail_open:
            problems.append("MALWARE_SCAN_FAIL_OPEN must be off in production")
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))


app = FastAPI(title="DataPilot AI API", version="0.1.0", on_startup=[check_production_config])


@app.middleware("http")
async def security_headers(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")  # never cache tenant data
        resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    return resp


observability.install(app)
app.include_router(auth_router)
app.include_router(invitations_router)
app.include_router(kpis_router)
app.include_router(workspaces_router)
app.include_router(knowledge_router)
app.include_router(workspace_router)
app.include_router(lifecycle_router)
app.include_router(conversations_router)
app.include_router(lineage_router)
app.include_router(monitoring_router)
app.include_router(dashboards_router)
app.include_router(connectors_router)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/api/v1/tenants", status_code=201, dependencies=[ratelimit.by_ip("auth", "rate_auth_per_minute")])
def register(body: RegisterIn, db: Session = Depends(get_db)):
    if db.scalar(select(m.User).where(m.User.email == body.email.lower())):
        raise HTTPException(409, "Email already registered")
    cfg = get_settings()
    if cfg.require_consent and not body.accept_terms:
        raise HTTPException(422, "Please accept the terms and the privacy notice to create a workspace")
    tenant = m.Tenant(name=body.organisation, currency=body.currency, auto_model=cfg.auto_model_default,
                      plan=cfg.default_plan, business_description=(body.business_description or "").strip() or None)
    user = m.User(email=body.email.lower(), password_hash=hash_password(body.password))
    if body.accept_terms:
        user.consent_version, user.consent_at = cfg.terms_version, datetime.now(timezone.utc)
    db.add_all([tenant, user])
    db.flush()
    db.add(m.TenantMembership(tenant_id=tenant.id, user_id=user.id, role="admin"))
    semantic.seed_metrics(db, tenant.id)
    db.add(m.AuditEvent(tenant_id=tenant.id, user_id=user.id, action="tenant.created",
                        detail={"consent": cfg.terms_version if body.accept_terms else None}))
    db.commit()
    return {"tenant_id": tenant.id, "token": create_token(user.id)}


@app.get("/api/v1/analytics/product")
def product_analytics(p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """How this organisation is using the product: activation, time to first dashboard, retention, cost to serve."""
    return product_analytics_.tenant_metrics(db, p.tenant_id)


@app.get("/api/v1/consent")
def get_consent(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    u, cfg = db.get(m.User, p.user_id), get_settings()
    return {"current_version": cfg.terms_version, "accepted_version": u.consent_version,
            "accepted_at": u.consent_at.isoformat() if u.consent_at else None,
            "up_to_date": u.consent_version == cfg.terms_version, "required": cfg.require_consent}


@app.post("/api/v1/consent")
def accept_consent(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Record that this person accepted the current terms and privacy notice (version and time, nothing else)."""
    u, cfg = db.get(m.User, p.user_id), get_settings()
    u.consent_version, u.consent_at = cfg.terms_version, datetime.now(timezone.utc)
    audit(db, p, "consent.accepted", version=cfg.terms_version)
    db.commit()
    return {"accepted_version": u.consent_version, "accepted_at": u.consent_at.isoformat()}


@app.post("/api/v1/data-sources", status_code=201)
def create_source(body: SourceIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = m.DataSource(tenant_id=p.tenant_id, name=body.name)
    db.add(s)
    audit(db, p, "source.created", name=body.name)
    db.commit()
    return {"id": s.id, "name": s.name}


@app.post("/api/v1/data-sources/{source_id}/uploads", status_code=202,
          dependencies=[ratelimit.by_user("upload", "rate_upload_per_minute")])
async def upload(source_id: str, file: UploadFile = File(...), p: Principal = Depends(require_writer),
                 db: Session = Depends(get_db)):
    owned(db, m.DataSource, source_id, p.tenant_id)
    quotas.enforce(db, p.tenant_id, "uploads")
    quotas.enforce(db, p.tenant_id, "rows")
    cfg = get_settings()
    data = await file.read(cfg.max_upload_mb * 1024 * 1024 + 1)
    name = safe_filename(file.filename or "upload")
    try:
        validate_upload(name, data, cfg.max_upload_mb)
    except UploadRejected as e:
        audit(db, p, "upload.rejected", filename=name, reason=str(e))
        db.commit()
        raise HTTPException(422, str(e))
    scan_note = None
    if malware.enabled():
        try:
            verdict = await run_in_threadpool(malware.scan_bytes, data)
        except malware.ScannerUnavailable as e:
            if not cfg.malware_scan_fail_open:
                audit(db, p, "upload.scan_unavailable", filename=name, reason=str(e))
                db.commit()
                raise HTTPException(503, "File scanning is temporarily unavailable. Nothing was stored; please try again shortly.")
            scan_note = "skipped_scanner_unavailable"
            audit(db, p, "upload.scan_skipped", filename=name, reason=str(e))
        else:
            if verdict.status == "infected":
                audit(db, p, "upload.malware_detected", filename=name, signature=verdict.signature)
                db.commit()
                raise HTTPException(422, "The file was rejected by the malware scan and was not stored.")
    sha = hashlib.sha256(data).hexdigest()
    version = 1 + (db.scalar(select(m.SourceFile.version).where(
        m.SourceFile.tenant_id == p.tenant_id, m.SourceFile.source_id == source_id,
        m.SourceFile.filename == name).order_by(m.SourceFile.version.desc())) or 0)
    sf = m.SourceFile(tenant_id=p.tenant_id, source_id=source_id, filename=name, sha256=sha,
                      size_bytes=len(data), storage_key="", version=version)
    db.add(sf)
    db.flush()
    sf.storage_key = f"tenants/{p.tenant_id}/{source_id}/{sf.id}/{name}"
    get_storage().put(sf.storage_key, data)  # immutable raw copy (bronze)
    job = m.IngestionJob(tenant_id=p.tenant_id, file_id=sf.id)
    db.add(job)
    audit(db, p, "upload.accepted", file_id=sf.id, sha256=sha, **({"scan": scan_note} if scan_note else {}))
    db.commit()
    return {"file_id": sf.id, "job_id": job.id, "sha256": sha, "version": version}


@app.get("/api/v1/data-sources")
def list_data_sources(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.DataSource).where(m.DataSource.tenant_id == p.tenant_id)
                      .order_by(m.DataSource.created_at.desc())).all()
    out = []
    for s_ in rows:
        files = db.scalars(select(m.SourceFile).where(m.SourceFile.tenant_id == p.tenant_id,
                                                      m.SourceFile.source_id == s_.id)
                           .order_by(m.SourceFile.created_at.desc())).all()
        last = None
        if files:
            j = db.scalar(select(m.IngestionJob).where(m.IngestionJob.tenant_id == p.tenant_id,
                                                       m.IngestionJob.file_id == files[0].id))
            last = {"filename": files[0].filename, "uploaded_at": files[0].created_at.isoformat(),
                    "status": j.status if j else None}
        out.append({"id": s_.id, "name": s_.name, "kind": s_.kind, "files": len(files), "last_file": last,
                    "expected_every_days": s_.expected_every_days})
    return out


@app.delete("/api/v1/data-sources/{source_id}")
def delete_data_source(source_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Delete a source with its uploaded files and the tables built from them. Metrics, reports and dashboards stay
    (they are recalculated from what is left). Orders this source replaced in an earlier file are not restored."""
    s_ = owned(db, m.DataSource, source_id, p.tenant_id)
    name = s_.name
    try:
        counts = sources.delete_source(db, p.tenant_id, source_id)
    except sources.SourceBusy:
        raise HTTPException(409, "This source is still being processed. Try again in a minute.")
    audit(db, p, "source.deleted", name=name, **counts)
    db.commit()
    return {"deleted": True, **counts}


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    j = owned(db, m.IngestionJob, job_id, p.tenant_id)
    ds = db.scalars(select(m.Dataset).where(m.Dataset.tenant_id == p.tenant_id,
                                            m.Dataset.file_id == j.file_id)).all()
    return {"id": j.id, "status": j.status, "attempts": j.attempts, "error_category": j.error_category,
            "error_message": j.error_message, "rows_loaded": j.rows_loaded,
            "datasets": [{"id": d.id, "name": d.name, "model_status": d.model_status,
                          "auto": (d.profile.get("auto") or {}).get("status")} for d in ds]}


@app.get("/api/v1/datasets")
def list_datasets(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.Dataset).where(m.Dataset.tenant_id == p.tenant_id)).all()
    return [{"id": d.id, "name": d.name, "model_status": d.model_status, "role": d.profile.get("role"),
             "rows": d.profile.get("row_count")} for d in rows]


@app.get("/api/v1/datasets/{dataset_id}/profile")
def dataset_profile(dataset_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    d = owned(db, m.Dataset, dataset_id, p.tenant_id)
    return {"id": d.id, "name": d.name, "model_status": d.model_status, "column_mapping": d.column_mapping,
            "profile": d.profile}


@app.get("/api/v1/datasets/{dataset_id}/quality")
def dataset_quality(dataset_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    d = owned(db, m.Dataset, dataset_id, p.tenant_id)
    rows = db.scalars(select(m.QualityResult).where(
        m.QualityResult.tenant_id == p.tenant_id, m.QualityResult.dataset_id == d.id)
        .order_by(m.QualityResult.stage, m.QualityResult.rule)).all()
    results = [{"stage": r.stage, "rule": r.rule, "status": r.status, "message": r.message,
                "observed": r.observed} for r in rows]
    counts = {k: sum(1 for r in results if r["status"] == k) for k in ("pass", "warn", "fail")}
    overall = "fail" if counts["fail"] else ("warn" if counts["warn"] else "pass")
    return {"dataset_id": d.id, "overall": overall, "counts": counts, "results": results}


@app.get("/api/v1/datasets/{dataset_id}/schema-versions")
def dataset_schema_versions(dataset_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    d = owned(db, m.Dataset, dataset_id, p.tenant_id)
    cur = db.scalar(select(m.SchemaVersion).where(m.SchemaVersion.tenant_id == p.tenant_id,
                                                  m.SchemaVersion.dataset_id == d.id))
    if cur is None:
        return {"versions": []}
    rows = db.scalars(select(m.SchemaVersion).where(
        m.SchemaVersion.tenant_id == p.tenant_id, m.SchemaVersion.source_id == cur.source_id,
        m.SchemaVersion.dataset_name == cur.dataset_name).order_by(m.SchemaVersion.version)).all()
    return {"versions": [{"version": r.version, "dataset_id": r.dataset_id, "columns": r.columns,
                          "changes": r.changes, "created_at": r.created_at.isoformat()} for r in rows]}


@app.post("/api/v1/datasets/{dataset_id}/approve")
def approve_dataset(dataset_id: str, body: ApproveIn, p: Principal = Depends(require_writer),
                    db: Session = Depends(get_db)):
    d = owned(db, m.Dataset, dataset_id, p.tenant_id)
    try:
        result = modelling.build_model(db, p.tenant_id, d, body.role, body.mapping, body.replace_existing)
    except ValueError as e:
        raise HTTPException(422, str(e))
    audit(db, p, "dataset.approved", dataset_id=d.id, **{**result, "role": body.role})
    db.commit()
    return result


@app.get("/api/v1/relationships")
def relationships(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Joins between sales and approved dimension tables, with live key coverage."""
    out = []
    for role, d in modelling.approved_dimensions(db, p.tenant_id).items():
        stats = quality.relationship_stats(lambda sql: get_backend().scalar(p.tenant_id, sql), role)
        out.append({"dataset_id": d.id, "dataset": d.name, "role": role, "sales_modelled": stats is not None,
                    **(stats or {})})
    return {"relationships": out}


@app.get("/api/v1/metrics")
def list_metrics(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id)).all()
    return [{"name": x.name, "label": x.label, "description": x.description, "expression": x.expression,
             "aggregation": x.aggregation, "status": x.status, "version": x.version,
             "owner": x.owner, "unit": x.unit, "example_questions": x.example_questions or [],
             "default_filters": x.default_filters or [],
             "effective_from": x.effective_from.isoformat() if x.effective_from else None,
             "effective_to": x.effective_to.isoformat() if x.effective_to else None} for x in rows]


class MetricMeta(BaseModel):
    owner: str | None = Field(default=None, max_length=200)
    unit: Literal["currency", "count", "percent", "text"] | None = None
    example_questions: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=5)


@app.patch("/api/v1/metrics/{name}")
def update_metric_meta(name: str, body: MetricMeta, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """Owner, unit and example questions only. The definition, version and approval are not touched."""
    x = db.scalar(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id, m.Metric.name == name))
    if x is None:
        raise HTTPException(404, "Metric not found")
    x.owner, x.unit = (body.owner or "").strip() or None, body.unit
    x.example_questions = [q.strip() for q in body.example_questions if q.strip()]
    audit(db, p, "metric.metadata_updated", name=name)
    db.commit()
    return {"name": x.name, "owner": x.owner, "unit": x.unit, "example_questions": x.example_questions}


class MetricScopeFilter(BaseModel):
    field: Literal["product", "region", "customer", "category", "segment"]
    value: str = Field(min_length=1, max_length=200)


class MetricScope(BaseModel):
    default_filters: list[MetricScopeFilter] = Field(default_factory=list, max_length=3)
    effective_from: date | None = None
    effective_to: date | None = None


@app.put("/api/v1/metrics/{name}/scope")
def update_metric_scope(name: str, body: MetricScope, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """Default filters and an effective date range are PART OF THE DEFINITION: saving them raises the version and
    puts the metric back to 'requires_business_approval', so nothing changes for answers until an admin approves it."""
    if body.effective_from and body.effective_to and body.effective_from > body.effective_to:
        raise HTTPException(422, "effective_from must not be after effective_to")
    x = db.scalar(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id, m.Metric.name == name))
    if x is None:
        raise HTTPException(404, "Metric not found")
    before = {"filters": x.default_filters or [], "from": str(x.effective_from or ""), "to": str(x.effective_to or "")}
    x.default_filters = [f.model_dump() for f in body.default_filters]
    x.effective_from, x.effective_to = body.effective_from, body.effective_to
    after = {"filters": x.default_filters, "from": str(x.effective_from or ""), "to": str(x.effective_to or "")}
    changed = before != after
    if changed:
        x.version += 1
        x.status = "requires_business_approval"
    audit(db, p, "metric.scope_changed", name=name, changed=changed, version=x.version, filters=len(x.default_filters))
    db.commit()
    return {"name": x.name, "version": x.version, "status": x.status, "default_filters": x.default_filters,
            "effective_from": x.effective_from.isoformat() if x.effective_from else None,
            "effective_to": x.effective_to.isoformat() if x.effective_to else None}


class ClassificationBody(BaseModel):
    fields: dict[str, str] = Field(default_factory=dict)
    metrics: dict[str, str] = Field(default_factory=dict)


@app.get("/api/v1/classification")
def get_classification(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {**classification.load(db, p.tenant_id), "levels": classification.LEVELS, "needs_role": classification.NEEDS,
            "fields_available": classification.FIELDS}


@app.put("/api/v1/classification")
def set_classification(body: ClassificationBody, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """public/internal: everyone. confidential: analyst and admin. restricted: admin only."""
    names = {x.name for x in db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id))}
    try:
        value = classification.validate(body.model_dump(), names)
    except classification.ClassificationInvalid as e:
        raise HTTPException(422, str(e))
    db.get(m.Tenant, p.tenant_id).column_classification = value
    audit(db, p, "classification.updated", fields=len(value["fields"]), metrics=len(value["metrics"]))
    db.commit()
    return value


@app.post("/api/v1/metrics/{name}/approve")
def approve_metric(name: str, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    has_cost = any(d.model_status == "approved" and "cost_of_goods_sold" in d.column_mapping
                   for d in db.scalars(select(m.Dataset).where(m.Dataset.tenant_id == p.tenant_id)))
    try:
        metric = semantic.approve_metric(db, p.tenant_id, name, has_cost)
    except semantic.MetricInvalid as e:
        raise HTTPException(422, str(e))
    audit(db, p, "metric.approved", name=name)
    db.commit()
    return {"name": metric.name, "status": metric.status}


@app.post("/api/v1/analytics/preview", dependencies=[ratelimit.by_user("query", "rate_query_per_minute")])
def analytics_preview(body: QuestionIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """What a question WOULD run: the structured plan, the governed metric and the SQL, without executing it.
    Same planner, same hard refusals, same approval and dimension checks as /analytics/query; counts as a question."""
    quotas.enforce(db, p.tenant_id, "questions")
    approved = {x.name: x.description for x in db.scalars(select(m.Metric).where(
        m.Metric.tenant_id == p.tenant_id, m.Metric.status == "approved"))}
    unapproved = {x.name: x.description for x in db.scalars(select(m.Metric).where(
        m.Metric.tenant_id == p.tenant_id, m.Metric.status != "approved"))}
    aibudget.bind(p.tenant_id)
    res = make_plan(body.question, approved, unapproved)
    db.add(m.AnalyticalQuery(tenant_id=p.tenant_id, user_id=p.user_id, question=body.question[:1000],
                             outcome="preview" if res.outcome == "plan" else res.outcome))
    audit(db, p, f"query.preview.{res.outcome}")
    if res.outcome != "plan":
        db.commit()
        return {"outcome": res.outcome, "message": res.message, "planner": res.source}
    try:
        out = preview_plan(db, p, res.plan)
    except QueryRejected as e:
        db.commit()
        return {"outcome": "refusal", "message": str(e), "planner": res.source}
    db.commit()
    return {"outcome": "preview", "plan": res.plan.model_dump(mode="json"), "planner": res.source, **out}


@app.post("/api/v1/analytics/query", dependencies=[ratelimit.by_user("query", "rate_query_per_minute")])
def analytics_query(body: QuestionIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return answering.answer_question(db, p, body.question)


@app.get("/api/v1/insights")
def get_insights(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Month-over-month change and anomaly flags for each approved metric, from the same governed queries."""
    names = [x.name for x in db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id,
                                                              m.Metric.status == "approved").order_by(m.Metric.name))]
    return {"insights": insights.overview(db, p, names)}


@app.get("/api/v1/dashboard")
def dashboard(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Native dashboard: approved metrics only, same engine and definitions as chat answers."""
    from .services.query_engine import Plan
    tiles = []
    for x in db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id,
                                               m.Metric.status == "approved")):
        try:
            total = run_plan(db, p, Plan(intent="metric_total", metric=x.name, visualization="number"))
            trend = run_plan(db, p, Plan(intent="compare_metric_over_time", metric=x.name,
                                          dimensions=["month"], visualization="line_chart"))
        except Exception:
            continue
        tiles.append({"metric": x.name, "label": x.label, "total": total["rows"][0][0] if total["rows"] else None,
                      "trend": trend["rows"], "caveats": total["caveats"][1:]})
    return {"tiles": tiles}


@app.get("/api/v1/export/powerbi")
def export_powerbi(p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Semantic model starting point (TMSL + DAX) generated from approved metrics only."""
    from .services.powerbi import build_export
    rows = db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id)).all()
    out = build_export([{"name": x.name, "label": x.label, "description": x.description,
                         "expression": x.expression, "aggregation": x.aggregation, "status": x.status,
                         "version": x.version, "default_filters": x.default_filters or [],
                         "effective_from": x.effective_from.isoformat() if x.effective_from else None,
                         "effective_to": x.effective_to.isoformat() if x.effective_to else None} for x in rows])
    audit(db, p, "export.powerbi", measures=len(out["model_bim"]["model"]["tables"][0]["measures"]))
    db.commit()
    return out
