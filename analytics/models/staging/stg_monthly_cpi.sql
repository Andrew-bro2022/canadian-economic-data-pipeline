select
    observations.observed_on as month,
    observations.value as cpi_index,
    releases.source_release_date
from {{ source('economics', 'observations') }} as observations
join {{ source('economics', 'cpi_release_dates') }} as releases
    on observations.observed_on = releases.reference_month
where observations.series_id = 'V41690973'
