-- ============================================================================
-- Воспроизводимый набор EXPLAIN (ANALYZE, BUFFERS) для perf-БД.
--
-- Подготовка БД (отдельная БД, не смешивать с demo):
--   createdb -U library_owner library_perf
--   MIGRATION_DATABASE_URL=.../library_perf alembic upgrade 0002_circulation
--   python -m scripts.generate_data --profile perf --reset \
--       --dsn postgresql://library_owner:...@localhost:5432/library_perf
--   psql -U library_owner -d library_perf -c "ANALYZE"
--
-- Снятие планов ДО индексов 0003 (схема 0002_circulation):
--   psql -U library_owner -d library_perf -f db/perf/explain_queries.sql
--
-- Затем применить 0003 и повторить:
--   MIGRATION_DATABASE_URL=.../library_perf alembic upgrade head
--   psql -U library_owner -d library_perf -c "ANALYZE"
--   python -m scripts.refresh_analytics --dsn postgresql://library_owner:...@library_perf
--   psql -U library_owner -d library_perf -f db/perf/explain_queries.sql
--
-- Запросы намеренно обращаются к базовым таблицам, чтобы SQL был одинаковым
-- до и после миграции 0003 (представления и MV появляются только в 0003).
-- Константы (категория 3, издательство 7, читатель 18883, книга 10799)
-- выбраны из детерминированного профиля perf (seed=42).
-- ============================================================================

\timing on

-- Q1. Топ-10 книг за последние 7 дней.
-- В профиле perf почти все 240 279 выдач попадают в последние 90 дней,
-- поэтому для 90-дневного окна индекс неселективен и планировщик оставляет
-- Seq Scan. Окно 7 дней (~5,8 тыс. выдач) показывает эффект loans_issued_at_idx.
EXPLAIN (ANALYZE, BUFFERS)
WITH book_loans AS (
    SELECT bc.book_id, count(*) AS loans_count
    FROM loans l
    JOIN book_copies bc ON bc.copy_id = l.copy_id
    WHERE l.issued_at >= now() - interval '7 days'
      AND l.issued_at < now()
    GROUP BY bc.book_id
)
SELECT b.book_id, b.title, bl.loans_count
FROM book_loans bl
JOIN books b ON b.book_id = bl.book_id
ORDER BY bl.loans_count DESC, b.title, b.book_id
LIMIT 10;

-- Q2. Состояние фонда по категориям (агрегат по всему фонду).
-- Ожидаемо остаётся Seq Scan: читаются почти все книги/экземпляры,
-- индексы по category_id здесь не дают выигрыша (см. docs/performance.md).
EXPLAIN (ANALYZE, BUFFERS)
WITH copies_by_category AS (
    SELECT
        b.category_id,
        count(bc.copy_id) AS copies_total,
        count(*) FILTER (WHERE bc.status = 'available') AS copies_available,
        count(*) FILTER (WHERE bc.status = 'loaned') AS copies_loaned
    FROM books b
    LEFT JOIN book_copies bc ON bc.book_id = b.book_id
    GROUP BY b.category_id
)
SELECT c.category_id, c.name, cc.copies_total, cc.copies_available, cc.copies_loaned
FROM categories c
LEFT JOIN copies_by_category cc ON cc.category_id = c.category_id
ORDER BY cc.copies_total DESC, c.name;

-- Q3. Просроченные активные выдачи (условие эквивалентно v_active_loan_details:
-- срок истёк до начала текущих суток UTC).
-- До: Seq Scan по loans (фильтр по status/due_at без подходящего индекса).
-- После: частичный индекс loans_status_due_idx (status='active').
EXPLAIN (ANALYZE, BUFFERS)
SELECT l.loan_id, l.reader_id, l.due_at, b.title
FROM loans l
JOIN book_copies bc ON bc.copy_id = l.copy_id
JOIN books b ON b.book_id = bc.book_id
WHERE l.status = 'active'
  AND l.due_at < (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
ORDER BY l.due_at, l.loan_id
LIMIT 100;

-- Q4. Число и сумма оплаченных штрафов, начисленных за последние 30 дней.
-- Для unpaid уже есть частичный индекс 0002 (fines_reader_unpaid_idx), поэтому
-- новый составной индекс проверяем на статусе paid.
-- До: Seq Scan по fines (99 536 строк).
-- После: индекс fines_status_assessed_idx (status, assessed_at).
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*) AS fines_count, COALESCE(sum(amount), 0) AS fines_total
FROM fines
WHERE status = 'paid'
  AND assessed_at >= now() - interval '30 days';

-- Q5. Брони конкретной книги в разрезе статусов.
-- До: Seq Scan по reservations (25 000 строк).
-- После: индекс reservations_book_status_idx (book_id, status).
EXPLAIN (ANALYZE, BUFFERS)
SELECT status, count(*) AS reservations_count
FROM reservations
WHERE book_id = 10799
GROUP BY status
ORDER BY status;

-- Q6. История выдач конкретного читателя (последние 20).
-- До: Seq Scan + Sort по loans; частичный loans_reader_active_idx не покрывает
-- историю возвращённых/утраченных выдач.
-- После: индекс loans_reader_history_idx (reader_id, issued_at DESC).
EXPLAIN (ANALYZE, BUFFERS)
SELECT loan_id, copy_id, issued_at, due_at, status
FROM loans
WHERE reader_id = 18883
ORDER BY issued_at DESC
LIMIT 20;

-- Q7. Каталог: книги категории и издательства, первые 20 по названию.
-- До: Seq Scan + Sort по books (12 000 строк).
-- После: bitmap-объединение books_category_id_idx и books_publisher_id_idx.
EXPLAIN (ANALYZE, BUFFERS)
SELECT book_id, title, publication_year
FROM books
WHERE category_id = 3
  AND publisher_id = 7
ORDER BY title
LIMIT 20;
