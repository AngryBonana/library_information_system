-- 12. Доля списаний/утрат и средняя стоимость экземпляра по категориям.
-- Использует: categories, books, book_copies.
SELECT
    c.category_id,
    c.name AS category_name,
    count(bc.copy_id) AS copies_total,
    count(*) FILTER (WHERE bc.status = 'written_off') AS written_off,
    count(*) FILTER (WHERE bc.status = 'lost') AS lost,
    CASE
        WHEN count(bc.copy_id) > 0
            THEN round(
                (count(*) FILTER (WHERE bc.status IN ('written_off', 'lost')))::numeric
                / count(bc.copy_id),
                4
            )
        ELSE 0
    END AS writeoff_loss_share,
    COALESCE(round(avg(bc.replacement_price) FILTER (WHERE bc.replacement_price > 0), 2), 0)
        AS avg_replacement_price,
    COALESCE(
        sum(bc.replacement_price) FILTER (WHERE bc.status IN ('written_off', 'lost')), 0
    )::numeric(12, 2) AS lost_value
FROM categories c
LEFT JOIN books b ON b.category_id = c.category_id
LEFT JOIN book_copies bc ON bc.book_id = b.book_id
GROUP BY c.category_id, c.name
ORDER BY writeoff_loss_share DESC, category_name;
