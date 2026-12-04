"""Build the services (invoice) dbt template against a tiny invoice export in a throwaway DuckDB and verify results.

    pip install dbt-duckdb duckdb
    python dbt/check_services_template.py

Checks: dbt build passes; revenue and delivery cost add up (a credit note is kept); a bad date is quarantined with counts
reconciled; a duplicate invoice id makes the uniqueness test FAIL (proving the tests can fail).
"""
import pathlib
import subprocess
import tempfile

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "dbt" / "templates" / "services"


def dbt(profiles: pathlib.Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["dbt", *args, "--profiles-dir", str(profiles), "--project-dir", str(TEMPLATE),
                           "--target-path", str(profiles / "target"), "--log-path", str(profiles / "logs")],
                          capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    db = d / "t.duckdb"
    (d / "profiles.yml").write_text(f"datapilot:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n      path: {db}\n")
    con = duckdb.connect(str(db))
    con.execute("CREATE SCHEMA raw_services")
    con.execute("CREATE TABLE raw_services.invoices(invoice_id varchar, invoice_date varchar, amount varchar, delivery_cost varchar,"
                " service varchar, office varchar, client varchar)")
    con.execute("INSERT INTO raw_services.invoices VALUES "
                "('I1','2026-01-10','1000','400','Consulting','London','Acme'),"
                "('I2','2026-01-20','500','200','Training','Leeds','Beta'),"
                "('C1','2026-02-01','-100','0','Consulting','London','Acme')")        # a credit note
    con.close()
    r = dbt(d, "build")
    assert r.returncode == 0, "dbt build failed:\n" + r.stdout[-2000:] + r.stderr[-500:]
    con = duckdb.connect(str(db), read_only=True)
    rev, cost = con.execute("select sum(net_sales), sum(cost_of_goods_sold) from fact_sales").fetchone()
    assert (float(rev), float(cost)) == (1400.0, 600.0), (rev, cost)
    print("OK  dbt build passed; revenue 1400 (credit note kept), delivery cost 600")
    con.close()

    con = duckdb.connect(str(db))
    con.execute("INSERT INTO raw_services.invoices VALUES ('X','not-a-date','10','5','Consulting','London','Acme')")
    con.close()
    r = dbt(d, "build")
    assert r.returncode == 0, "bad date should be quarantined, not fail the build:\n" + r.stdout[-1500:]
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("select count(*) from quarantine_sales").fetchone()[0] == 1
    assert con.execute("select count(*) from fact_sales").fetchone()[0] == 3
    con.close()
    print("OK  bad date quarantined; counts reconcile")

    con = duckdb.connect(str(db))
    con.execute("INSERT INTO raw_services.invoices VALUES ('I1','2026-03-01','10','5','Consulting','London','Acme')")
    con.close()
    r = dbt(d, "build")
    assert r.returncode != 0 and "unique_fact_sales_order_id" in r.stdout, "duplicate must fail the unique test"
    print("OK  duplicate invoice id makes the unique test fail (tests can fail)")
print("ALL PASSED")
