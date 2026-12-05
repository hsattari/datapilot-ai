"""Recommendation tracking, money impact and the simple projection."""
from .conftest import register
from .test_insights import steady, tenant
from .test_workspace import add_viewer


def recs(client, h, **q):
    return client.get("/api/v1/recommendations", headers=h, params=q).json()


def test_money_impact_is_plain_arithmetic_and_labelled(client):
    h = tenant(client, steady())
    f = next(r for r in recs(client, h)["recommendations"] if r["id"] == "gross_profit:fall")
    imp = f["impact"]
    assert imp["per_month"] == -60.0 and imp["over_12_months_if_unchanged"] == -720.0     # 110 -> 50
    assert "not a prediction" in imp["basis"] and imp["currency"]


def test_status_tracking_dismiss_hides_and_acted_is_kept(client):
    h = tenant(client, steady())
    url = "/api/v1/recommendations/gross_profit:fall/status"
    assert recs(client, h)["tracking"]["open"] >= 1
    r = client.put(url, headers=h, json={"status": "acted", "note": "Called the Gadget supplier"})
    assert r.status_code == 200
    f = next(x for x in recs(client, h)["recommendations"] if x["id"] == "gross_profit:fall")
    assert f["action"]["status"] == "acted" and f["action"]["note"] == "Called the Gadget supplier"
    client.put(url, headers=h, json={"status": "dismissed"})
    assert all(x["id"] != "gross_profit:fall" for x in recs(client, h)["recommendations"])
    assert any(x["id"] == "gross_profit:fall" for x in recs(client, h, include_dismissed="true")["recommendations"])
    assert recs(client, h)["tracking"]["dismissed"] == 1


def test_unknown_ids_viewers_and_other_organisations(client):
    h = tenant(client, steady())
    assert client.put("/api/v1/recommendations/nonsense:fall/status", headers=h, json={"status": "acted"}).status_code == 404
    h2, _ = register(client, "Other", "o@other.rec")
    assert client.put("/api/v1/recommendations/gross_profit:fall/status", headers=h2, json={"status": "acted"}).status_code == 404
    assert client.put("/api/v1/recommendations/gross_profit:fall/status", headers=h, json={"status": "bogus"}).status_code == 422


def test_forecast_gives_range_caveats_and_refuses_thin_history(client):
    h = tenant(client, steady())
    f = client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "months": 3}).json()
    assert [p["month"] for p in f["forecast"]] == ["2026-07", "2026-08", "2026-09"]
    assert all(p["low"] <= p["expected"] <= p["high"] for p in f["forecast"])
    assert len(f["history"]) == 6 and any("seasons" in c for c in f["caveats"])
    assert client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "months": 9}).status_code == 422
    rows = [(f"O{i}", f"2026-{mo:02d}-10", 100, 60, "Widget") for i, mo in enumerate(range(1, 4), 1)]
    h2 = tenant(client, rows, org="Thin", email="t@thin.test")
    r = client.get("/api/v1/forecast", headers=h2, params={"metric": "net_revenue"})
    assert r.status_code == 422 and "at least 6" in r.text
    assert client.get("/api/v1/forecast", headers=h, params={"metric": "nope"}).status_code == 422


def test_forecast_of_a_perfect_line_is_exact(client):
    rows = [(f"O{mo}", f"2026-{mo:02d}-10", 100 * mo, 10, "Widget") for mo in range(1, 9)]
    h = tenant(client, rows, org="Line", email="l@line.test")
    f = client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "months": 2}).json()
    assert f["trend_per_month"] == 100.0 and f["forecast"][0]["expected"] == 800.0 and f["forecast"][0]["low"] == 800.0


def test_seasonal_forecast_repeats_the_yearly_pattern_and_scales_it(client):
    # 24 months: every month of 2025 is 100 except December (400); 2026 is exactly 10% higher
    rows = []
    for yr, f in ((2025, 1.0), (2026, 1.1)):
        for mo in range(1, 13):
            rows.append((f"O{yr}{mo}", f"{yr}-{mo:02d}-10", (400 if mo == 12 else 100) * f, 10, "Widget"))
    rows.append(("LAST", "2027-01-10", 1, 0, "Widget"))      # makes December 2026 a complete month
    h = tenant(client, rows, org="Sea", email="s@sea.test")
    f = client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "months": 2}).json()
    assert f["method"].startswith("seasonal") and [p["month"] for p in f["forecast"]] == ["2027-01", "2027-02"]
    assert [round(p["expected"], 2) for p in f["forecast"]] == [121.0, 121.0]     # Jan/Feb 2026 were 110, scaled by +10%
    assert any("pattern" in c for c in f["caveats"])
    lin = client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "months": 2, "method": "linear"}).json()
    assert lin["method"].startswith("linear")


def test_seasonal_needs_24_months_and_method_is_validated(client):
    h = tenant(client, steady(), org="Few", email="f@few.test")
    assert client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "method": "seasonal"}).status_code == 422
    assert client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue", "method": "magic"}).status_code == 422
    assert client.get("/api/v1/forecast", headers=h, params={"metric": "net_revenue"}).json()["method"].startswith("linear")   # auto falls back
