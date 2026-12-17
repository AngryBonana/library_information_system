-- 03. Читатели с просроченными активными выдачами.
-- Дни просрочки (календарные дни UTC) и потенциальный штраф по ставке категории.
-- Использует представление v_active_loan_details и таблицы readers, reader_categories.
SELECT
    d.loan_id,
    d.reader_id,
    d.ticket_number,
    d.reader_name,
    d.book_title,
    d.barcode,
    d.due_at,
    d.days_overdue,
    rc.daily_fine,
    (d.days_overdue * rc.daily_fine)::numeric(10, 2) AS potential_fine
FROM v_active_loan_details d
JOIN readers r ON r.reader_id = d.reader_id
JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
WHERE d.days_overdue > 0
ORDER BY d.days_overdue DESC, d.due_at, d.loan_id;
