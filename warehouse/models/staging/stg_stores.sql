select store_id, store_name, city, region, opened_on
from {{ source('raw', 'stores') }}
