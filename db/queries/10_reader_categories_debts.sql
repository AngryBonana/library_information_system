-- 10. Распределение читателей по категориям, статусам и долгам.
-- Использует: reader_categories, readers и представление v_reader_debts.
SELECT
    rc.reader_category_id,
    rc.name AS category_name,
    count(r.reader_id) AS readers_total,
    count(*) FILTER (WHERE r.status = 'active') AS active_readers,
    count(*) FILTER (WHERE r.status = 'blocked') AS blocked_readers,
    count(*) FILTER (WHERE r.status = 'archived') AS archived_readers,
    COALESCE(sum(d.unpaid_fines_total), 0)::numeric(12, 2) AS unpaid_fines_total,
    count(*) FILTER (WHERE d.has_unpaid_fines) AS debtors_count,
    count(*) FILTER (WHERE d.exceeds_unpaid_limit) AS over_limit_count
FROM reader_categories rc
LEFT JOIN readers r ON r.reader_category_id = rc.reader_category_id
LEFT JOIN v_reader_debts d ON d.reader_id = r.reader_id
GROUP BY rc.reader_category_id, rc.name
ORDER BY readers_total DESC, category_name;
