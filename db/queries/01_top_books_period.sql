-- 01. Топ-10 самых востребованных книг за период.
-- Период по умолчанию — последние 90 дней (измените interval в CTE params).
-- Использует: loans, book_copies, books, categories, publishers, book_authors, authors.
-- CTE book_loans агрегирует выдачи по книге до соединения с M:N авторами, чтобы
-- не размножать строки и не завышать счётчик выдач.
WITH params AS (
    SELECT now() - interval '90 days' AS period_start,
           now() AS period_end
),
book_loans AS (
    SELECT
        bc.book_id,
        count(*) AS loans_count,
        max(l.issued_at) AS last_issued_at
    FROM loans l
    JOIN book_copies bc ON bc.copy_id = l.copy_id
    CROSS JOIN params p
    WHERE l.issued_at >= p.period_start
      AND l.issued_at < p.period_end
    GROUP BY bc.book_id
)
SELECT
    b.book_id,
    b.title,
    b.publication_year,
    COALESCE(a.authors, '') AS authors,
    c.name AS category_name,
    pbl.name AS publisher_name,
    bl.loans_count,
    bl.last_issued_at
FROM book_loans bl
JOIN books b ON b.book_id = bl.book_id
JOIN categories c ON c.category_id = b.category_id
JOIN publishers pbl ON pbl.publisher_id = b.publisher_id
LEFT JOIN LATERAL (
    SELECT string_agg(
               concat_ws(' ', au.last_name, au.first_name, au.middle_name),
               ', ' ORDER BY ba.author_order, au.author_id
           ) AS authors
    FROM book_authors ba
    JOIN authors au ON au.author_id = ba.author_id
    WHERE ba.book_id = b.book_id
) a ON true
ORDER BY bl.loans_count DESC, b.title, b.book_id
LIMIT 10;
