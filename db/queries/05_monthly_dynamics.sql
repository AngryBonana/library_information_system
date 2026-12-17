-- 05. Помесячная динамика выдач и возвратов за последние 12 месяцев.
-- Оконные функции: накопительные суммы, активные выдачи на конец месяца, LAG.
-- Использует: loans, loan_returns. Месяцы считаются в UTC.
WITH bounds AS (
    SELECT
        (date_trunc('month', now() AT TIME ZONE 'UTC') - interval '11 months')::date AS start_month,
        date_trunc('month', now() AT TIME ZONE 'UTC')::date AS end_month
),
months AS (
    SELECT generate_series(start_month, end_month, interval '1 month')::date AS month
    FROM bounds
),
issued AS (
    SELECT date_trunc('month', issued_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loans
    GROUP BY 1
),
returned AS (
    SELECT date_trunc('month', returned_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loan_returns
    GROUP BY 1
),
lost AS (
    SELECT date_trunc('month', updated_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loans
    WHERE status = 'lost'
    GROUP BY 1
),
opening AS (
    -- Активные на начало первого месяца периода.
    SELECT count(*) AS cnt
    FROM loans l
    CROSS JOIN bounds b
    LEFT JOIN loan_returns lr ON lr.loan_id = l.loan_id
    WHERE l.issued_at < (b.start_month::timestamp AT TIME ZONE 'UTC')
      AND (lr.returned_at IS NULL OR lr.returned_at >= (b.start_month::timestamp AT TIME ZONE 'UTC'))
      AND (l.status <> 'lost' OR l.updated_at >= (b.start_month::timestamp AT TIME ZONE 'UTC'))
),
monthly AS (
    SELECT
        m.month,
        COALESCE(i.cnt, 0) AS issued,
        COALESCE(r.cnt, 0) AS returned,
        COALESCE(lo.cnt, 0) AS lost
    FROM months m
    LEFT JOIN issued i ON i.month = m.month
    LEFT JOIN returned r ON r.month = m.month
    LEFT JOIN lost lo ON lo.month = m.month
)
SELECT
    month,
    issued,
    returned,
    lost,
    (SELECT cnt FROM opening)
        + SUM(issued - returned - lost) OVER (
            ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS active_at_end,
    SUM(issued) OVER (ORDER BY month ROWS UNBOUNDED PRECEDING) AS cumulative_issued,
    LAG(issued, 1) OVER (ORDER BY month) AS prev_month_issued
FROM monthly
ORDER BY month;
