-- ============================================================================
-- Информационная система библиотеки
-- Эталонная схема БД (PostgreSQL 17+)
--
-- Назначение файла:
--   1. Исходник для первичной миграции Alembic (0001_initial_schema).
--   2. Готовая DDL-схема для импорта в сервисы построения ER-диаграмм
--      (ChartDB, drawDB и аналогичные).
--   3. Справочник по таблицам, ключам и ограничениям для команды.
--
-- Файл содержит 13 предметных таблиц и 3 служебные:
--   предметные: publishers, authors, categories, books, book_authors,
--               book_copies, reader_categories, readers, employees,
--               loans, loan_returns, reservations, fines
--   служебные:  user_accounts, audit_log, load_errors
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Справочники каталога
-- ----------------------------------------------------------------------------

CREATE TABLE publishers (
    publisher_id bigint GENERATED ALWAYS AS IDENTITY,
    name         varchar(200) NOT NULL,
    city         varchar(100),
    website      varchar(255),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT publishers_pk PRIMARY KEY (publisher_id),
    CONSTRAINT publishers_name_uq UNIQUE (name),
    CONSTRAINT publishers_name_not_blank_chk CHECK (btrim(name) <> ''),
    CONSTRAINT publishers_website_chk CHECK (website IS NULL OR website ~ '^https?://[^[:space:]]+$')
);

COMMENT ON TABLE publishers IS 'Издательства';
COMMENT ON COLUMN publishers.website IS 'Сайт издательства (http/https), необязателен';

CREATE TABLE authors (
    author_id    bigint GENERATED ALWAYS AS IDENTITY,
    last_name    varchar(100) NOT NULL,
    first_name   varchar(100) NOT NULL,
    middle_name  varchar(100),
    country      varchar(100),
    biography    text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT authors_pk PRIMARY KEY (author_id),
    CONSTRAINT authors_last_name_not_blank_chk CHECK (btrim(last_name) <> ''),
    CONSTRAINT authors_first_name_not_blank_chk CHECK (btrim(first_name) <> '')
);

COMMENT ON TABLE authors IS 'Авторы книг';

CREATE TABLE categories (
    category_id bigint GENERATED ALWAYS AS IDENTITY,
    name        varchar(100) NOT NULL,
    description text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT categories_pk PRIMARY KEY (category_id),
    CONSTRAINT categories_name_uq UNIQUE (name),
    CONSTRAINT categories_name_not_blank_chk CHECK (btrim(name) <> '')
);

COMMENT ON TABLE categories IS 'Жанры и тематические категории книг';

-- ----------------------------------------------------------------------------
-- Каталог книг (библиографические записи) и связь M:N с авторами
-- ----------------------------------------------------------------------------

