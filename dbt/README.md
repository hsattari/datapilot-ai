# dbt templates

`templates/retail` is a controlled template (orders -> staging -> fact_sales). Projects are generated
from templates only; arbitrary user-supplied Jinja or SQL is never accepted.

Run (requires `pip install dbt-duckdb`; validate against your dbt version/adapter):

    cd dbt/templates/retail && cp profiles.yml.example profiles.yml
    dbt build --profiles-dir .

The API's Starter profile performs the same silver/gold logic in
`apps/api/app/services/analytics_store.py`; dbt is the path for Databricks/Fabric targets.


## Templates
- `templates/retail`: orders, products, customers (`python dbt/check_template.py`).
- `templates/services`: invoices of a services business (consulting, agency, clinic, repairs), renamed to the same sales contract: invoice -> order, service -> product, office -> region, client -> customer, delivery cost -> cost of goods sold (`python dbt/check_services_template.py`).
