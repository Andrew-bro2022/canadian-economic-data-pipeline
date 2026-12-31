select series_id, observed_on, value
from {{ source('economics', 'observations') }}
where series_id in ('V39079', 'FXUSDCAD')
