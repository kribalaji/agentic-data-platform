-- Grain: one row per order.
select
    order_id,
    customer_id,
    store_id,
    channel,
    status,
    order_date,
    count(*)            as line_count,
    sum(quantity)       as units,
    sum(net_amount)     as order_amount,
    sum(margin_amount)  as order_margin
from {{ ref('fct_order_items') }}
group by 1, 2, 3, 4, 5, 6
