-- Срез участника 3: аналитика, отчёты, индексы, аудит-API и администрирование.
-- Выполняется миграцией 0003_analytics. Владелец всех объектов — владелец схемы;
-- роли приложения выдаются только SELECT на представления/MV и EXECUTE на функции.

-- 1. Индексы под аналитику, отчёты и типовые фильтры API --------------------
CREATE INDEX books_publisher_id_idx ON books (publisher_id);
CREATE INDEX books_category_id_idx ON books (category_id);
CREATE INDEX book_authors_author_id_idx ON book_authors (author_id);
CREATE INDEX book_copies_book_status_idx ON book_copies (book_id, status);
CREATE INDEX readers_category_idx ON readers (reader_category_id);
CREATE INDEX readers_status_category_idx ON readers (status, reader_category_id);

CREATE INDEX loans_reader_history_idx ON loans (reader_id, issued_at DESC);
CREATE INDEX loans_status_due_idx ON loans (status, due_at) WHERE status = 'active';
CREATE INDEX loans_copy_id_idx ON loans (copy_id);
CREATE INDEX loans_issued_at_idx ON loans (issued_at);
CREATE INDEX loan_returns_returned_at_idx ON loan_returns (returned_at);

CREATE INDEX reservations_book_status_idx ON reservations (book_id, status);
CREATE INDEX reservations_reader_status_idx ON reservations (reader_id, status);

CREATE INDEX fines_reader_status_idx ON fines (reader_id, status);
CREATE INDEX fines_status_assessed_idx ON fines (status, assessed_at);
CREATE INDEX fines_loan_id_idx ON fines (loan_id);

CREATE INDEX audit_log_entity_idx ON audit_log (entity_name, entity_id, changed_at DESC);
CREATE INDEX audit_log_changed_at_idx ON audit_log (changed_at DESC);
CREATE INDEX audit_log_app_user_idx ON audit_log (app_user_id, changed_at DESC);

-- 2. Обычные представления ---------------------------------------------------
-- Пароли и прочие чувствительные поля в представления не включаются.
CREATE VIEW v_book_availability AS
SELECT
    b.book_id,
    b.title,
    b.isbn,
    b.publication_year,
    b.language_code,
    p.publisher_id,
    p.name AS publisher_name,
    c.category_id,
    c.name AS category_name,
    COALESCE(a.authors, '') AS authors,
    COALESCE(cp.copies_total, 0)::integer AS copies_total,
    COALESCE(cp.copies_available, 0)::integer AS copies_available,
    COALESCE(cp.copies_loaned, 0)::integer AS copies_loaned,
    COALESCE(cp.copies_reserved, 0)::integer AS copies_reserved,
    COALESCE(cp.copies_written_off, 0)::integer AS copies_written_off,
    COALESCE(cp.copies_lost, 0)::integer AS copies_lost
FROM books b
JOIN publishers p ON p.publisher_id = b.publisher_id
JOIN categories c ON c.category_id = b.category_id
LEFT JOIN LATERAL (
    SELECT string_agg(
               concat_ws(' ', au.last_name, au.first_name, au.middle_name),
               ', ' ORDER BY ba.author_order, au.author_id
           ) AS authors
    FROM book_authors ba
    JOIN authors au ON au.author_id = ba.author_id
    WHERE ba.book_id = b.book_id
) a ON true
LEFT JOIN LATERAL (
    SELECT
        count(*) AS copies_total,
        count(*) FILTER (WHERE bc.status = 'available') AS copies_available,
        count(*) FILTER (WHERE bc.status = 'loaned') AS copies_loaned,
        count(*) FILTER (WHERE bc.status = 'reserved') AS copies_reserved,
        count(*) FILTER (WHERE bc.status = 'written_off') AS copies_written_off,
        count(*) FILTER (WHERE bc.status = 'lost') AS copies_lost
    FROM book_copies bc
    WHERE bc.book_id = b.book_id
) cp ON true;

COMMENT ON VIEW v_book_availability IS
    'Книга с авторами, издательством, категорией и количеством экземпляров по статусам';

