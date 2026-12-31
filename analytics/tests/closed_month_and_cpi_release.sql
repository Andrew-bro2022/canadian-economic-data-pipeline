select *
from {{ ref('fct_canada_economy_monthly') }}
where month <> date_trunc('month', month)
   or month >= date_trunc('month', cast('{{ var("as_of") }}' as date))
   or (cpi_index is null) <> (source_release_date is null)
   or source_release_date > cast('{{ var("as_of") }}' as date)
   or (cpi_yoy_pct is not null and cpi_index is null)
