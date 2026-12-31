with params as (
    select cast('{{ var("as_of") }}' as date) as as_of
),
market as (
    select
        date_trunc('month', observed_on)::date as month,
        arg_max(value, observed_on) filter (where series_id = 'V39079') as policy_rate,
        arg_max(value, observed_on) filter (where series_id = 'FXUSDCAD') as usd_cad
    from {{ ref('stg_daily_market') }}
    where observed_on < date_trunc('month', (select as_of from params))
    group by 1
),
cpi as (
    select month, cpi_index, source_release_date
    from {{ ref('stg_monthly_cpi') }}
    where source_release_date <= (select as_of from params)
),
months as (
    select month from market
    union
    select month from cpi
)
select
    months.month,
    current_market.policy_rate,
    (current_market.policy_rate - prior_market.policy_rate) * 100 as policy_change_bp,
    current_market.usd_cad,
    (current_market.usd_cad / prior_market.usd_cad - 1) * 100 as usd_cad_change_pct,
    current_cpi.cpi_index,
    (current_cpi.cpi_index / year_ago_cpi.cpi_index - 1) * 100 as cpi_yoy_pct,
    current_cpi.source_release_date
from months
left join market as current_market on current_market.month = months.month
left join market as prior_market on prior_market.month = months.month - interval '1 month'
left join cpi as current_cpi on current_cpi.month = months.month
left join cpi as year_ago_cpi on year_ago_cpi.month = months.month - interval '1 year'
where months.month < date_trunc('month', (select as_of from params))
