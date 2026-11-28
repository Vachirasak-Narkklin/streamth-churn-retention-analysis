-- 07  MRR bridge: where monthly recurring revenue comes from and where it leaks
--
-- MRR = list price of every active subscription (annual plan / 12). Promo
-- discounts are left out so the bridge shows the underlying business.
-- A subscription is active on day d when start_date <= d < end_date
-- (or no end date). With that rule every month reconciles exactly:
--   closing MRR = opening MRR + new + win-back - voluntary churn - involuntary churn

CREATE OR REPLACE TABLE mrr_bridge AS
WITH months AS (
    SELECT CAST(range AS DATE)                                        AS month_start,
           CAST(range + INTERVAL 1 MONTH - INTERVAL 1 DAY AS DATE)    AS month_end
    FROM range(DATE '2024-01-01', DATE '2026-11-01', INTERVAL 1 MONTH)
),
subs AS (
    SELECT s.sub_id, s.user_id, s.start_date, s.end_date, s.cancel_type,
           CASE WHEN p.billing_cycle = 'annual' THEN p.price_thb / 12.0 ELSE p.price_thb END AS mrr,
           -- first subscription of the customer = new business; later ones = win-back
           s.start_date = MIN(s.start_date) OVER (PARTITION BY s.user_id)             AS is_first
    FROM subscriptions s JOIN plans p USING (plan_id)
)
SELECT
    m.month_start,
    -- active on the day before the month starts
    SUM(CASE WHEN s.start_date < m.month_start
              AND (s.end_date IS NULL OR s.end_date >= m.month_start) THEN s.mrr ELSE 0 END) AS mrr_open,
    SUM(CASE WHEN s.start_date BETWEEN m.month_start AND m.month_end AND s.is_first
             THEN s.mrr ELSE 0 END)                                                     AS mrr_new,
    SUM(CASE WHEN s.start_date BETWEEN m.month_start AND m.month_end AND NOT s.is_first
             THEN s.mrr ELSE 0 END)                                                     AS mrr_winback,
    SUM(CASE WHEN s.end_date BETWEEN m.month_start AND m.month_end AND s.cancel_type = 'voluntary'
             THEN s.mrr ELSE 0 END)                                                     AS mrr_voluntary,
    SUM(CASE WHEN s.end_date BETWEEN m.month_start AND m.month_end AND s.cancel_type = 'involuntary'
             THEN s.mrr ELSE 0 END)                                                     AS mrr_involuntary,
    -- active on the last day of the month
    SUM(CASE WHEN s.start_date <= m.month_end
              AND (s.end_date IS NULL OR s.end_date > m.month_end) THEN s.mrr ELSE 0 END) AS mrr_close,
    -- the same flows in customers
    SUM(CASE WHEN s.start_date <= m.month_end
              AND (s.end_date IS NULL OR s.end_date > m.month_end) THEN 1 ELSE 0 END)     AS subs_close,
    SUM(CASE WHEN s.start_date BETWEEN m.month_start AND m.month_end AND s.is_first
             THEN 1 ELSE 0 END)                                                         AS subs_new,
    SUM(CASE WHEN s.start_date BETWEEN m.month_start AND m.month_end AND NOT s.is_first
             THEN 1 ELSE 0 END)                                                         AS subs_winback,
    SUM(CASE WHEN s.end_date BETWEEN m.month_start AND m.month_end
             THEN 1 ELSE 0 END)                                                         AS subs_churned
FROM months m
CROSS JOIN subs s
GROUP BY m.month_start
ORDER BY m.month_start;


-- Every churned subscription of the last 12 months, with what we know at churn
CREATE OR REPLACE TABLE churn_last_12m AS
SELECT
    s.sub_id, s.user_id, s.plan_id, p.billing_cycle, s.cancel_type, s.end_date,
    CASE WHEN p.billing_cycle = 'annual' THEN p.price_thb / 12.0 ELSE p.price_thb END AS mrr,
    -- completed 30-day periods when the subscription ended
    CAST(FLOOR(DATEDIFF('day', s.start_date, s.end_date) / 30) AS INTEGER)            AS tenure_months,
    s.start_date = MIN(s.start_date) OVER (PARTITION BY s.user_id)                     AS is_first,
    u.acquired_with_promo, u.acquisition_channel
FROM subscriptions s
JOIN plans p USING (plan_id)
JOIN users u USING (user_id)
QUALIFY s.end_date BETWEEN DATE '2025-11-01' AND DATE '2026-10-31';