-- Просрочка в днях считается по календарным дням UTC (как штраф в lib_assess_overdue).
-- is_overdue отражает политику штрафа: due_at в прошлом календарном дне UTC.
CREATE VIEW v_active_loan_details AS
SELECT
    l.loan_id,
    l.copy_id,
    bc.barcode,
    b.book_id,
    b.title AS book_title,
    l.reader_id,
    concat_ws(' ', r.last_name, r.first_name, r.middle_name) AS reader_name,
    r.ticket_number,
    l.issued_at,
    l.due_at,
    l.renewed_count,
    GREATEST(
        0,
        (now() AT TIME ZONE 'UTC')::date - (l.due_at AT TIME ZONE 'UTC')::date
    )::integer AS days_overdue,
    ((now() AT TIME ZONE 'UTC')::date > (l.due_at AT TIME ZONE 'UTC')::date) AS is_overdue
FROM loans l
JOIN book_copies bc ON bc.copy_id = l.copy_id
JOIN books b ON b.book_id = bc.book_id
JOIN readers r ON r.reader_id = l.reader_id
WHERE l.status = 'active';

COMMENT ON VIEW v_active_loan_details IS
    'Активные выдачи с читателем, книгой, экземпляром, сроком и просрочкой в днях';

CREATE VIEW v_reader_debts AS
SELECT
    r.reader_id,
    r.ticket_number,
    concat_ws(' ', r.last_name, r.first_name, r.middle_name) AS reader_name,
    r.status AS reader_status,
    rc.reader_category_id,
    rc.name AS category_name,
    rc.max_active_loans,
    rc.max_unpaid_fine,
    COALESCE(loans.active_loans, 0)::integer AS active_loans,
    COALESCE(loans.overdue_loans, 0)::integer AS overdue_loans,
    COALESCE(fines.unpaid_fines_total, 0)::numeric(10, 2) AS unpaid_fines_total,
    (COALESCE(fines.unpaid_fines_total, 0) > rc.max_unpaid_fine) AS exceeds_unpaid_limit,
    (COALESCE(fines.unpaid_fines_total, 0) > 0) AS has_unpaid_fines
FROM readers r
JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
LEFT JOIN LATERAL (
    SELECT
        count(*) AS active_loans,
        count(*) FILTER (
            WHERE (now() AT TIME ZONE 'UTC')::date > (l.due_at AT TIME ZONE 'UTC')::date
        ) AS overdue_loans
    FROM loans l
    WHERE l.reader_id = r.reader_id AND l.status = 'active'
) loans ON true
LEFT JOIN LATERAL (
    SELECT COALESCE(sum(f.amount), 0) AS unpaid_fines_total
    FROM fines f
    WHERE f.reader_id = r.reader_id AND f.status = 'unpaid'
) fines ON true;

COMMENT ON VIEW v_reader_debts IS
    'Читатель: активные выдачи, просрочки, сумма неоплаченных штрафов и превышение лимита';

CREATE VIEW v_reservation_queue AS
SELECT
    res.reservation_id,
    res.book_id,
    b.title AS book_title,
    res.reader_id,
    concat_ws(' ', r.last_name, r.first_name, r.middle_name) AS reader_name,
    r.ticket_number,
    r.status AS reader_status,
    res.status,
    res.created_at,
    res.ready_at,
    res.expires_at,
    res.closed_at,
    res.ready_copy_id,
    res.fulfilled_loan_id,
    CASE
        WHEN res.status = 'waiting' THEN
            row_number() OVER (
                PARTITION BY res.book_id, res.status
                ORDER BY res.created_at, res.reservation_id
            )
    END::integer AS queue_position,
    GREATEST(
        0,
        floor(
            EXTRACT(
                EPOCH FROM (COALESCE(res.ready_at, res.closed_at, now()) - res.created_at)
            ) / 86400
        )
    )::integer AS wait_days
FROM reservations res
JOIN books b ON b.book_id = res.book_id
JOIN readers r ON r.reader_id = res.reader_id;

COMMENT ON VIEW v_reservation_queue IS
    'Очередь броней: позиция waiting-брони в книге и время ожидания в днях';

