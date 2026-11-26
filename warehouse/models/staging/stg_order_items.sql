select
    order_item_id,
    order_id,
    product_id,
    quantity,
    unit_price,
    discount_pct,
    round(quantity * unit_price * (1 - discount_pct), 2) as net_amount
from {{ source('raw', 'order_items') }}
