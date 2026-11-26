select
    customer_id,
    full_name,
    lower(email)        as email,
    home_city,
    lower(loyalty_tier) as loyalty_tier,
    signup_date
from {{ source('raw', 'customers') }}