CREATE TABLE books (
    book_id          bigint GENERATED ALWAYS AS IDENTITY,
    title            varchar(300) NOT NULL,
    subtitle         varchar(300),
    isbn             varchar(20),
    publication_year smallint NOT NULL,
    language_code    varchar(5) NOT NULL DEFAULT 'ru',
    publisher_id     bigint NOT NULL,
    category_id      bigint NOT NULL,
    pages            smallint,
    description      text,
    added_at         timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT books_pk PRIMARY KEY (book_id),
    CONSTRAINT books_isbn_uq UNIQUE (isbn),
    CONSTRAINT books_title_not_blank_chk CHECK (btrim(title) <> ''),
    CONSTRAINT books_isbn_format_chk CHECK (isbn IS NULL OR isbn ~ '^[0-9Xx -]{10,20}$'),
    CONSTRAINT books_publication_year_chk CHECK (publication_year BETWEEN 1400 AND 2100),
    CONSTRAINT books_language_code_chk CHECK (language_code ~ '^[a-z]{2,3}$'),
    CONSTRAINT books_pages_chk CHECK (pages IS NULL OR pages > 0),
    CONSTRAINT books_publisher_fk FOREIGN KEY (publisher_id)
        REFERENCES publishers (publisher_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT books_category_fk FOREIGN KEY (category_id)
        REFERENCES categories (category_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE books IS 'Библиографические записи книг (изданий)';
COMMENT ON COLUMN books.isbn IS 'ISBN-10/13; допускаются дефисы и пробелы, NULL для изданий без ISBN';
COMMENT ON COLUMN books.publication_year IS 'Год издания; для нескольких изданий одной книги создаётся отдельная запись';

CREATE TABLE book_authors (
    book_id      bigint NOT NULL,
    author_id    bigint NOT NULL,
    author_order smallint NOT NULL DEFAULT 1,
    CONSTRAINT book_authors_pk PRIMARY KEY (book_id, author_id),
    CONSTRAINT book_authors_order_uq UNIQUE (book_id, author_order),
    CONSTRAINT book_authors_order_chk CHECK (author_order > 0),
    CONSTRAINT book_authors_book_fk FOREIGN KEY (book_id)
        REFERENCES books (book_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT book_authors_author_fk FOREIGN KEY (author_id)
        REFERENCES authors (author_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE book_authors IS 'Связь M:N между книгами и авторами с порядком соавторства';

-- ----------------------------------------------------------------------------
-- Физический фонд: экземпляры книг
-- ----------------------------------------------------------------------------

CREATE TABLE book_copies (
    copy_id           bigint GENERATED ALWAYS AS IDENTITY,
    book_id           bigint NOT NULL,
    inventory_number  varchar(30) NOT NULL,
    barcode           varchar(50) NOT NULL,
    shelf_location    varchar(100),
    copy_condition    varchar(20) NOT NULL DEFAULT 'good',
    status            varchar(20) NOT NULL DEFAULT 'available',
    acquired_at       date NOT NULL DEFAULT CURRENT_DATE,
    replacement_price numeric(10, 2) NOT NULL DEFAULT 0,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT book_copies_pk PRIMARY KEY (copy_id),
    CONSTRAINT book_copies_inventory_number_uq UNIQUE (inventory_number),
    CONSTRAINT book_copies_barcode_uq UNIQUE (barcode),
    CONSTRAINT book_copies_inventory_number_not_blank_chk CHECK (btrim(inventory_number) <> ''),
    CONSTRAINT book_copies_barcode_not_blank_chk CHECK (btrim(barcode) <> ''),
    CONSTRAINT book_copies_condition_chk CHECK (copy_condition IN ('new', 'good', 'worn', 'damaged')),
    CONSTRAINT book_copies_status_chk CHECK (status IN ('available', 'loaned', 'reserved', 'written_off', 'lost')),
    CONSTRAINT book_copies_replacement_price_chk CHECK (replacement_price >= 0),
    CONSTRAINT book_copies_book_fk FOREIGN KEY (book_id)
        REFERENCES books (book_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE book_copies IS 'Физические экземпляры книг библиотечного фонда';
COMMENT ON COLUMN book_copies.status IS
    'Агрегированное состояние экземпляра. Поддерживается процедурами/триггерами обслуживания: available, loaned, reserved, written_off, lost';

-- ----------------------------------------------------------------------------
-- Читатели и сотрудники
-- ----------------------------------------------------------------------------

CREATE TABLE reader_categories (
    reader_category_id bigint GENERATED ALWAYS AS IDENTITY,
    name               varchar(50) NOT NULL,
    max_active_loans   smallint NOT NULL,
    loan_days          smallint NOT NULL,
    daily_fine         numeric(10, 2) NOT NULL,
    max_unpaid_fine    numeric(10, 2) NOT NULL DEFAULT 0,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT reader_categories_pk PRIMARY KEY (reader_category_id),
    CONSTRAINT reader_categories_name_uq UNIQUE (name),
    CONSTRAINT reader_categories_name_not_blank_chk CHECK (btrim(name) <> ''),
    CONSTRAINT reader_categories_max_active_loans_chk CHECK (max_active_loans > 0),
    CONSTRAINT reader_categories_loan_days_chk CHECK (loan_days > 0),
    CONSTRAINT reader_categories_daily_fine_chk CHECK (daily_fine >= 0),
    CONSTRAINT reader_categories_max_unpaid_fine_chk CHECK (max_unpaid_fine >= 0)
);

COMMENT ON TABLE reader_categories IS
    'Категории читателей с правилами обслуживания: лимит выдач, срок, ставка штрафа и допустимый долг';

CREATE TABLE readers (
    reader_id          bigint GENERATED ALWAYS AS IDENTITY,
    ticket_number      varchar(20) NOT NULL,
    last_name          varchar(100) NOT NULL,
    first_name         varchar(100) NOT NULL,
    middle_name        varchar(100),
    email              varchar(255) NOT NULL,
    phone              varchar(20),
    birth_date         date,
    reader_category_id bigint NOT NULL,
    registered_at      date NOT NULL DEFAULT CURRENT_DATE,
    status             varchar(20) NOT NULL DEFAULT 'active',
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    block_reason       text,
    CONSTRAINT readers_pk PRIMARY KEY (reader_id),
    CONSTRAINT readers_ticket_number_uq UNIQUE (ticket_number),
    CONSTRAINT readers_email_uq UNIQUE (email),
    CONSTRAINT readers_ticket_number_not_blank_chk CHECK (btrim(ticket_number) <> ''),
    CONSTRAINT readers_last_name_not_blank_chk CHECK (btrim(last_name) <> ''),
    CONSTRAINT readers_first_name_not_blank_chk CHECK (btrim(first_name) <> ''),
    CONSTRAINT readers_email_format_chk CHECK (email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    CONSTRAINT readers_phone_format_chk CHECK (phone IS NULL OR phone ~ '^[0-9+() -]{5,20}$'),
    CONSTRAINT readers_birth_date_chk CHECK (birth_date IS NULL OR birth_date >= DATE '1900-01-01'),
    CONSTRAINT readers_status_chk CHECK (status IN ('active', 'blocked', 'archived')),
    CONSTRAINT readers_reader_category_fk FOREIGN KEY (reader_category_id)
        REFERENCES reader_categories (reader_category_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE readers IS 'Читатели библиотеки (без учётных данных для входа — они в user_accounts)';
COMMENT ON COLUMN readers.status IS 'active — обслуживается; blocked — ручная блокировка; archived — архивная запись';

CREATE TABLE employees (
    employee_id      bigint GENERATED ALWAYS AS IDENTITY,
    personnel_number varchar(20) NOT NULL,
    last_name        varchar(100) NOT NULL,
    first_name       varchar(100) NOT NULL,
    middle_name      varchar(100),
    email            varchar(255) NOT NULL,
    position         varchar(100) NOT NULL,
    hired_at         date NOT NULL DEFAULT CURRENT_DATE,
    dismissed_at     date,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT employees_pk PRIMARY KEY (employee_id),
    CONSTRAINT employees_personnel_number_uq UNIQUE (personnel_number),
    CONSTRAINT employees_email_uq UNIQUE (email),
    CONSTRAINT employees_personnel_number_not_blank_chk CHECK (btrim(personnel_number) <> ''),
    CONSTRAINT employees_last_name_not_blank_chk CHECK (btrim(last_name) <> ''),
    CONSTRAINT employees_first_name_not_blank_chk CHECK (btrim(first_name) <> ''),
    CONSTRAINT employees_position_not_blank_chk CHECK (btrim(position) <> ''),
    CONSTRAINT employees_email_format_chk CHECK (email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    CONSTRAINT employees_dismissed_at_chk CHECK (dismissed_at IS NULL OR dismissed_at >= hired_at)
);

COMMENT ON TABLE employees IS 'Сотрудники библиотеки: библиотекари, администраторы, методисты';

-- ----------------------------------------------------------------------------
-- Обслуживание: выдачи, возвраты, брони, штрафы
-- ----------------------------------------------------------------------------

CREATE TABLE loans (
    loan_id    bigint GENERATED ALWAYS AS IDENTITY,
    copy_id    bigint NOT NULL,
    reader_id  bigint NOT NULL,
    issued_by  bigint NOT NULL,
    issued_at  timestamptz NOT NULL DEFAULT now(),
    due_at     timestamptz NOT NULL,
    status     varchar(10) NOT NULL DEFAULT 'active',
    notes      text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    renewed_count smallint NOT NULL DEFAULT 0,
    CONSTRAINT loans_renewed_count_chk CHECK (renewed_count BETWEEN 0 AND 2),
    CONSTRAINT loans_pk PRIMARY KEY (loan_id),
    CONSTRAINT loans_status_chk CHECK (status IN ('active', 'returned', 'lost')),
    CONSTRAINT loans_due_at_chk CHECK (due_at > issued_at),
    CONSTRAINT loans_copy_fk FOREIGN KEY (copy_id)
        REFERENCES book_copies (copy_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT loans_reader_fk FOREIGN KEY (reader_id)
        REFERENCES readers (reader_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT loans_issued_by_fk FOREIGN KEY (issued_by)
        REFERENCES employees (employee_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE loans IS 'Выдачи экземпляров книг читателям';
COMMENT ON COLUMN loans.status IS 'active — книга на руках; returned — есть запись в loan_returns; lost — экземпляр утрачен';

-- Не более одной активной выдачи одного экземпляра.
CREATE UNIQUE INDEX loans_one_active_per_copy_uq
    ON loans (copy_id)
    WHERE status = 'active';

CREATE TABLE loan_returns (
    loan_id          bigint NOT NULL,
    returned_at      timestamptz NOT NULL DEFAULT now(),
    accepted_by      bigint NOT NULL,
    return_condition varchar(20) NOT NULL,
    comment          text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT loan_returns_pk PRIMARY KEY (loan_id),
    CONSTRAINT loan_returns_condition_chk CHECK (return_condition IN ('good', 'worn', 'damaged')),
    CONSTRAINT loan_returns_loan_fk FOREIGN KEY (loan_id)
        REFERENCES loans (loan_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT loan_returns_accepted_by_fk FOREIGN KEY (accepted_by)
        REFERENCES employees (employee_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE loan_returns IS 'Факт возврата выдачи. Связь с loans — 1:0..1 (PK одновременно является FK)';

CREATE TABLE reservations (
    reservation_id    bigint GENERATED ALWAYS AS IDENTITY,
    reader_id         bigint NOT NULL,
    book_id           bigint NOT NULL,
    status            varchar(20) NOT NULL DEFAULT 'waiting',
    created_at        timestamptz NOT NULL DEFAULT now(),
    ready_at          timestamptz,
    expires_at        timestamptz,
    closed_at         timestamptz,
    ready_copy_id     bigint,
    fulfilled_loan_id bigint,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT reservations_pk PRIMARY KEY (reservation_id),
    CONSTRAINT reservations_status_chk CHECK (status IN ('waiting', 'ready', 'fulfilled', 'cancelled', 'expired')),
    CONSTRAINT reservations_fulfilled_loan_uq UNIQUE (fulfilled_loan_id),
    CONSTRAINT reservations_state_chk CHECK (
        (
            status = 'waiting'
            AND ready_copy_id IS NULL
            AND ready_at IS NULL
            AND expires_at IS NULL
            AND closed_at IS NULL
            AND fulfilled_loan_id IS NULL
        )
        OR (
            status = 'ready'
            AND ready_copy_id IS NOT NULL
            AND ready_at IS NOT NULL
            AND expires_at IS NOT NULL
            AND expires_at > ready_at
            AND closed_at IS NULL
            AND fulfilled_loan_id IS NULL
        )
        OR (
            status = 'fulfilled'
            AND ready_copy_id IS NOT NULL
            AND ready_at IS NOT NULL
            AND expires_at IS NOT NULL
            AND expires_at > ready_at
            AND closed_at IS NOT NULL
            AND fulfilled_loan_id IS NOT NULL
        )
        OR (
            status IN ('cancelled', 'expired')
            AND closed_at IS NOT NULL
            AND fulfilled_loan_id IS NULL
        )
    ),
    CONSTRAINT reservations_closed_at_chk CHECK (
        (closed_at IS NULL)
        OR (closed_at >= created_at AND (ready_at IS NULL OR closed_at >= ready_at))
    ),
    CONSTRAINT reservations_expires_at_chk CHECK (
        expires_at IS NULL OR ready_at IS NULL OR expires_at > ready_at
    ),
    CONSTRAINT reservations_reader_fk FOREIGN KEY (reader_id)
        REFERENCES readers (reader_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT reservations_book_fk FOREIGN KEY (book_id)
        REFERENCES books (book_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT reservations_ready_copy_fk FOREIGN KEY (ready_copy_id)
        REFERENCES book_copies (copy_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT reservations_fulfilled_loan_fk FOREIGN KEY (fulfilled_loan_id)
        REFERENCES loans (loan_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE reservations IS
    'Очередь бронирований книги. waiting -> ready -> fulfilled | cancelled | expired. Для ready/fulfilled обязательны экземпляр и срок хранения';
COMMENT ON COLUMN reservations.expires_at IS 'Срок, до которого читатель должен забрать закреплённый экземпляр';

-- Одна активная бронь книги одним читателем.
CREATE UNIQUE INDEX reservations_one_active_per_reader_book_uq
    ON reservations (reader_id, book_id)
    WHERE status IN ('waiting', 'ready');

-- Один экземпляр может быть закреплён только за одной готовой бронью.
CREATE UNIQUE INDEX reservations_one_ready_per_copy_uq
    ON reservations (ready_copy_id)
    WHERE status = 'ready' AND ready_copy_id IS NOT NULL;

CREATE TABLE fines (
    fine_id      bigint GENERATED ALWAYS AS IDENTITY,
    reader_id    bigint NOT NULL,
    loan_id      bigint,
    fine_type    varchar(20) NOT NULL,
    amount       numeric(10, 2) NOT NULL,
    reason       text NOT NULL,
    status       varchar(20) NOT NULL DEFAULT 'unpaid',
    assessed_at  timestamptz NOT NULL DEFAULT now(),
    closed_at    timestamptz,
    processed_by bigint,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fines_pk PRIMARY KEY (fine_id),
    CONSTRAINT fines_fine_type_chk CHECK (fine_type IN ('overdue', 'damage', 'loss', 'other')),
    CONSTRAINT fines_amount_chk CHECK (amount > 0),
    CONSTRAINT fines_reason_not_blank_chk CHECK (btrim(reason) <> ''),
    CONSTRAINT fines_status_chk CHECK (status IN ('unpaid', 'paid', 'waived')),
    CONSTRAINT fines_processing_state_chk CHECK (
        (status = 'unpaid' AND closed_at IS NULL AND processed_by IS NULL)
        OR (
            status IN ('paid', 'waived')
            AND closed_at IS NOT NULL
            AND processed_by IS NOT NULL
            AND closed_at >= assessed_at
        )
    ),
    CONSTRAINT fines_reader_fk FOREIGN KEY (reader_id)
        REFERENCES readers (reader_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fines_loan_fk FOREIGN KEY (loan_id)
        REFERENCES loans (loan_id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fines_processed_by_fk FOREIGN KEY (processed_by)
        REFERENCES employees (employee_id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

COMMENT ON TABLE fines IS 'Штрафы и задолженности читателей. Начисление и закрытие выполняются процедурами';
COMMENT ON COLUMN fines.closed_at IS 'Дата оплаты или списания штрафа; NULL для неоплаченного';

-- Один автоматический штраф за просрочку на одну выдачу.
CREATE UNIQUE INDEX fines_one_overdue_per_loan_uq
    ON fines (loan_id)
    WHERE fine_type = 'overdue' AND loan_id IS NOT NULL;

-- ----------------------------------------------------------------------------
-- Служебные таблицы (не учитываются в требовании «не менее 8 предметных»)
-- ----------------------------------------------------------------------------

CREATE TABLE user_accounts (
    user_id       bigint GENERATED ALWAYS AS IDENTITY,
    login         varchar(100) NOT NULL,
    password_hash varchar(255) NOT NULL,
    role          varchar(20) NOT NULL,
    reader_id     bigint,
    employee_id   bigint,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz,
    CONSTRAINT user_accounts_pk PRIMARY KEY (user_id),
    CONSTRAINT user_accounts_login_uq UNIQUE (login),
    CONSTRAINT user_accounts_reader_uq UNIQUE (reader_id),
    CONSTRAINT user_accounts_employee_uq UNIQUE (employee_id),
    CONSTRAINT user_accounts_login_not_blank_chk CHECK (btrim(login) <> ''),
    CONSTRAINT user_accounts_role_chk CHECK (role IN ('reader', 'librarian', 'admin')),
    CONSTRAINT user_accounts_role_link_chk CHECK (
        (role = 'reader' AND reader_id IS NOT NULL AND employee_id IS NULL)
        OR (role IN ('librarian', 'admin') AND employee_id IS NOT NULL AND reader_id IS NULL)
    ),
    CONSTRAINT user_accounts_reader_fk FOREIGN KEY (reader_id)
        REFERENCES readers (reader_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT user_accounts_employee_fk FOREIGN KEY (employee_id)
        REFERENCES employees (employee_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

COMMENT ON TABLE user_accounts IS
    'Учётные записи для входа. Связь с readers/employees — 1:0..1 в зависимости от роли. Пароли только в виде Argon2-хеша';

CREATE TABLE audit_log (
    audit_id       bigint GENERATED ALWAYS AS IDENTITY,
    entity_name    varchar(100) NOT NULL,
    entity_id      bigint,
    operation      varchar(10) NOT NULL,
    changed_at     timestamptz NOT NULL DEFAULT now(),
    db_user        name NOT NULL DEFAULT current_user,
    app_user_id    bigint,
    transaction_id bigint NOT NULL DEFAULT txid_current(),
    old_data       jsonb,
    new_data       jsonb,
    CONSTRAINT audit_log_pk PRIMARY KEY (audit_id),
    CONSTRAINT audit_log_operation_chk CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    CONSTRAINT audit_log_entity_name_not_blank_chk CHECK (btrim(entity_name) <> '')
);

COMMENT ON TABLE audit_log IS
    'Журнал аудита изменений значимых сущностей (заполняется триггерами). Не имеет FK, чтобы история переживала удаление объектов';

CREATE TABLE load_errors (
    error_id      bigint GENERATED ALWAYS AS IDENTITY,
    batch_id      uuid NOT NULL,
    source_file   text NOT NULL,
    row_number    integer NOT NULL,
    entity_type   varchar(50) NOT NULL,
    raw_data      jsonb NOT NULL,
    error_message text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT load_errors_pk PRIMARY KEY (error_id),
    CONSTRAINT load_errors_row_number_chk CHECK (row_number > 0),
    CONSTRAINT load_errors_error_message_not_blank_chk CHECK (btrim(error_message) <> '')
);

COMMENT ON TABLE load_errors IS 'Журнал отклонённых строк пакетной загрузки (batch loader)';

-- ----------------------------------------------------------------------------
-- Обслуживание (миграция 0002). Функции и триггеры: db/sql/0002_circulation.sql
-- ----------------------------------------------------------------------------
CREATE INDEX loans_reader_active_idx ON loans (reader_id) WHERE status = 'active';
CREATE INDEX reservations_queue_idx ON reservations (book_id, created_at) WHERE status = 'waiting';
CREATE INDEX fines_reader_unpaid_idx ON fines (reader_id) WHERE status = 'unpaid';

-- ----------------------------------------------------------------------------
-- Аналитика (миграция 0003_analytics). Полные определения представлений, MV и
-- функций — в db/sql/0003_analytics.sql; GRANT/REVOKE роли library_app — в
-- backend/alembic/versions/0003_analytics.py.
-- ----------------------------------------------------------------------------

-- Индексы под отчёты, фильтры API и внешние ключи.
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

-- Обычные представления (без password_hash и чувствительных полей):
--   v_book_availability  — книга, авторы, издательство, категория и экземпляры по статусам;
--   v_active_loan_details — активные выдачи, срок, days_overdue, is_overdue (UTC);
--   v_reader_debts        — активные/просроченные выдачи и неоплаченные штрафы читателя;
--   v_reservation_queue   — брони, позиция waiting-брони и время ожидания.
--
-- Материализованные представления (обновление: refresh_analytics() или
-- scripts.refresh_analytics.py, REFRESH MATERIALIZED VIEW CONCURRENTLY):
--   mv_popular_books          — рейтинг книг по выдачам (всего/90 дней/активные),
--                               уникальный индекс mv_popular_books_book_uq (book_id),
--                               индекс mv_popular_books_total_loans_idx (total_loans DESC, book_id);
--   mv_library_monthly_stats  — помесячные выдачи, возвраты, утраты и штрафы,
--                               уникальный индекс mv_library_monthly_stats_month_uq (month).

-- SECURITY DEFINER функции (фиксированный search_path = public, pg_temp):
--   refresh_analytics() — обновляет оба MV через CONCURRENTLY, возвращает timestamptz;
--   get_audit_log(...)  — чтение audit_log для admin-API с фильтрами и пагинацией;
--   count_audit_log(...) — общее число записей audit_log по тем же фильтрам;
--   set_account_password(bigint, text) — смена/сброс Argon2-хеша без UPDATE(password_hash).
