"""E-mail notifications: off by default, administrators only, no mail server = nothing sent and nothing breaks."""
from datetime import datetime, timedelta, timezone

from app import models as m
from app.db import SessionLocal
from app.services import mailer, summaries
from app.services.alerts import run_due_alerts

from .conftest import register
from .test_scheduled_alerts import _alert, _setup
from .test_workspace import add_viewer

N = "/api/v1/notifications"


def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "enabled", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


def test_off_by_default_then_on(client, monkeypatch):
    sent = outbox(monkeypatch)
    h, tid = _setup(client, "Mail", "a@notify.test")
    assert client.get(N, headers=h).json() == {"alerts": False, "weekly_summary": False, "mail_configured": True, "recipients": 1, "webhook": None}
    _alert(client, h, 100)
    with SessionLocal() as db:
        run_due_alerts(db, interval_minutes=60)
    assert sent == []                                              # nothing until an administrator turns it on
    assert client.put(N, headers=h, json={"alerts": True}).json()["alerts"] is True
    _alert(client, h, 50)
    with SessionLocal() as db:
        run_due_alerts(db, interval_minutes=60, now=datetime.now(timezone.utc) + timedelta(minutes=61))
    assert len(sent) == 1 and sent[0][0] == "a@notify.test" and "Alert triggered" in sent[0][1] and "350.00" in sent[0][2]


def test_only_administrators_receive_and_manage(client, monkeypatch):
    sent = outbox(monkeypatch)
    h, tid = _setup(client, "Adm", "a@adm.test")
    vh = add_viewer(tid, "v@adm.test")
    assert client.get(N, headers=vh).status_code == 403 and client.put(N, headers=vh, json={"alerts": True}).status_code == 403
    client.put(N, headers=h, json={"alerts": True})
    _alert(client, h, 100)
    with SessionLocal() as db:
        run_due_alerts(db, interval_minutes=60)
    assert [x[0] for x in sent] == ["a@adm.test"]


def test_weekly_summary_is_emailed_once_when_enabled(client, monkeypatch):
    sent = outbox(monkeypatch)
    h, tid = _setup(client, "Wk", "a@wk.test")
    client.put(N, headers=h, json={"weekly_summary": True})
    nxt = datetime.now(timezone.utc) + timedelta(days=7)
    with SessionLocal() as db:
        assert summaries.run_weekly(db, nxt) == 1
        assert summaries.run_weekly(db, nxt) == 0
    assert len(sent) == 1 and "Weekly summary" in sent[0][1]


def test_no_mail_server_sends_nothing_and_fails_nothing(client):
    h, tid = _setup(client, "NoMail", "a@nomail.test")
    client.put(N, headers=h, json={"alerts": True})
    assert client.get(N, headers=h).json()["mail_configured"] is False
    _alert(client, h, 100)
    with SessionLocal() as db:
        assert run_due_alerts(db, interval_minutes=60) == 1


def test_audit_has_counts_not_addresses(client, monkeypatch):
    outbox(monkeypatch)
    h, tid = _setup(client, "Aud", "secret-person@aud.test")
    client.put(N, headers=h, json={"alerts": True})
    _alert(client, h, 100)
    with SessionLocal() as db:
        run_due_alerts(db, interval_minutes=60)
        ev = db.query(m.AuditEvent).filter_by(tenant_id=tid, action="notification.sent").one()
        assert ev.detail == {"kind": "alerts", "recipients": 1, "webhook": 0}


# ---- chat webhook (Teams / Slack) -----------------------------------------------------------------------------------------

def hook_outbox(monkeypatch, ok=True):
    posts = []
    monkeypatch.setattr("app.services.netguard.post_json", lambda url, payload, **kw: posts.append((url, payload)) or ok)
    monkeypatch.setattr("app.services.netguard.check_host", lambda host, port: "93.184.216.34")
    return posts


def test_webhook_is_sealed_write_only_and_receives_alerts(client, monkeypatch):
    posts = hook_outbox(monkeypatch)
    h, tid = _setup(client, "Hook", "a@hook.test")
    url = "https://contoso.webhook.office.com/webhookb2/SECRET-PART-123"
    r = client.put(f"{N}/webhook", headers=h, json={"url": url})
    assert r.status_code == 200 and r.json()["webhook"] == "contoso.webhook.office.com" and "SECRET" not in r.text
    assert "SECRET" not in client.get(N, headers=h).text
    with SessionLocal() as db:
        assert "SECRET" not in str(db.get(m.Tenant, tid).notifications)
        assert db.query(m.AuditEvent).filter_by(action="notifications.webhook").count() == 1
    client.put(N, headers=h, json={"alerts": True})
    _alert(client, h, 100)
    with SessionLocal() as db:
        run_due_alerts(db, interval_minutes=60)
    assert len(posts) == 1 and posts[0][0] == url and "Alert triggered" in posts[0][1]["text"]
    assert client.post(f"{N}/test", headers=h).json() == {"emails": 0, "webhook": True}
    assert client.put(f"{N}/webhook", headers=h, json={"url": None}).json()["webhook"] is None
    assert client.post(f"{N}/test", headers=h).status_code == 409                       # nothing configured any more


def test_webhook_refuses_unsafe_addresses_and_non_admins(client, monkeypatch):
    h, tid = _setup(client, "Hook2", "a@hook2.test")
    for bad in ("http://example.com/hook", "https://localhost/hook", "https://127.0.0.1/x", "https://169.254.169.254/latest", "ftp://x.example.com/y"):
        assert client.put(f"{N}/webhook", headers=h, json={"url": bad}).status_code == 422, bad
    vh = add_viewer(tid, "v@hook2.test")
    assert client.put(f"{N}/webhook", headers=vh, json={"url": "https://x.example.com/h"}).status_code == 403
    assert client.post(f"{N}/test", headers=vh).status_code == 403


def test_post_json_never_follows_redirects_and_checks_addresses():
    import httpx
    from app.services import netguard
    hits = []
    def h(req):
        hits.append(str(req.url))
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    assert netguard.post_json("https://hooks.example.com/x", {"text": "t"}, transport=httpx.MockTransport(h)) is False
    assert len(hits) <= 1
    assert netguard.post_json("https://127.0.0.1/x", {"text": "t"}) is False
