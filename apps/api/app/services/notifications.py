"""E-mail notifications to the administrators of a workspace: alert changes and the weekly summary.

Off by default (the administrator turns each on). Recipients are only members with the admin role, never free-typed
addresses, so the feature cannot be used to send mail to outsiders. Needs the SMTP settings (services/mailer); without
them nothing is sent and nothing fails. Audit records counts only, not addresses or message text.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import get_settings
from . import mailer, netguard, secretbox

KINDS = ("alerts", "weekly_summary")


def prefs(t: m.Tenant) -> dict:
    cur = t.notifications or {}
    return {k: bool(cur.get(k, False)) for k in KINDS}


def recipients(db: Session, tenant_id: str) -> list[str]:
    return sorted(db.scalars(select(m.User.email).join(m.TenantMembership, m.TenantMembership.user_id == m.User.id)
                             .where(m.TenantMembership.tenant_id == tenant_id, m.TenantMembership.role == "admin")).all())


def webhook_url(t: m.Tenant) -> str | None:
    sealed = (t.notifications or {}).get("webhook")
    got = secretbox.unseal("webhook", sealed) if sealed else None
    return got["url"] if got else None


def _deliver(db: Session, tenant_id: str, kind: str, subject: str, body: str) -> int:
    t = db.get(m.Tenant, tenant_id)
    if t is None or not prefs(t)[kind]:
        return 0
    sent = sum(1 for to in recipients(db, tenant_id) if mailer.send(to, subject, body)) if mailer.enabled() else 0
    hook = webhook_url(t)
    posted = 1 if hook and netguard.post_json(hook, {"text": f"{subject}\n\n{body}"}) else 0   # Teams and Slack both accept {"text": ...}
    if sent or posted or mailer.enabled():
        db.add(m.AuditEvent(tenant_id=tenant_id, action="notification.sent", detail={"kind": kind, "recipients": sent, "webhook": posted}))
    return sent + posted


def _link() -> str:
    base = (get_settings().app_base_url or "").rstrip("/")
    return f"\nOpen DataPilot AI: {base}/\n" if base else ""


def alert_changed(db: Session, a: m.Alert, action: str) -> int:
    t = db.get(m.Tenant, a.tenant_id)
    org = t.name if t else "your workspace"
    if action == "alert.triggered":
        subject = f"[{org}] Alert triggered: {a.name}"
        line = f"{a.name}: {a.metric} is {a.last_value:,.2f}, {a.comparison} the limit of {a.threshold:,.2f}."
    else:
        subject = f"[{org}] Alert back to normal: {a.name}"
        line = f"{a.name}: {a.metric} is now {a.last_value:,.2f}, within the limit of {a.threshold:,.2f}."
    return _deliver(db, a.tenant_id, "alerts", subject, line + "\n" + _link())


def weekly_summary(db: Session, row: m.Summary) -> int:
    c = row.content
    t = db.get(m.Tenant, row.tenant_id)
    org = t.name if t else "your workspace"
    lines = [c["headline"], "", f"Week {c['period']['start']} to {c['period']['end']}"]
    for x in c.get("metrics", []):
        lines.append(f"- {x['label']}: {x['headline']}")
    ops = c.get("operations", {})
    lines += ["", f"Files uploaded: {ops.get('files_uploaded', 0)}, questions answered: {ops.get('questions_answered', 0)}, "
                  f"alerts triggered: {ops.get('alerts_triggered', 0)}."]
    for a in c.get("attention", [])[:5]:
        lines.append(f"Needs attention: {a.get('message', a) if isinstance(a, dict) else a}")
    if c.get("caveats"):
        lines += ["", "Caveats: " + " ".join(c["caveats"][:3])]
    lines.append(_link())
    return _deliver(db, row.tenant_id, "weekly_summary", f"[{org}] Weekly summary", "\n".join(lines))
