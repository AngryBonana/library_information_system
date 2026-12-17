"""Аналитический слой: представления, MV, индексы и минимальные права library_app."""

from __future__ import annotations

import psycopg
import pytest

from tests.conftest import TEST_DATABASE_URL, normalize_dsn
from tests.helpers import seed_catalog, seed_reader, seed_staff

VIEWS = (
    "v_book_availability",
    "v_active_loan_details",
    "v_reader_debts",
    "v_reservation_queue",
)
MATERIALIZED_VIEWS = ("mv_popular_books", "mv_library_monthly_stats")
FUNCTIONS = (
    "refresh_analytics()",
    "get_audit_log(text, bigint, text, timestamptz, timestamptz, bigint, integer, integer)",
    "count_audit_log(text, bigint, text, timestamptz, timestamptz, bigint)",
    "set_account_password(bigint, text)",
)
KEY_INDEXES = (
    "books_publisher_id_idx",
    "books_category_id_idx",
    "book_authors_author_id_idx",
    "book_copies_book_status_idx",
    "loans_reader_history_idx",
    "loans_status_due_idx",
    "loans_copy_id_idx",
    "loans_issued_at_idx",
    "loan_returns_returned_at_idx",
    "reservations_book_status_idx",
    "fines_reader_status_idx",
    "fines_status_assessed_idx",
    "audit_log_entity_idx",
    "mv_popular_books_book_uq",
    "mv_library_monthly_stats_month_uq",
)


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def test_analytics_objects_exist_and_indexes_present(owner_db):
    for view in VIEWS:
        kind = one(owner_db, "SELECT relkind FROM pg_class WHERE relname = %s", view)
        assert kind == "v"
    for view in MATERIALIZED_VIEWS:
        kind = one(owner_db, "SELECT relkind FROM pg_class WHERE relname = %s", view)
        assert kind == "m"

    indexes = {
        row[0]
        for row in owner_db.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()
    }
    assert set(KEY_INDEXES) <= indexes

    sensitive_columns = owner_db.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ANY(%s) "
        "AND column_name IN ('password_hash', 'password')",
        (list(VIEWS + MATERIALIZED_VIEWS),),
    ).fetchall()
    assert sensitive_columns == []


def test_views_content_and_refresh(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    first = seed_reader(owner_db, password_hash, login="r1@test.local")
    second = seed_reader(owner_db, password_hash, login="r2@test.local")

    avail = owner_db.execute(
        "SELECT authors, copies_total, copies_available, copies_loaned "
        "FROM v_book_availability WHERE book_id = %s",
        (ids["book_id"],),
    ).fetchone()
    assert avail[0] == "Иванов Иван Иванович"
    assert avail[1:] == (1, 1, 0)

    loan_id = one(
        owner_db,
        "SELECT issue_loan(%s, %s, %s)",
        ids["copy_id"],
        first["reader_id"],
        staff["employee_id"],
    )
    active = owner_db.execute(
        "SELECT days_overdue, is_overdue, reader_name, book_title "
        "FROM v_active_loan_details WHERE loan_id = %s",
        (loan_id,),
    ).fetchone()
    assert active[0] == 0
    assert active[1] is False
    assert active[2] == "Тестов Читатель"
    assert active[3] == "Тестовая книга"

    owner_db.execute(
        "UPDATE loans SET issued_at = now() - interval '13 days', "
        "due_at = now() - interval '3 days' WHERE loan_id = %s",
        (loan_id,),
    )
    overdue = owner_db.execute(
        "SELECT days_overdue, is_overdue FROM v_active_loan_details WHERE loan_id = %s",
        (loan_id,),
    ).fetchone()
    assert overdue == (3, True)

    # Просроченный возврат создаёт штраф; увеличиваем его вручную выше лимита.
    one(owner_db, "SELECT return_loan(%s, %s, 'good')", loan_id, staff["employee_id"])
    fine_id = one(owner_db, "SELECT fine_id FROM fines WHERE loan_id = %s", loan_id)
    owner_db.execute("UPDATE fines SET amount = 350.00 WHERE fine_id = %s", (fine_id,))
    debt = owner_db.execute(
        "SELECT active_loans, overdue_loans, unpaid_fines_total, "
        "has_unpaid_fines, exceeds_unpaid_limit FROM v_reader_debts WHERE reader_id = %s",
        (first["reader_id"],),
    ).fetchone()
    assert debt[0] == 0
    assert float(debt[2]) == 350.0
    assert debt[3] is True
    assert debt[4] is True

    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status, created_at) "
        "VALUES (%s, %s, 'waiting', now() - interval '2 hours')",
        (second["reader_id"], ids["book_id"]),
    )
    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status, created_at) "
        "VALUES (%s, %s, 'waiting', now() - interval '1 hour')",
        (first["reader_id"], ids["book_id"]),
    )
    queue = owner_db.execute(
        "SELECT reservation_id, queue_position, wait_days FROM v_reservation_queue "
        "WHERE book_id = %s ORDER BY queue_position",
        (ids["book_id"],),
    ).fetchall()
    assert [row[1] for row in queue] == [1, 2]
    assert all(row[2] == 0 for row in queue)

    # До обновления MV не видит выдачу (была пустой), после refresh_analytics() — видит.
    assert one(owner_db, "SELECT count(*) FROM mv_popular_books") == 0
    owner_db.execute("SELECT refresh_analytics()")
    popular = owner_db.execute(
        "SELECT total_loans, active_loans, authors FROM mv_popular_books WHERE book_id = %s",
        (ids["book_id"],),
    ).fetchone()
    assert popular == (1, 0, "Иванов Иван Иванович")

    monthly = owner_db.execute(
        "SELECT sum(loans_issued), sum(loans_returned), sum(fines_assessed_count) "
        "FROM mv_library_monthly_stats"
    ).fetchone()
    assert monthly == (1, 1, 1)


