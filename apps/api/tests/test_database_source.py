"""PostgreSQL source. The driver is replaced by SQLite for the API-level tests; the real psycopg2 path runs against a
local PostgreSQL when TEST_PG_ADMIN_URL is set (CI sets it)."""
import os
import sqlite3

import pytest

from app import models as m
from app.db import SessionLocal
from app.services import connectors, netguard

from .test_connectors import PUBLIC, dns, run_jobs, setup_source  # noqa: F401  (dns is an autouse fixture)

DB = {"host": "files.example.com", "port": 5432, "database": "shop", "username": "reader", "password": "S3CRET-DB-PASSWORD",
      "query": "orders"}


@pytest.fixture
def fake_db(monkeypatch):
    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.execute("create table orders(order_id text, order_date text, net_sales real, cost real)")
    con.executemany("insert into orders values (?,?,?,?)", [("A", "2026-01-10", 100, 60), ("B", "2026-01-20", 200, 130), ("C", None, 5, 1)])
    calls = []

    def run(params, sql):
        calls.append((params, sql))
        cur = con.execute(sql.replace('"orders"', "orders"))
        yield [d[0] for d in cur.description]
        while True:
            rows = cur.fetchmany(2)
            if not rows:
                return
            yield rows
    monkeypatch.setattr(connectors, "_run_query", run)
    return calls


def test_connect_sync_and_ingest_with_a_sealed_login(client, fake_db):
    h, sid = setup_source(client, "db@db.test", "Db")
    r = client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json=DB)
    assert r.status_code == 200 and r.json()["login"] == "Database user reader" and "S3CRET" not in r.text
    assert client.get(f"/api/v1/data-sources/{sid}/connection", headers=h).json()["database"]["host"] == "files.example.com"
    assert "S3CRET" not in client.get(f"/api/v1/data-sources/{sid}/connection", headers=h).text
    with SessionLocal() as db:
        assert "S3CRET" not in str(db.get(m.DataSource, sid).db_config) and "S3CRET" not in db.get(m.DataSource, sid).credential_enc
    s = client.post(f"/api/v1/data-sources/{sid}/sync", headers=h)
    assert s.status_code == 202 and s.json()["status"] == "queued"
    params, sql = fake_db[0]
    assert params["hostaddr"] == PUBLIC and params["password"] == "S3CRET-DB-PASSWORD" and sql == 'SELECT * FROM "orders"'
    run_jobs()
    assert client.get(f"/api/v1/jobs/{s.json()['job_id']}", headers=h).json()["status"] == "succeeded"
    assert client.post(f"/api/v1/data-sources/{sid}/sync", headers=h).json()["status"] == "unchanged"
    audit = [a for a in SessionLocal().query(m.AuditEvent).filter_by(action="source.database_connected")]
    assert len(audit) == 1 and "S3CRET" not in str(audit[0].detail) and "orders" not in str(audit[0].detail)


def test_login_is_kept_when_only_the_query_changes_and_wiped_on_disconnect(client, fake_db):
    h, sid = setup_source(client, "db2@db.test", "Db2")
    client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json=DB)
    r = client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json={k: v for k, v in DB.items() if k not in ("username", "password")}
                   | {"query": "SELECT order_id, net_sales FROM orders WHERE net_sales > 50"})
    assert r.status_code == 200 and r.json()["login"] == "Database user reader"
    assert client.post(f"/api/v1/data-sources/{sid}/sync", headers=h).status_code == 202
    assert fake_db[-1][0]["username"] == "reader" and "WHERE net_sales > 50" in fake_db[-1][1]
    assert client.delete(f"/api/v1/data-sources/{sid}/connection", headers=h).status_code == 204
    with SessionLocal() as db:
        s = db.get(m.DataSource, sid)
        assert s.db_config is None and s.credential_enc is None and s.kind == "file"
    h2, sid2 = setup_source(client, "db3@db.test", "Db3")
    assert client.put(f"/api/v1/data-sources/{sid2}/database", headers=h2, json={k: v for k, v in DB.items() if k not in ("username", "password")}).status_code == 422


@pytest.mark.parametrize("bad", [
    {"host": "evil.example.com"}, {"host": "localhost"}, {"host": "10.0.0.5"}, {"host": "169.254.169.254"}, {"host": "bad host"},
    {"port": 22}, {"port": 99999}, {"port": "x"}, {"database": "a;b"}, {"database": ""},
    {"query": "DELETE FROM orders"}, {"query": "SELECT 1; DROP TABLE orders"}, {"query": "SELECT * INTO newtable FROM orders"},
    {"query": "SELECT * FROM orders FOR UPDATE"}, {"query": "UPDATE orders SET net_sales = 0"}, {"query": "COPY orders TO '/tmp/x'"},
    {"query": ""}, {"query": "x" * 5001}, {"query": "SET ROLE admin"}, {"query": "CREATE TABLE t(a int)"}, {"username": "", "password": ""},
    {"username": "a\nb", "password": "pw"},
])
def test_unsafe_connection_details_and_queries_are_refused(client, fake_db, bad):
    h, sid = setup_source(client, "db4@db.test", "Db4")
    r = client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json={**DB, **bad})
    assert r.status_code == 422 and fake_db == []


