"""Run a saved report, and e-mail it to its creator on a schedule (weekly or monthly) or on request.

The report runs as its creator with their CURRENT role in the workspace, through the same governed engine as everything
else: if they lost access, or the metric is no longer approved, they get nothing (and the schedule is left as is).
Only the creator's own address is used: no free-typed recipients.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..deps import Principal
from . import insights, mailer
from .common import run_plan
from .query_engine import Plan, QueryRejected

INTERVAL = {"weekly": timedelta(days=7), "monthly": timedelta(days=30)}
MAX_ROWS = 25


def run_saved(db: Session, p: Principal, r: m.Report) -> dict:
    """Shared by the API and the e-mail: re-checks approval, dimensions and permissions on every run."""
    if r.plan.get("intent") == "scorecard":
        from . import kpis
        return {"outcome": "scorecard", "title": r.title, **kpis.scorecard(db, p)}
    if r.plan.get("intent") == "explain_change":
        try:
            out = insights.explain_change(db, p, r.plan["metric"], int(r.plan.get("months", 1)))
        except insights.NotEnoughData as e:
            return {"outcome": "clarification", "message": str(e), "title": r.title}
        except QueryRejected as e:
            return {"outcome": "refusal", "message": str(e), "title": r.title}
        except Exception:  # noqa: BLE001
            return {"outcome": "clarification", "title": r.title, "message": "No approved data model is available for this report right now."}
        return {"outcome": "explanation", "title": r.title, **out}
    try:
        out = run_plan(db, p, Plan(**r.plan))
    except QueryRejected as e:
        return {"outcome": "refusal", "message": str(e), "title": r.title}
    except Exception:  # noqa: BLE001
        return {"outcome": "clarification", "title": r.title, "message": "No approved data model is available for this report right now."}
    return {"outcome": "answered", "title": r.title, "plan": r.plan, **out}


def _text(res: dict, org: str) -> str | None:
    if res["outcome"] == "scorecard":
        def fmt(k: dict) -> str:
            v = k.get("value")
            u = "%" if k["unit"] == "percent" else ""
            return "no figure" if v is None else f"{v:,.2f}{u}"
        words = {"on_track": "on track", "at_risk": "at risk", "off_track": "OFF TRACK", "no_data": "no data yet", "unavailable": "not available"}
        lines = [f"KPI scorecard: {res['counts']['on_track']} on track, {res['counts']['at_risk']} at risk, {res['counts']['off_track']} off track", ""]
        for k in res["kpis"]:
            tgt = f"{k['target']:,.2f}{'%' if k['unit'] == 'percent' else ''}"
            lines.append(f"- {k['name']} ({k.get('month', '')}): {fmt(k)} against {tgt} ({'higher' if k['direction'] == 'higher' else 'lower'} is better): {words[k['status']]}")
        if not res["kpis"]:
            return None
    elif res["outcome"] == "explanation":
        lines = [res["headline"], ""] + [f"- {c}" for c in res.get("caveats", [])[:4]]
    elif res["outcome"] == "answered":
        cols, rows = res["columns"], res["rows"]
        lines = [" | ".join(str(c) for c in cols)] + [" | ".join("" if v is None else str(v) for v in row) for row in rows[:MAX_ROWS]]
        if len(rows) > MAX_ROWS:
            lines.append(f"... and {len(rows) - MAX_ROWS} more rows (open the report in DataPilot AI)")
        lines += [""] + [f"Note: {c}" for c in res.get("caveats", [])[:4]]
        fr = res.get("freshness") or {}
        if fr.get("latest_order_date"):
            lines.append(f"Data up to {fr['latest_order_date']}.")
    else:
        return None   # a refusal or "no data" is not mailed as if it were a result
    return f"{org}\n\n" + "\n".join(lines) + "\n"


def send_report(db: Session, r: m.Report, now: datetime | None = None) -> str:
    """Returns 'sent', 'no_mail_server', 'no_access' or 'not_available'."""
    if not mailer.enabled():
        return "no_mail_server"
    mem = db.scalar(select(m.TenantMembership).where(m.TenantMembership.tenant_id == r.tenant_id, m.TenantMembership.user_id == r.created_by))
    user = db.get(m.User, r.created_by)
    if mem is None or user is None:
        return "no_access"
    res = run_saved(db, Principal(user_id=user.id, tenant_id=r.tenant_id, role=mem.role), r)
    text = _text(res, db.get(m.Tenant, r.tenant_id).name)
    if text is None:
        return "not_available"
    ok = mailer.send(user.email, f"Report: {r.title}", text)
    if ok:
        r.last_sent_at = now or datetime.now(timezone.utc)
        db.add(m.AuditEvent(tenant_id=r.tenant_id, user_id=user.id, action="report.emailed", detail={"report_id": r.id}))
    return "sent" if ok else "no_mail_server"


def run_due(db: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    n = 0
    for r in db.scalars(select(m.Report).where(m.Report.schedule.is_not(None))).all():
        last = r.last_sent_at
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last is not None and now - last < INTERVAL.get(r.schedule, timedelta(days=7)):
            continue
        if last is None and r.created_at is not None:
            created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
            if now - created < INTERVAL.get(r.schedule, timedelta(days=7)):
                continue   # first mail one period after it was scheduled/created
        try:
            if send_report(db, r, now) == "sent":
                n += 1
            db.commit()
        except Exception:  # noqa: BLE001 - one report must not stop the others
            db.rollback()
    return n