def test_app_role_privileges_and_security_definer_helpers(owner_db):
    def table_priv(table: str, privilege: str) -> bool:
        return bool(
            owner_db.execute(
                "SELECT has_table_privilege('library_app', %s, %s)", (table, privilege)
            ).fetchone()[0]
        )

    for view in VIEWS + MATERIALIZED_VIEWS:
        assert table_priv(view, "SELECT"), view
    for view in MATERIALIZED_VIEWS:
        assert not table_priv(view, "INSERT")
        assert not table_priv(view, "UPDATE")
        assert not table_priv(view, "DELETE")

    for function in FUNCTIONS:
        assert owner_db.execute(
            "SELECT has_function_privilege('library_app', %s, 'EXECUTE')", (function,)
        ).fetchone()[0], function

    assert table_priv("employees", "INSERT")
    assert table_priv("employees", "UPDATE")
    assert table_priv("employees", "DELETE")
    assert table_priv("user_accounts", "SELECT")
    assert not table_priv("user_accounts", "INSERT")
    assert not table_priv("user_accounts", "UPDATE")
    assert not table_priv("audit_log", "SELECT")
    assert not table_priv("audit_log", "INSERT")
    assert not table_priv("load_errors", "SELECT")
    assert not table_priv("load_errors", "INSERT")
    assert not table_priv("loans", "UPDATE")
    assert not owner_db.execute("SELECT has_schema_privilege('library_app', 'public', 'CREATE')").fetchone()[
        0
    ]
    assert not owner_db.execute(
        "SELECT has_column_privilege('library_app', 'user_accounts', 'password_hash', 'UPDATE')"
    ).fetchone()[0]
    assert owner_db.execute(
        "SELECT has_column_privilege('library_app', 'user_accounts', 'password_hash', 'INSERT')"
    ).fetchone()[0]

    ids = seed_catalog(owner_db)
    owner_db.execute("UPDATE books SET title = 'Новое название' WHERE book_id = %s", (ids["book_id"],))

    with psycopg.connect(normalize_dsn(TEST_DATABASE_URL), autocommit=True) as app_conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("SELECT * FROM audit_log")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("UPDATE user_accounts SET password_hash = 'x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("SELECT * FROM load_errors")

        total = app_conn.execute(
            "SELECT count_audit_log(CAST('books' AS text), NULL::bigint, NULL::text, "
            "NULL::timestamptz, NULL::timestamptz, NULL::bigint)"
        ).fetchone()[0]
        assert total >= 1
        rows = app_conn.execute(
            "SELECT entity_name, operation FROM get_audit_log("
            "CAST('books' AS text), NULL::bigint, NULL::text, NULL::timestamptz, "
            "NULL::timestamptz, NULL::bigint, 10, 0)"
        ).fetchall()
        assert rows and rows[0][0] == "books"

    reader = seed_reader(owner_db, "old-hash", login="reader@test.local")
    with psycopg.connect(normalize_dsn(TEST_DATABASE_URL), autocommit=True) as app_conn:
        app_conn.execute("SELECT set_account_password(%s, %s)", (reader["user_id"], "new-hash"))
    stored = one(
        owner_db,
        "SELECT password_hash FROM user_accounts WHERE user_id = %s",
        reader["user_id"],
    )
    assert stored == "new-hash"
