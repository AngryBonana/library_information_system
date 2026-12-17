-- 09. Загруженность сотрудников за период.
-- Выдано экземпляров, принято возвратов, обработано штрафов (оплачено/списано).
-- Использует: employees, loans, loan_returns, fines.
WITH params AS (
    SELECT now() - interval '90 days' AS period_start,
           now() AS period_end
),
issued AS (
    SELECT l.issued_by AS employee_id, count(*) AS cnt
    FROM loans l
    CROSS JOIN params p
    WHERE l.issued_at >= p.period_start
      AND l.issued_at < p.period_end
    GROUP BY l.issued_by
),
accepted AS (
    SELECT lr.accepted_by AS employee_id, count(*) AS cnt
    FROM loan_returns lr
    CROSS JOIN params p
    WHERE lr.returned_at >= p.period_start
      AND lr.returned_at < p.period_end
    GROUP BY lr.accepted_by
),
fines_processed AS (
    SELECT
        f.processed_by AS employee_id,
        count(*) AS cnt,
        sum(f.amount) AS amount
    FROM fines f
    CROSS JOIN params p
    WHERE f.processed_by IS NOT NULL
      AND f.closed_at >= p.period_start
      AND f.closed_at < p.period_end
    GROUP BY f.processed_by
)
SELECT
    e.employee_id,
    concat_ws(' ', e.last_name, e.first_name, e.middle_name) AS employee_name,
    e.position,
    COALESCE(i.cnt, 0) AS loans_issued,
    COALESCE(a.cnt, 0) AS returns_accepted,
    COALESCE(fp.cnt, 0) AS fines_processed,
    COALESCE(fp.amount, 0)::numeric(12, 2) AS fines_amount
FROM employees e
LEFT JOIN issued i ON i.employee_id = e.employee_id
LEFT JOIN accepted a ON a.employee_id = e.employee_id
LEFT JOIN fines_processed fp ON fp.employee_id = e.employee_id
ORDER BY loans_issued DESC, returns_accepted DESC, employee_name;
