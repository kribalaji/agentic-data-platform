-- Grain: one row per order line. Lines whose product is unknown are excluded
-- (they are reported by the data-quality agent rather than silently kept).
select
    i.order_item_id,
    i.order_id,
    o.customer_id,
    o.store_id,
    i.product_id,
    o.channel,
    o.status,
    o.order_date,
    i.quantity,
    i.net_amount,
    round(i.quantity * p.unit_cost, 2)                    as cost_amount,
    round(i.net_amount - i.quantity * p.unit_cost, 2)     as margin_amount
from {{ ref('stg_order_items') }} i
join {{ ref('stg_orders') }} o   on o.order_id = i.order_id
join {{ ref('stg_products') }} p on p.product_id = i.product_id
