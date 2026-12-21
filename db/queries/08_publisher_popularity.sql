-- 08. Популярность издательств за период.
-- Книги, экземпляры и выдачи агрегируются в отдельных CTE, чтобы не перемножать строки.
-- Использует: loans, book_copies, books, publishers.
WITH params AS (
    SELECT now() - interval '90 days' AS period_start,
           now() AS period_end
),
book_loans AS (
    SELECT bc.book_id, count(*) AS loans_count
    FROM loans l
    JOIN book_copies bc ON bc.copy_id = l.copy_id
    CROSS JOIN params p
    WHERE l.issued_at >= p.period_start
      AND l.issued_at < p.period_end
    GROUP BY bc.book_id
),
publisher_books AS (
    SELECT publisher_id, count(*) AS books_count
    FROM books
    GROUP BY publisher_id
),
publisher_copies AS (
    SELECT b.publisher_id, count(bc.copy_id) AS copies_count
    FROM books b
    LEFT JOIN book_copies bc ON bc.book_id = b.book_id
    GROUP BY b.publisher_id
),
publisher_loans AS (
    SELECT b.publisher_id, COALESCE(sum(bl.loans_count), 0) AS loans_count
    FROM books b
    LEFT JOIN book_loans bl ON bl.book_id = b.book_id
    GROUP BY b.publisher_id
)
SELECT
    p.publisher_id,
    p.name AS publisher_name,
    p.city,
    COALESCE(pb.books_count, 0) AS books_count,
    COALESCE(pc.copies_count, 0) AS copies_count,
    COALESCE(pl.loans_count, 0) AS loans_count
FROM publishers p
LEFT JOIN publisher_books pb ON pb.publisher_id = p.publisher_id
LEFT JOIN publisher_copies pc ON pc.publisher_id = p.publisher_id
LEFT JOIN publisher_loans pl ON pl.publisher_id = p.publisher_id
ORDER BY COALESCE(pl.loans_count, 0) DESC, p.name
LIMIT 20;