-- 3. Материализованные представления ----------------------------------------
-- Обновляются функцией refresh_analytics() (CONCURRENTLY, нужен уникальный индекс)
-- или скриптом scripts.refresh_analytics (DSN владельца схемы).
CREATE MATERIALIZED VIEW mv_popular_books AS
WITH loan_stats AS (
    SELECT
        bc.book_id,
        count(*) AS total_loans,
        count(*) FILTER (WHERE l.issued_at >= now() - interval '90 days') AS loans_last_90_days,
        max(l.issued_at) AS last_loan_at,
        count(*) FILTER (WHERE l.status = 'active') AS active_loans
    FROM loans l
    JOIN book_copies bc ON bc.copy_id = l.copy_id
    GROUP BY bc.book_id
),
author_list AS (
    SELECT
        ba.book_id,
        string_agg(
            concat_ws(' ', au.last_name, au.first_name, au.middle_name),
            ', ' ORDER BY ba.author_order, au.author_id
        ) AS authors
    FROM book_authors ba
    JOIN authors au ON au.author_id = ba.author_id
    GROUP BY ba.book_id
)
SELECT
    b.book_id,
    b.title,
    COALESCE(al.authors, '') AS authors,
    c.name AS category_name,
    p.name AS publisher_name,
    COALESCE(ls.total_loans, 0)::bigint AS total_loans,
    COALESCE(ls.loans_last_90_days, 0)::bigint AS loans_last_90_days,
    ls.last_loan_at,
    COALESCE(ls.active_loans, 0)::bigint AS active_loans
FROM books b
JOIN categories c ON c.category_id = b.category_id
JOIN publishers p ON p.publisher_id = b.publisher_id
LEFT JOIN author_list al ON al.book_id = b.book_id
LEFT JOIN loan_stats ls ON ls.book_id = b.book_id;

CREATE UNIQUE INDEX mv_popular_books_book_uq ON mv_popular_books (book_id);
CREATE INDEX mv_popular_books_total_loans_idx ON mv_popular_books (total_loans DESC, book_id);

COMMENT ON MATERIALIZED VIEW mv_popular_books IS
    'Рейтинг книг по выдачам (всего, за 90 дней до обновления MV, активные выдачи)';

