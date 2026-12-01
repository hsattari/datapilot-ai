"""Saved reports e-mailed to their creator, weekly or monthly or on request."""
from datetime import datetime, timedelta, timezone

from app import models as m
from app.db import SessionLocal
from app.services import mailer, report_delivery

from .conftest import register
from .test_insights import steady, tenant
from .test_workspace import add_viewer


def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "enabled", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


def report(client, h, q="net revenue by product", title="By product"):
    return client.post("/api/v1/reports", headers=h, json={"title": title, "question": q}).json()["id"]


def test_send_now_mails_the_creator_only_with_the_numbers(client, monkeypatch):
    sent = outbox(monkeypatch)
    h = tenant(client, steady(), org="Rep", email="creator@rep.test")
    rid = report(client, h)
    assert client.post(f"/api/v1/reports/{rid}/send", headers=h).json() == {"status": "sent"}
    to, subject, body = sent[0]
    assert to == "creator@rep.test" and subject == "Report: By product" and "Widget" in body and "Gadget" in body
    with SessionLocal() as db:
        ev = db.query(m.AuditEvent).filter_by(action="report.emailed").one()
        assert ev.detail == {"report_id": rid} and "creator@rep.test" not in str(ev.detail)


def test_schedule_is_creator_only_and_first_mail_comes_one_period_later(client, monkeypatch):
    sent = outbox(monkeypatch)
    h = tenant(client, steady(), org="Sch", email="a@sch.test")
    rid = report(client, h)
    assert client.put(f"/api/v1/reports/{rid}/schedule", headers=h, json={"schedule": "weekly"}).json()["schedule"] == "weekly"
    assert next(r for r in client.get("/api/v1/reports", headers=h).json() if r["id"] == rid)["schedule"] == "weekly"
    with SessionLocal() as db:
        assert report_delivery.run_due(db) == 0                                       # created just now
    later = datetime.now(timezone.utc) + timedelta(days=8)
    with SessionLocal() as db:
        assert report_delivery.run_due(db, later) == 1
        assert report_delivery.run_due(db, later + timedelta(days=1)) == 0           # sent a day ago
        assert report_delivery.run_due(db, later + timedelta(days=8)) == 1
    assert len(sent) == 2
    assert client.put(f"/api/v1/reports/{rid}/schedule", headers=h, json={"schedule": None}).json()["schedule"] is None
    with SessionLocal() as db:
        assert report_delivery.run_due(db, later + timedelta(days=60)) == 0
    assert client.put(f"/api/v1/reports/{rid}/schedule", headers=h, json={"schedule": "daily"}).status_code == 422


def test_other_people_cannot_schedule_or_send_someone_elses_report(client, monkeypatch):
    outbox(monkeypatch)
    h, tid = register(client, "Own", "o@own.test")
    h = tenant(client, steady(), org="Own2", email="o@own2.test")
    rid = report(client, h)
    with SessionLocal() as db:
        t = db.query(m.Tenant).filter_by(name="Own2").one().id
    vh = add_viewer(t, "v@own2.test")
    assert client.put(f"/api/v1/reports/{rid}/schedule", headers=vh, json={"schedule": "weekly"}).status_code == 403   # viewers cannot
    h2, _ = register(client, "Else", "e@else.test")
    assert client.put(f"/api/v1/reports/{rid}/schedule", headers=h2, json={"schedule": "weekly"}).status_code == 404
    assert client.post(f"/api/v1/reports/{rid}/send", headers=h2).status_code == 404


def test_no_mail_server_and_lost_access_send_nothing(client, monkeypatch):
    h = tenant(client, steady(), org="NoM", email="a@nom.test")
    rid = report(client, h)
    r = client.post(f"/api/v1/reports/{rid}/send", headers=h)
    assert r.status_code == 409 and "No mail server" in r.text
    sent = outbox(monkeypatch)
    with SessionLocal() as db:                                                        # the creator left the workspace
        rep = db.get(m.Report, rid)
        db.query(m.TenantMembership).filter_by(user_id=rep.created_by).delete()
        db.commit()
        assert report_delivery.send_report(db, rep) == "no_access"
    assert sent == []


def test_run_endpoint_is_unchanged(client):
    h = tenant(client, steady(), org="Run", email="a@runr.test")
    rid = report(client, h)
    out = client.get(f"/api/v1/reports/{rid}/run", headers=h).json()
    assert out["outcome"] == "answered" and out["rows"]
