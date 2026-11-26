select store_id, store_name, city, region, opened_on
from {{ ref('stg_stores') }}
