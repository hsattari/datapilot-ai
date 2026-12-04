"""Workspace features: saved reports, metric alerts, activity log, jobs, usage and settings.

Every query is scoped by the caller's tenant (resolved server-side); IDs from other tenants return 404.
"""
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Principal, get_principal, require_admin, require_writer
from ..services import insights, mailer, quality, report_delivery
from ..services import quotas
from ..services.alerts import evaluate_alert
from ..services import aibudget
from ..services.common import audit, owned, run_plan
from ..services.planner import make_plan
from ..services.query_engine import Plan, QueryRejected

router = APIRouter(prefix="/api/v1")


# ---------------------------------------------------------------- reports
class ReportIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=1000)


@router.post("/reports", status_code=201)
def create_report(body: ReportIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    approved = {x.name: x.description for x in db.scalars(select(m.Metric).where(
        m.Metric.tenant_id == p.tenant_id, m.Metric.status == "approved"))}
    unapproved = {x.name: x.description for x in db.scalars(select(m.Metric).where(
        m.Metric.tenant_id == p.tenant_id, m.Metric.status != "approved"))}
    aibudget.bind(p.tenant_id)
    res = make_plan(body.question, approved, unapproved)
    if res.outcome == "explain":   # a "why did it change?" report: stored as a small spec, recomputed on every run
        try:
            insights.explain_change(db, p, res.metric, res.months)
        except insights.NotEnoughData as e:
            raise HTTPException(422, str(e))
        except QueryRejected as e:
            raise HTTPException(422, str(e))
        except Exception:
            raise HTTPException(422, "No approved data model is available yet. Upload and approve a dataset first.")
        r = m.Report(tenant_id=p.tenant_id, title=body.title, question=body.question,
                     plan={"intent": "explain_change", "metric": res.metric, "months": res.months}, created_by=p.user_id)
        db.add(r)
        audit(db, p, "report.created", title=body.title)
        db.commit()
        return {"id": r.id, "title": r.title}
    if res.outcome != "plan":
        raise HTTPException(422, res.message or "That question cannot be saved as a report")
    try:
        run_plan(db, p, res.plan)  # only questions that run today can be saved
    except QueryRejected as e:
        raise HTTPException(422, str(e))
    except Exception:
        raise HTTPException(422, "No approved data model is available yet. Upload and approve a dataset first.")
    r = m.Report(tenant_id=p.tenant_id, title=body.title, question=body.question, plan=res.plan.model_dump(),
                 created_by=p.user_id)
    db.add(r)
    audit(db, p, "report.created", title=body.title)
    db.commit()
    return {"id": r.id, "title": r.title}


@router.get("/reports")
def list_reports(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.Report).where(m.Report.tenant_id == p.tenant_id).order_by(m.Report.created_at.desc()))
    return [{"id": r.id, "title": r.title, "question": r.question, "created_at": r.created_at.isoformat(),
             "schedule": r.schedule, "mine": r.created_by == p.user_id} for r in rows]


