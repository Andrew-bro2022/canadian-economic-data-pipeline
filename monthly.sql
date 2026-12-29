WITH report_date AS (
    SELECT CAST(? AS DATE) AS as_of
),
month_ends AS (
    SELECT
        date_trunc('month', observed_on)::DATE AS month,
        series_id,
        arg_max(value, observed_on) AS closing_value
    FROM observations
    WHERE observed_on < date_trunc('month', (SELECT as_of FROM report_date))
      AND series_id IN ('V39079', 'FXUSDCAD')
    GROUP BY month, series_id
),
cpi AS (
    SELECT observed_on AS month, value AS cpi_index, source_release_date
    FROM observations
    JOIN cpi_release_dates ON reference_month = observed_on
    WHERE series_id = 'V41690973'
      AND source_release_date <= (SELECT as_of FROM report_date)
),
months AS (
    SELECT month FROM month_ends
    UNION
    SELECT month FROM cpi
),
monthly AS (
    SELECT
        months.month,
        max(closing_value) FILTER (WHERE series_id = 'V39079') AS policy_rate,
        max(closing_value) FILTER (WHERE series_id = 'FXUSDCAD') AS usd_cad
    FROM months
    LEFT JOIN month_ends USING (month)
    GROUP BY months.month
)
SELECT
    current_month.month,
    current_month.policy_rate,
    (current_month.policy_rate - prior_month.policy_rate) * 100 AS policy_change_bp,
    current_month.usd_cad,
    (current_month.usd_cad / prior_month.usd_cad - 1) * 100 AS usd_cad_change_pct,
    current_cpi.cpi_index,
    (current_cpi.cpi_index / year_ago_cpi.cpi_index - 1) * 100 AS cpi_yoy_pct,
    current_cpi.source_release_date
FROM monthly AS current_month
LEFT JOIN monthly AS prior_month
    ON prior_month.month = current_month.month - INTERVAL '1 month'
LEFT JOIN cpi AS current_cpi
    ON current_cpi.month = current_month.month
LEFT JOIN cpi AS year_ago_cpi
    ON year_ago_cpi.month = current_month.month - INTERVAL '1 year'
WHERE current_month.month >= date_trunc('month', (SELECT as_of FROM report_date)) - INTERVAL '12 months'
ORDER BY current_month.month DESC
LIMIT 12;
