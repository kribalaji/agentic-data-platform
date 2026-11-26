select customer_id, full_name, email, home_city, loyalty_tier, signup_date
from {{ ref('stg_customers') }}
