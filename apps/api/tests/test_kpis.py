"""Customer-defined KPIs and the scorecard."""
from .conftest import register
from .test_insights import steady, tenant
from .test_workspace import add_viewer

K = "/api/v1/kpis"


def kpi(client, h, **kw):
    body = {"name": "Revenue target", "metric": "net_revenue", "target": 250, "direction": "higher", **kw}
    return client.post(K, headers=h, json=body)


def test_kpi_status_on_track_at_risk_off_track(client):
    h = tenant(client, steady(), org="K1", email="a@k1.test")          # net revenue: 300 Jan-May, 200 in June (latest complete month)
    r = kpi(client, h, target=150)
    assert r.status_code == 201 and r.json()["status"] == "on_track" and r.json()["month"] == "2026-06" and r.json()["value"] == 200.0
    assert r.json()["previous"] == 300.0 and r.json()["change_pct"] == -33.3
    assert kpi(client, h, name="Near", target=210).json()["status"] == "at_risk"          # 200/210 = 0.95
    off = kpi(client, h, name="Far", target=400).json()
    assert off["status"] == "off_track" and off["attainment"] == 0.5
    low = kpi(client, h, name="Cost cap", target=150, direction="lower").json()
    assert low["status"] == "off_track" and low["attainment"] == 0.75
    sc = client.get(K, headers=h).json()
    assert sc["counts"]["on_track"] == 1 and sc["counts"]["off_track"] == 2 and len(sc["kpis"]) == 4
    assert len(sc["kpis"][0]["trend"]) == 6


def test_ratio_kpi_percent_and_average_order_value(client):
    h = tenant(client, steady(), org="K2", email="a@k2.test")
    # June: gross profit 50 on revenue 200 = 25%
    m = kpi(client, h, name="Gross margin", metric="gross_profit", denominator_metric="net_revenue", unit="percent", target=27).json()
    assert m["status"] == "at_risk" and m["value"] == 25.0 and m["attainment"] == round(25 / 27, 3)
    assert kpi(client, h, name="Margin strict", metric="gross_profit", denominator_metric="net_revenue", unit="percent", target=40).json()["status"] == "off_track"
    aov = kpi(client, h, name="Average order value", metric="net_revenue", denominator_metric="orders", unit="currency", target=10).json()
    assert aov["status"] == "on_track" and aov["value"] > 10


def test_validation_and_limits(client):
    h = tenant(client, steady(), org="K3", email="a@k3.test")
    assert kpi(client, h, metric="made_up").status_code == 422
    assert kpi(client, h, unit="percent").status_code == 422                          # percent needs a denominator
    assert kpi(client, h, denominator_metric="net_revenue").status_code == 422        # cannot divide by itself
    assert kpi(client, h, target="abc").status_code == 422
    assert kpi(client, h, target=float("1e30")).status_code == 422
    assert kpi(client, h, warn_ratio=0.1).status_code == 422
    assert kpi(client, h, direction="sideways").status_code == 422
    assert kpi(client, h, name="").status_code == 422
    assert kpi(client, h).status_code == 201 and kpi(client, h).status_code == 422     # duplicate name


def test_unapproved_metric_cannot_carry_a_kpi_and_updates_deletes_audit(client):
    h = tenant(client, steady(), org="K4", email="a@k4.test")
    client.put("/api/v1/metrics/gross_profit/scope", headers=h, json={"default_filters": [{"field": "product", "value": "Widget"}]})   # back to needing approval
    assert kpi(client, h, name="GP", metric="gross_profit").status_code == 422
    k = kpi(client, h).json()
    up = client.put(f"{K}/{k['id']}", headers=h, json={"name": "Revenue target", "metric": "net_revenue", "target": 100, "direction": "higher"})
    assert up.status_code == 200 and up.json()["target"] == 100
    assert client.delete(f"{K}/{k['id']}", headers=h).status_code == 204
    assert client.get(K, headers=h).json()["kpis"] == []
    from app import models as m
    from app.db import SessionLocal
    with SessionLocal() as db:
        acts = [a.action for a in db.query(m.AuditEvent).filter(m.AuditEvent.action.like("kpi.%")).order_by(m.AuditEvent.created_at)]
    assert acts == ["kpi.created", "kpi.updated", "kpi.deleted"]


def test_permissions_and_isolation(client):
    h, = (tenant(client, steady(), org="K5", email="a@k5.test"),)
    from app import models as m
    from app.db import SessionLocal
    with SessionLocal() as db:
        tid = db.query(m.Tenant).filter_by(name="K5").one().id
    vh = add_viewer(tid, "v@k5.test")
    k = kpi(client, h).json()
    assert client.get(K, headers=vh).status_code == 200                                # viewers read the scorecard
    assert client.post(K, headers=vh, json={"name": "x", "metric": "net_revenue", "target": 1}).status_code == 403
    assert client.delete(f"{K}/{k['id']}", headers=vh).status_code == 403
    h2, _ = register(client, "Other", "o@k5.test")
    assert client.get(K, headers=h2).json()["kpis"] == []
    assert client.delete(f"{K}/{k['id']}", headers=h2).status_code == 404


def test_classification_hides_a_restricted_metric_from_the_viewer_not_the_scorecard(client):
    h = tenant(client, steady(), org="K6", email="a@k6.test")
    from app import models as m
    from app.db import SessionLocal
    with SessionLocal() as db:
        tid = db.query(m.Tenant).filter_by(name="K6").one().id
    kpi(client, h, name="Rev")
    client.put("/api/v1/classification", headers=h, json={"metrics": {"net_revenue": "restricted"}})
    vh = add_viewer(tid, "v@k6.test")
    row = client.get(K, headers=vh).json()["kpis"][0]
    assert row["status"] == "unavailable" and "value" not in row                       # no figure for someone who may not query it
    assert client.get(K, headers=h).json()["kpis"][0]["status"] != "unavailable"


def test_report_library_and_saved_scorecard_report_with_email(client, monkeypatch):
    from app.services import mailer
    sent = []
    monkeypatch.setattr(mailer, "enabled", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    h = tenant(client, steady(), org="Lib", email="lib@lib.test", approve_profit=False)
    lib = client.get("/api/v1/reports/library", headers=h).json()
    by = {x["key"]: x for x in lib}
    assert by["revenue_product"]["available"] is True and by["profit_product"]["available"] is False       # gross profit not approved yet
    assert by["scorecard"]["category"] == "KPIs" and len({x["key"] for x in lib}) == len(lib)
    # every library question that is available can actually be saved as a report
    for x in lib:
        if x["available"] and x["question"] and x["key"] not in ("revenue_segment", "revenue_category"):
            r = client.post("/api/v1/reports", headers=h, json={"title": x["title"], "question": x["question"]})
            assert r.status_code == 201, (x["key"], r.text)
    kpi(client, h, target=150)
    sid = client.post("/api/v1/reports/scorecard", headers=h).json()["id"]
    out = client.get(f"/api/v1/reports/{sid}/run", headers=h).json()
    assert out["outcome"] == "scorecard" and out["counts"]["on_track"] == 1
    assert client.post(f"/api/v1/reports/{sid}/send", headers=h).json() == {"status": "sent"}
    assert "KPI scorecard: 1 on track" in sent[0][2] and "Revenue target (2026-06): 200.00 against 150.00" in sent[0][2]
