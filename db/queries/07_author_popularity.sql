-- 07. Популярность авторов за период (корректный учёт M:N book_authors).
-- Выдачи сначала агрегируются по книге (CTE book_loans), затем суммируются по автору,
-- поэтому соавторство и несколько экземпляров не приводят к двойному счёту.
-- Использует: loans, book_copies, book_authors, authors.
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
author_stats AS (
    SELECT
        ba.author_id,
        count(DISTINCT ba.book_id) AS books_count,
        COALESCE(sum(bl.loans_count), 0) AS loans_count
    FROM book_authors ba
    LEFT JOIN book_loans bl ON bl.book_id = ba.book_id
    GROUP BY ba.author_id
)
SELECT
    a.author_id,
    concat_ws(' ', a.last_name, a.first_name, a.middle_name) AS author_name,
    a.country,
    s.books_count,
    s.loans_count
FROM author_stats s
JOIN authors a ON a.author_id = s.author_id
ORDER BY s.loans_count DESC, s.books_count DESC, author_name
LIMIT 20;