CREATE MATERIALIZED VIEW mv_library_monthly_stats AS
WITH bounds AS (
    SELECT
        date_trunc('month', LEAST(
            COALESCE((SELECT min(issued_at) FROM loans), now()),
            COALESCE((SELECT min(returned_at) FROM loan_returns), now()),
            COALESCE((SELECT min(assessed_at) FROM fines), now())
        ) AT TIME ZONE 'UTC')::date AS min_month,
        date_trunc('month', GREATEST(
            COALESCE((SELECT max(issued_at) FROM loans), now()),
            COALESCE((SELECT max(returned_at) FROM loan_returns), now()),
            COALESCE((SELECT max(assessed_at) FROM fines), now())
        ) AT TIME ZONE 'UTC')::date AS max_month
),
months AS (
    SELECT generate_series(min_month, max_month, interval '1 month')::date AS month
    FROM bounds
),
loans_issued AS (
    SELECT date_trunc('month', issued_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loans
    GROUP BY 1
),
loans_returned AS (
    SELECT date_trunc('month', returned_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loan_returns
    GROUP BY 1
),
loans_lost AS (
    SELECT date_trunc('month', updated_at AT TIME ZONE 'UTC')::date AS month, count(*) AS cnt
    FROM loans
    WHERE status = 'lost'
    GROUP BY 1
),
fines_assessed AS (
    SELECT
        date_trunc('month', assessed_at AT TIME ZONE 'UTC')::date AS month,
        count(*) AS cnt,
        sum(amount) AS amount
    FROM fines
    GROUP BY 1
),
fines_closed AS (
    SELECT
        date_trunc('month', closed_at AT TIME ZONE 'UTC')::date AS month,
        sum(amount) AS amount
    FROM fines
    WHERE closed_at IS NOT NULL AND status IN ('paid', 'waived')
    GROUP BY 1
)
SELECT
    m.month,
    COALESCE(li.cnt, 0)::bigint AS loans_issued,
    COALESCE(lr.cnt, 0)::bigint AS loans_returned,
    COALESCE(ll.cnt, 0)::bigint AS loans_lost,
    COALESCE(fa.cnt, 0)::bigint AS fines_assessed_count,
    COALESCE(fa.amount, 0)::numeric(12, 2) AS fines_assessed_amount,
    COALESCE(fc.amount, 0)::numeric(12, 2) AS fines_closed_amount
FROM months m
LEFT JOIN loans_issued li ON li.month = m.month
LEFT JOIN loans_returned lr ON lr.month = m.month
LEFT JOIN loans_lost ll ON ll.month = m.month
LEFT JOIN fines_assessed fa ON fa.month = m.month
LEFT JOIN fines_closed fc ON fc.month = m.month
ORDER BY m.month;

CREATE UNIQUE INDEX mv_library_monthly_stats_month_uq ON mv_library_monthly_stats (month);

COMMENT ON MATERIALIZED VIEW mv_library_monthly_stats IS
    'Помесячная динамика выдач, возвратов, утрат и штрафов (месяцы UTC)';

-- 4. Функции обслуживания аналитики и администрирования ---------------------
CREATE FUNCTION refresh_analytics() RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_popular_books;
    REFRESH MATERIALIZED VIEW CONCURRENTLY public.mv_library_monthly_stats;
    RETURN clock_timestamp();
END $$;

COMMENT ON FUNCTION refresh_analytics() IS
    'Обновляет аналитические MV (CONCURRENTLY); вызывается владельцем или через API администратора';

-- Чтение audit_log для административного API без выдачи прямых прав на таблицу.
CREATE FUNCTION get_audit_log(
    p_entity_name text DEFAULT NULL,
    p_entity_id bigint DEFAULT NULL,
    p_operation text DEFAULT NULL,
    p_changed_from timestamptz DEFAULT NULL,
    p_changed_to timestamptz DEFAULT NULL,
    p_app_user_id bigint DEFAULT NULL,
    p_limit integer DEFAULT 50,
    p_offset integer DEFAULT 0
) RETURNS TABLE (
    audit_id bigint,
    entity_name varchar(100),
    entity_id bigint,
    operation varchar(10),
    changed_at timestamptz,
    db_user name,
    app_user_id bigint,
    transaction_id bigint,
    old_data jsonb,
    new_data jsonb
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT a.audit_id, a.entity_name, a.entity_id, a.operation, a.changed_at, a.db_user,
           a.app_user_id, a.transaction_id, a.old_data, a.new_data
    FROM public.audit_log a
    WHERE (p_entity_name IS NULL OR a.entity_name = p_entity_name)
      AND (p_entity_id IS NULL OR a.entity_id = p_entity_id)
      AND (p_operation IS NULL OR a.operation = p_operation)
      AND (p_changed_from IS NULL OR a.changed_at >= p_changed_from)
      AND (p_changed_to IS NULL OR a.changed_at <= p_changed_to)
      AND (p_app_user_id IS NULL OR a.app_user_id = p_app_user_id)
    ORDER BY a.changed_at DESC, a.audit_id DESC
    LIMIT GREATEST(1, LEAST(COALESCE(p_limit, 50), 200))
    OFFSET GREATEST(COALESCE(p_offset, 0), 0);
$$;

CREATE FUNCTION count_audit_log(
    p_entity_name text DEFAULT NULL,
    p_entity_id bigint DEFAULT NULL,
    p_operation text DEFAULT NULL,
    p_changed_from timestamptz DEFAULT NULL,
    p_changed_to timestamptz DEFAULT NULL,
    p_app_user_id bigint DEFAULT NULL
) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT count(*)
    FROM public.audit_log a
    WHERE (p_entity_name IS NULL OR a.entity_name = p_entity_name)
      AND (p_entity_id IS NULL OR a.entity_id = p_entity_id)
      AND (p_operation IS NULL OR a.operation = p_operation)
      AND (p_changed_from IS NULL OR a.changed_at >= p_changed_from)
      AND (p_changed_to IS NULL OR a.changed_at <= p_changed_to)
      AND (p_app_user_id IS NULL OR a.app_user_id = p_app_user_id);
$$;

-- Смена/сброс пароля: роль приложения не имеет права UPDATE(password_hash)
-- напрямую, хеш Argon2 передаётся из API и записывается этой функцией.
CREATE FUNCTION set_account_password(p_user_id bigint, p_password_hash text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF p_password_hash IS NULL OR btrim(p_password_hash) = '' OR length(p_password_hash) > 255 THEN
        RAISE EXCEPTION 'Некорректный хеш пароля' USING ERRCODE = '22023';
    END IF;
    UPDATE public.user_accounts SET password_hash = p_password_hash WHERE user_id = p_user_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Учётная запись не найдена' USING ERRCODE = 'P0002';
    END IF;
END $$;
