-- One row per order. Duplicate landing rows are removed deterministically.
with ranked as (
    select
        *,
        row_number() over (partition by order_id order by ordered_at) as _rn
    from {{ source('raw', 'orders') }}
)
select
    order_id,
    customer_id,
    store_id,
    lower(channel)                as channel,
    lower(status)                 as status,
    ordered_at,
    cast(ordered_at as date)      as order_date
from ranked
where _rn = 1
