-- Silver: typed, trimmed. Adapt casts/syntax to the target warehouse (DuckDB shown).
-- Credit notes (negative amounts) are valid and are NOT filtered here.
-- Columns are renamed to the platform's common sales contract (order_id, order_date, net_sales, cost_of_goods_sold,
-- product, region, customer) so every metric, dashboard and the Power BI export work unchanged:
--   invoice -> order, service -> product, office -> region, client -> customer, delivery_cost -> cost of goods sold.
select
    nullif(trim(invoice_id), '')                                  as order_id,
    try_cast(nullif(trim(invoice_date), '') as date)              as order_date,
    try_cast(nullif(trim(amount), '') as decimal(18, 2))          as net_sales,
    try_cast(nullif(trim(delivery_cost), '') as decimal(18, 2))   as cost_of_goods_sold,
    nullif(trim(service), '')                                     as product,
    nullif(trim(office), '')                                      as region,
    nullif(trim(client), '')                                      as customer
from {{ source('raw_services', 'invoices') }}
