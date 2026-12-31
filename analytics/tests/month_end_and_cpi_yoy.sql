with ranked_market as (
    select
        date_trunc('month', observed_on)::date as month,
        series_id,
        value
    from {{ ref('stg_daily_market') }}
    where observed_on < date_trunc('month', cast('{{ var("as_of") }}' as date))
    qualify row_number() over (
        partition by series_id, date_trunc('month', observed_on)
        order by observed_on desc
    ) = 1
),
monthly as (
    select * from {{ ref('fct_canada_economy_monthly') }}
)
select market.month, market.series_id as metric
from ranked_market as market
left join monthly on monthly.month = market.month
where market.value is distinct from case
    when market.series_id = 'V39079' then monthly.policy_rate
    else monthly.usd_cad
end

union all

select latest.month, 'CPI_YOY' as metric
from monthly as latest
left join monthly as previous on previous.month = latest.month - interval '1 year'
where round(latest.cpi_yoy_pct, 8) is distinct from
    round(100.0 * (latest.cpi_index - previous.cpi_index) / previous.cpi_index, 8)
