-- 11. Неактивные читатели: активная регистрация, но нет выдач за период.
-- Период по умолчанию — последние 90 дней.
-- Использует: readers, loans; агрегатный HAVING по последней выдаче.
WITH params AS (
    SELECT now() - interval '90 days' AS period_start,
           now() AS period_end
)
SELECT
    r.reader_id,
    r.ticket_number,
    concat_ws(' ', r.last_name, r.first_name, r.middle_name) AS reader_name,
    r.registered_at,
    max(l.issued_at) AS last_loan_at,
    count(l.loan_id) AS loans_total
FROM readers r
LEFT JOIN loans l ON l.reader_id = r.reader_id
WHERE r.status = 'active'
GROUP BY r.reader_id, r.ticket_number, r.last_name, r.first_name, r.middle_name, r.registered_at
HAVING max(l.issued_at) IS NULL
    OR max(l.issued_at) < (SELECT period_start FROM params)
ORDER BY last_loan_at NULLS FIRST, r.reader_id;