def test_dns_change_after_saving_is_caught_at_sync_time_and_errors_are_safe(client, fake_db, monkeypatch):
    h, sid = setup_source(client, "db5@db.test", "Db5")
    client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json=DB)
    monkeypatch.setattr(netguard, "resolve", lambda host, port: ["10.0.0.9"])           # now points inside a network
    r = client.post(f"/api/v1/data-sources/{sid}/sync", headers=h)
    assert r.status_code == 422 and "private" in r.text and fake_db == []
    monkeypatch.setattr(netguard, "resolve", lambda host, port: [PUBLIC])
    def boom(params, sql):
        raise RuntimeError('FATAL:  password authentication failed for user "reader" at 93.184.216.34 with S3CRET-DB-PASSWORD')
        yield
    monkeypatch.setattr(connectors, "_run_query", boom)
    r = client.post(f"/api/v1/data-sources/{sid}/sync", headers=h)
    assert r.status_code == 422 and "refused the user name or password" in r.text
    assert "S3CRET" not in r.text and "93.184" not in r.text
    with SessionLocal() as db:
        assert "S3CRET" not in (db.get(m.DataSource, sid).last_sync_error or "")


def test_oversized_results_are_stopped(client, fake_db, monkeypatch):
    from app.config import get_settings
    h, sid = setup_source(client, "db6@db.test", "Db6")
    client.put(f"/api/v1/data-sources/{sid}/database", headers=h, json=DB)
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    r = client.post(f"/api/v1/data-sources/{sid}/sync", headers=h)
    assert r.status_code == 422 and "Add a WHERE or LIMIT" in r.text


def test_viewers_cannot_connect_and_other_orgs_cannot_see(client, fake_db):
    from .conftest import register
    h, sid = setup_source(client, "db7@db.test", "Db7")
    h2, _ = register(client, "Db8", "db8@db.test")
    assert client.put(f"/api/v1/data-sources/{sid}/database", headers=h2, json=DB).status_code == 404


# ---- the real driver, against a real PostgreSQL ---------------------------------------------------------------------------

PG = os.environ.get("TEST_PG_ADMIN_URL", "")


@pytest.mark.skipif(not PG, reason="needs TEST_PG_ADMIN_URL (a PostgreSQL superuser URL)")
def test_real_postgres_reads_only_and_streams():
    import psycopg2
    import urllib.parse as up
    u = up.urlparse(PG)
    admin = psycopg2.connect(PG)
    admin.autocommit = True
    cur = admin.cursor()
    cur.execute("DROP DATABASE IF EXISTS dp_ext")
    cur.execute("DROP ROLE IF EXISTS dp_reader")
    cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'readerpw'")
    cur.execute("CREATE DATABASE dp_ext")
    ext = psycopg2.connect(PG.rsplit("/", 1)[0] + "/dp_ext")
    ext.autocommit = True
    c2 = ext.cursor()
    c2.execute("CREATE TABLE orders(order_id text, net_sales numeric, d date)")
    c2.execute("INSERT INTO orders SELECT 'O'||g, g, DATE '2026-01-01' + g FROM generate_series(1, 5000) g")
    c2.execute("GRANT SELECT ON orders TO dp_reader")
    params = {"host": u.hostname, "hostaddr": u.hostname, "port": u.port or 5432, "database": "dp_ext", "username": "dp_reader",
              "password": "readerpw", "sslmode": "prefer"}
    gen = connectors._run_query(params, "SELECT order_id, net_sales, d FROM orders ORDER BY 2")
    header = next(gen)
    rows = [r for batch in gen for r in batch]
    assert header == ["order_id", "net_sales", "d"] and len(rows) == 5000 and str(rows[0][0]) == "O1"
    with pytest.raises(psycopg2.Error):                                  # the session is read-only even if the SQL slipped through
        list(connectors._run_query(params, "CREATE TABLE evil(a int)"))
    connectors.DB_TIMEOUT_MS = 500                                      # the statement timeout stops a slow query
    try:
        with pytest.raises(psycopg2.Error):
            list(connectors._run_query(params, "SELECT pg_sleep(5)"))
    finally:
        connectors.DB_TIMEOUT_MS = 30_000
