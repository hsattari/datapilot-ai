"""Customer-written data-quality rules: structured, validated, never free SQL."""
import pytest

from app import models as m
from app.db import SessionLocal
from app.services import quality

from .conftest import register
from .test_insights import steady, tenant
from .test_workspace import add_viewer

U = "/api/v1/quality-rules/custom"


def test_rules_are_tested_saved_and_run_when_a_model_is_built(client):
    h = tenant(client, steady())
    rules = [{"name": "No tiny sales", "column": "net_sales", "check": "min", "value": 150, "severity": "warn"},      # Widget 100 x6
             {"name": "Known products", "column": "product", "check": "one_of", "value": ["Widget"], "severity": "fail"},  # Gadget breaks
             {"name": "Order date sane", "column": "order_date", "check": "not_in_future", "severity": "warn"},
             {"name": "Has region", "column": "region", "check": "not_blank", "severity": "warn"}]
    r = client.post(f"{U}/test", headers=h, json={"rules": rules}).json()["results"]
    by = {x["rule"]: x for x in r}
    assert by["custom:No tiny sales"]["status"] == "warn" and by["custom:No tiny sales"]["observed"]["count"] == 7
    assert by["custom:Known products"]["status"] == "fail" and by["custom:Known products"]["observed"]["count"] == 6
    assert by["custom:Order date sane"]["status"] == "pass"
    assert client.get(U, headers=h).json()["rules"] == []                         # testing saves nothing
    assert client.put(U, headers=h, json={"rules": rules}).status_code == 200
    assert len(client.get(U, headers=h).json()["rules"]) == 4


def test_rules_become_quality_results_on_the_next_model_build(client):
    from .conftest import ingest_and_model
    from .test_insights import csv
    h, _ = register(client, "Run", "r@cr.test")
    client.put(U, headers=h, json={"rules": [{"name": "Min ten", "column": "net_sales", "check": "min", "value": 10, "severity": "warn"}]})
    ds, mapping = ingest_and_model(client, h, "m.csv", data=csv([("A", "2026-01-10", 100, 60, "Widget"), ("B", "2026-01-11", 5, 1, "Widget")]))
    assert client.post(f"/api/v1/datasets/{ds}/approve", json={"mapping": mapping}, headers=h).status_code == 200
    q = client.get(f"/api/v1/datasets/{ds}/quality", headers=h).json()
    rows = q if isinstance(q, list) else q.get("results", q.get("rules", []))
    mine = [x for x in rows if x["rule"] == "custom:Min ten"]
    assert mine and mine[0]["status"] == "warn" and mine[0]["observed"]["count"] == 1


@pytest.mark.parametrize("bad", [
    [{"name": "x", "column": "net_sales", "check": "one_of", "value": ["a"], "severity": "warn"}],          # wrong column type
    [{"name": "x", "column": "product", "check": "min", "value": 1, "severity": "warn"}],
    [{"name": "x", "column": "net_sales; DROP TABLE fact_sales", "check": "not_blank", "severity": "warn"}],
    [{"name": "x", "column": "product", "check": "one_of", "value": ["a'); DROP TABLE fact_sales;--"], "severity": "warn"}],
    [{"name": "x", "column": "net_sales", "check": "min", "value": "abc", "severity": "warn"}],
    [{"name": "x", "column": "net_sales", "check": "max", "value": 1, "severity": "block"}],
    [{"name": "x", "column": "order_date", "check": "not_before", "value": "yesterday", "severity": "warn"}],
    [{"name": "a", "column": "product", "check": "not_blank"}, {"name": "A", "column": "region", "check": "not_blank"}],
    [{"name": "x", "column": "product", "check": "not_blank", "sql": "1=1"}],
    [{"name": "bad;name", "column": "product", "check": "not_blank"}],
])
def test_invalid_and_hostile_rules_are_refused(client, bad):
    h, _ = register(client, "Bad", "b@cr.test")
    assert client.put(U, headers=h, json={"rules": bad}).status_code == 422


def test_limits_permissions_and_no_model_yet(client):
    h, tid = register(client, "Perm", "p@cr.test")
    assert client.post(f"{U}/test", headers=h, json={"rules": []}).status_code == 409          # nothing modelled
    vh = add_viewer(tid, "v@cr.test")
    assert client.put(U, headers=vh, json={"rules": []}).status_code == 403
    assert client.get(U, headers=vh).status_code == 200
    many = [{"name": f"r{i}", "column": "product", "check": "not_blank"} for i in range(21)]
    assert client.put(U, headers=h, json={"rules": many}).status_code == 422


def test_other_organisations_rules_are_separate(client):
    h = tenant(client, steady(), org="One", email="1@cr.test")
    h2, _ = register(client, "Two", "2@cr.test")
    client.put(U, headers=h, json={"rules": [{"name": "r", "column": "product", "check": "not_blank"}]})
    assert client.get(U, headers=h2).json()["rules"] == []


def test_cross_column_rule_cost_never_above_sales(client):
    h, _ = register(client, "Cross", "c@cr2.test")
    from .conftest import ingest_and_model
    from .test_insights import csv
    ds, mapping = ingest_and_model(client, h, "x.csv", data=csv([("A", "2026-01-10", 100, 60, "W"), ("B", "2026-01-11", 50, 80, "W")]))
    assert client.post(f"/api/v1/datasets/{ds}/approve", json={"mapping": mapping}, headers=h).status_code == 200
    rule = {"name": "Cost under sales", "column": "cost_of_goods_sold", "check": "not_above", "value": "net_sales", "severity": "warn"}
    r = client.post(f"{U}/test", headers=h, json={"rules": [rule]}).json()["results"][0]
    assert r["status"] == "warn" and r["observed"]["count"] == 1 and "never above net_sales" in r["message"]
    for bad in ({**rule, "value": "cost_of_goods_sold"}, {**rule, "value": "product"}, {**rule, "value": "net_sales; drop"}):
        assert client.put(U, headers=h, json={"rules": [bad]}).status_code == 422
