-- 02. Состояние фонда по категориям.
-- Всего/доступно/выдано/зарезервировано/списано/утрачено экземпляров и доля доступных.
-- Использует: categories, books, book_copies; агрегаты считаются в отдельных CTE,
-- чтобы не перемножать строки книг и экземпляров.
WITH books_by_category AS (
    SELECT category_id, count(*) AS books_count
    FROM books
    GROUP BY category_id
),
copies_by_category AS (
    SELECT
        b.category_id,
        count(bc.copy_id) AS copies_total,
        count(*) FILTER (WHERE bc.status = 'available') AS copies_available,
        count(*) FILTER (WHERE bc.status = 'loaned') AS copies_loaned,
        count(*) FILTER (WHERE bc.status = 'reserved') AS copies_reserved,
        count(*) FILTER (WHERE bc.status = 'written_off') AS copies_written_off,
        count(*) FILTER (WHERE bc.status = 'lost') AS copies_lost
    FROM books b
    LEFT JOIN book_copies bc ON bc.book_id = b.book_id
    GROUP BY b.category_id
)
SELECT
    c.category_id,
    c.name AS category_name,
    COALESCE(bb.books_count, 0) AS books_count,
    COALESCE(cc.copies_total, 0) AS copies_total,
    COALESCE(cc.copies_available, 0) AS copies_available,
    COALESCE(cc.copies_loaned, 0) AS copies_loaned,
    COALESCE(cc.copies_reserved, 0) AS copies_reserved,
    COALESCE(cc.copies_written_off, 0) AS copies_written_off,
    COALESCE(cc.copies_lost, 0) AS copies_lost,
    CASE
        WHEN COALESCE(cc.copies_total, 0) > 0
            THEN round(cc.copies_available::numeric / cc.copies_total, 4)
        ELSE 0
    END AS available_share
FROM categories c
LEFT JOIN books_by_category bb ON bb.category_id = c.category_id
LEFT JOIN copies_by_category cc ON cc.category_id = c.category_id
ORDER BY COALESCE(cc.copies_total, 0) DESC, c.name;