@router.get("/reports/{report_id}/run")
def run_report(report_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    r = owned(db, m.Report, report_id, p.tenant_id)
    out = report_delivery.run_saved(db, p, r)
    if out["outcome"] in ("explanation", "answered"):
        audit(db, p, "report.run", report_id=r.id)
        db.commit()
    return out


class ScheduleIn(BaseModel):
    schedule: Literal["weekly", "monthly"] | None = None


@router.put("/reports/{report_id}/schedule")
def set_schedule(report_id: str, body: ScheduleIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Only the person who saved the report can have it mailed to them."""
    r = owned(db, m.Report, report_id, p.tenant_id)
    if r.created_by != p.user_id:
        raise HTTPException(403, "Only the person who saved this report can schedule it (it is e-mailed to them).")
    r.schedule = body.schedule
    audit(db, p, "report.scheduled", report_id=r.id, schedule=body.schedule)
    db.commit()
    return {"id": r.id, "schedule": r.schedule, "mail_configured": mailer.enabled()}


@router.post("/reports/{report_id}/send")
def send_now(report_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    r = owned(db, m.Report, report_id, p.tenant_id)
    if r.created_by != p.user_id:
        raise HTTPException(403, "Only the person who saved this report can have it mailed to them.")
    status = report_delivery.send_report(db, r)
    db.commit()
    if status != "sent":
        raise HTTPException(409, {"no_mail_server": "No mail server is set up, so nothing was sent.",
                                  "not_available": "The report cannot run right now, so nothing was sent."}.get(status, "Nothing was sent."))
    return {"status": "sent"}


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(report_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    r = owned(db, m.Report, report_id, p.tenant_id)
    db.delete(r)
    audit(db, p, "report.deleted", title=r.title)
    db.commit()


# ---------------------------------------------------------------- alerts
class AlertIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    metric: str = Field(min_length=1, max_length=100)
    comparison: Literal["above", "below"]
    threshold: float


def _alert_json(a: m.Alert) -> dict:
    return {"id": a.id, "name": a.name, "metric": a.metric, "comparison": a.comparison, "threshold": a.threshold,
            "last_value": a.last_value, "last_state": a.last_state,
            "last_checked_at": a.last_checked_at.isoformat() if a.last_checked_at else None}


@router.post("/alerts", status_code=201)
def create_alert(body: AlertIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    metric = db.scalar(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id, m.Metric.name == body.metric,
                                              m.Metric.status == "approved"))
    if metric is None:
        raise HTTPException(422, "Alerts can only use approved metrics")
    a = m.Alert(tenant_id=p.tenant_id, name=body.name, metric=body.metric, comparison=body.comparison,
                threshold=body.threshold, created_by=p.user_id)
    db.add(a)
    audit(db, p, "alert.created", name=body.name, metric=body.metric)
    db.commit()
    return _alert_json(a)


@router.get("/alerts")
def list_alerts(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [_alert_json(a) for a in db.scalars(select(m.Alert).where(m.Alert.tenant_id == p.tenant_id)
                                               .order_by(m.Alert.created_at))]


@router.post("/alerts/evaluate")
def evaluate_alerts(p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Check every alert against current data now (the worker also does this on a schedule)."""
    out = []
    for a in db.scalars(select(m.Alert).where(m.Alert.tenant_id == p.tenant_id).order_by(m.Alert.created_at)):
        evaluate_alert(db, p, a)
        if a.last_state == "triggered":
            audit(db, p, "alert.triggered", alert_id=a.id, value=a.last_value)
        out.append(_alert_json(a))
    db.commit()
    return {"alerts": out}


@router.delete("/alerts/{alert_id}", status_code=204)
def delete_alert(alert_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    a = owned(db, m.Alert, alert_id, p.tenant_id)
    db.delete(a)
    audit(db, p, "alert.deleted", name=a.name)
    db.commit()


# ------------------------------------------------- activity, jobs, usage
@router.get("/activity")
def activity(limit: int = 50, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """Audit trail for the workspace (admins only)."""
    limit = max(1, min(limit, 200))
    rows = db.scalars(select(m.AuditEvent).where(m.AuditEvent.tenant_id == p.tenant_id)
                      .order_by(m.AuditEvent.created_at.desc()).limit(limit))
    return [{"id": e.id, "action": e.action, "user_id": e.user_id, "detail": e.detail,
             "created_at": e.created_at.isoformat()} for e in rows]


@router.get("/jobs")
def list_jobs(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(m.IngestionJob, m.SourceFile.filename).join(m.SourceFile, m.SourceFile.id == m.IngestionJob.file_id)
                      .where(m.IngestionJob.tenant_id == p.tenant_id).order_by(m.IngestionJob.created_at.desc()).limit(50)).all()
    return [{"id": j.id, "filename": fn, "status": j.status, "attempts": j.attempts, "rows_loaded": j.rows_loaded,
             "error_category": j.error_category, "error_message": j.error_message,
             "created_at": j.created_at.isoformat()} for j, fn in rows]


@router.get("/usage")
def usage(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = p.tenant_id
    since = datetime.now(timezone.utc) - timedelta(days=30)

    def count(model, *where):
        return db.scalar(select(func.count()).select_from(model).where(model.tenant_id == t, *where)) or 0

    q30 = {o: db.scalar(select(func.count()).select_from(m.AnalyticalQuery).where(
        m.AnalyticalQuery.tenant_id == t, m.AnalyticalQuery.created_at >= since, m.AnalyticalQuery.outcome == o)) or 0
        for o in ("answered", "refusal", "clarification")}
    return {"files": count(m.SourceFile), "datasets": count(m.Dataset), "documents": count(m.Document),
            "reports": count(m.Report), "alerts": count(m.Alert),
            "rows_loaded": db.scalar(select(func.coalesce(func.sum(m.IngestionJob.rows_loaded), 0)).where(
                m.IngestionJob.tenant_id == t)) or 0,
            "questions_last_30_days": q30, "quota": quotas.snapshot(db, t)}


# ------------------------------------------------------------- settings
class SettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    timezone: str | None = Field(default=None, max_length=64)
    auto_model: bool | None = None
    require_mfa: bool | None = None
    business_description: str | None = Field(default=None, max_length=500)


@router.get("/settings")
def get_settings_(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = db.get(m.Tenant, p.tenant_id)
    return {"name": t.name, "currency": t.currency, "timezone": t.timezone, "auto_model": t.auto_model,
            "require_mfa": t.require_mfa, "business_description": t.business_description or "", "your_role": p.role}


@router.patch("/settings")
def update_settings(body: SettingsIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    t = db.get(m.Tenant, p.tenant_id)
    if body.timezone is not None:
        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "Unknown time zone")
        t.timezone = body.timezone
    if body.name is not None:
        t.name = body.name
    if body.currency is not None:
        t.currency = body.currency
    if body.auto_model is not None:
        t.auto_model = body.auto_model
    if body.require_mfa is not None:
        if body.require_mfa:
            me_ = db.get(m.User, p.user_id)
            sso = db.scalar(select(m.UserIdentity.id).where(m.UserIdentity.user_id == p.user_id))
            if not me_.mfa_enabled and not sso:
                raise HTTPException(422, "Turn on two-step sign-in for your own account first, so you are not locked out")
        t.require_mfa = body.require_mfa
    if body.business_description is not None:
        t.business_description = body.business_description.strip() or None
    audit(db, p, "settings.updated", **body.model_dump(exclude_none=True, exclude={"business_description"}),
          business_description_changed=body.business_description is not None)
    db.commit()
    return {"name": t.name, "currency": t.currency, "timezone": t.timezone, "auto_model": t.auto_model,
            "require_mfa": t.require_mfa, "business_description": t.business_description or ""}


# ---------------------------------------------------------------- data-quality thresholds
@router.get("/quality-rules")
def get_quality_rules(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {"settings": quality.rules_for(db.get(m.Tenant, p.tenant_id)), "defaults": quality.DEFAULTS,
            "note": "Changes apply to files and models built from now on; earlier results are not recalculated."}


@router.put("/quality-rules")
def put_quality_rules(body: dict, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        cfg = quality.validate_rules(body)
    except quality.RulesInvalid as e:
        raise HTTPException(422, str(e)) from None
    t = db.get(m.Tenant, p.tenant_id)
    old = quality.rules_for(t)
    t.quality_settings = cfg
    audit(db, p, "quality_rules.updated", changed={k: [old[k], cfg[k]] for k in cfg if old[k] != cfg[k]})
    db.commit()
    return {"settings": cfg}


@router.get("/quality-rules/custom")
def get_custom_rules(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {"rules": db.get(m.Tenant, p.tenant_id).custom_quality_rules or [], "checks": sorted(quality.CHECKS),
            "columns": sorted(quality.FACT_COLUMNS), "max": quality.MAX_CUSTOM_RULES}


@router.put("/quality-rules/custom")
def put_custom_rules(body: dict, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        rules = quality.validate_custom(body.get("rules"))
    except quality.RulesInvalid as e:
        raise HTTPException(422, str(e)) from None
    t = db.get(m.Tenant, p.tenant_id)
    t.custom_quality_rules = rules
    audit(db, p, "quality_rules.custom_updated", rules=len(rules))
    db.commit()
    return {"rules": rules}


@router.post("/quality-rules/custom/test")
def test_custom_rules(body: dict, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Run rules against the current modelled sales without saving anything."""
    from ..services.backends import get_backend
    try:
        rules = quality.validate_custom(body.get("rules"))
    except quality.RulesInvalid as e:
        raise HTTPException(422, str(e)) from None
    if not db.scalar(select(m.Dataset.id).where(m.Dataset.tenant_id == p.tenant_id, m.Dataset.model_status == "approved").limit(1)):
        raise HTTPException(409, "Approve a sales model first: there is nothing to test the rules on yet.")
    return {"results": quality.custom_checks(rules, lambda sql: get_backend().scalar(p.tenant_id, sql))}


# ---------------------------------------------------------------- e-mail notifications

class NotificationsIn(BaseModel):
    alerts: bool | None = None
    weekly_summary: bool | None = None


@router.get("/notifications")
def get_notifications(p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    from ..services import mailer, notifications
    t = db.get(m.Tenant, p.tenant_id)
    hook = notifications.webhook_url(t)
    return {**notifications.prefs(t), "mail_configured": mailer.enabled(), "recipients": len(notifications.recipients(db, p.tenant_id)),
            "webhook": urlsplit(hook).hostname if hook else None}


@router.put("/notifications")
def put_notifications(body: NotificationsIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    from ..services import notifications
    t = db.get(m.Tenant, p.tenant_id)
    new = {**(t.notifications or {}), **notifications.prefs(t), **body.model_dump(exclude_none=True)}
    t.notifications = new
    audit(db, p, "notifications.updated", **{k: v for k, v in new.items() if k in notifications.KINDS})
    db.commit()
    return get_notifications(p, db)


class WebhookIn(BaseModel):
    url: str | None = Field(default=None, max_length=2000)


@router.put("/notifications/webhook")
def put_webhook(body: WebhookIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """A Teams / Slack incoming-webhook address. The address is a secret: sealed at rest, never returned (only its host)."""
    from ..services import netguard, notifications, secretbox
    t = db.get(m.Tenant, p.tenant_id)
    cur = dict(t.notifications or {})
    if body.url:
        try:
            netguard.check_host(*netguard.check_url(body.url.strip(), False)[1:])
        except netguard.UrlRejected as e:
            raise HTTPException(422, str(e)) from None
        cur["webhook"] = secretbox.seal("webhook", {"url": body.url.strip()})
    else:
        cur.pop("webhook", None)
    t.notifications = cur
    audit(db, p, "notifications.webhook", set=bool(body.url))
    db.commit()
    return get_notifications(p, db)


@router.post("/notifications/test")
def test_notifications(p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    """Send a test message through every configured channel (e-mail to the administrators, chat webhook)."""
    from ..services import netguard, notifications
    t = db.get(m.Tenant, p.tenant_id)
    text = f"Test message from DataPilot AI for {t.name}. If you can read this, notifications are working."
    sent = sum(1 for to in notifications.recipients(db, p.tenant_id) if mailer.send(to, f"[{t.name}] Test notification", text)) if mailer.enabled() else 0
    hook = notifications.webhook_url(t)
    posted = bool(hook and netguard.post_json(hook, {"text": text}))
    if not sent and not posted:
        raise HTTPException(409, "Nothing was sent: set up the mail server or a chat webhook first, or the destination refused the message.")
    return {"emails": sent, "webhook": posted}
