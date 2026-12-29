WITH month_ends AS (
    SELECT
        date_trunc('month', observed_on)::DATE AS month,
        series_id,
        arg_max(value, observed_on) AS closing_value
    FROM observations
    WHERE observed_on < date_trunc('month', CAST(? AS DATE))
    GROUP BY month, series_id
),
monthly AS (
    SELECT
        month,
        max(closing_value) FILTER (WHERE series_id = 'V39079') AS policy_rate,
        max(closing_value) FILTER (WHERE series_id = 'FXUSDCAD') AS usd_cad
    FROM month_ends
    GROUP BY month
)
SELECT
    current_month.month,
    current_month.policy_rate,
    (current_month.policy_rate - prior_month.policy_rate) * 100 AS policy_change_bp,
    current_month.usd_cad,
    (current_month.usd_cad / prior_month.usd_cad - 1) * 100 AS usd_cad_change_pct
FROM monthly AS current_month
LEFT JOIN monthly AS prior_month
    ON prior_month.month = current_month.month - INTERVAL '1 month'
ORDER BY current_month.month DESC
LIMIT 12;
