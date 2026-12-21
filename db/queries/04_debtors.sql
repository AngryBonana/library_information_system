-- 04. Должники: неоплаченные штрафы по читателям и категориям.
-- Показывает превышение допустимого лимита max_unpaid_fine и долю долга от лимита.
-- Использует представление v_reader_debts и таблицу fines.
SELECT
    d.reader_id,
    d.ticket_number,
    d.reader_name,
    d.reader_status,
    d.category_name,
    (SELECT count(*) FROM fines f WHERE f.reader_id = d.reader_id AND f.status = 'unpaid')
        AS unpaid_fines_count,
    d.unpaid_fines_total,
    d.max_unpaid_fine,
    d.exceeds_unpaid_limit,
    CASE
        WHEN d.max_unpaid_fine > 0
            THEN round(d.unpaid_fines_total / d.max_unpaid_fine, 2)
        ELSE NULL
    END AS debt_ratio
FROM v_reader_debts d
WHERE d.unpaid_fines_total > 0
ORDER BY d.unpaid_fines_total DESC, d.reader_id;
