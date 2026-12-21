"""Проверка ограничений схемы БД и прав роли приложения library_app."""

from __future__ import annotations

import psycopg
import pytest

from tests.helpers import seed_catalog, seed_reader, seed_staff


def test_alembic_and_table_count(owner_db):
    version = owner_db.execute("SELECT version_num FROM alembic_version").fetchone()
    assert version is not None and version[0]
    tables = {
        row[0]
        for row in owner_db.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    expected = {
        "publishers",
        "authors",
        "categories",
        "books",
        "book_authors",
        "book_copies",
        "reader_categories",
        "readers",
        "employees",
        "loans",
        "loan_returns",
        "reservations",
        "fines",
        "user_accounts",
        "audit_log",
        "load_errors",
    }
    assert expected <= tables


def test_publisher_constraints(owner_db):
    owner_db.execute("INSERT INTO publishers (name) VALUES ('Эксмо')")
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute("INSERT INTO publishers (name) VALUES ('Эксмо')")
    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute("INSERT INTO publishers (name) VALUES ('   ')")
    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute("INSERT INTO publishers (name, website) VALUES ('Другое', 'ftp://bad.example')")


def test_book_author_cascade_and_delete_restrict(owner_db):
    ids = seed_catalog(owner_db)

    # У книги есть экземпляр — удаление запрещено (ON DELETE RESTRICT).
    with pytest.raises(psycopg.errors.RestrictViolation):
        owner_db.execute("DELETE FROM books WHERE book_id = %s", (ids["book_id"],))

    # Отдельная книга без экземпляров удаляется вместе со связями book_authors.
    book_id = owner_db.execute(
        """
        INSERT INTO books (title, publication_year, publisher_id, category_id)
        VALUES ('Временная книга', 2021, %s, %s) RETURNING book_id
        """,
        (ids["publisher_id"], ids["category_id"]),
    ).fetchone()[0]
    owner_db.execute(
        "INSERT INTO book_authors (book_id, author_id, author_order) VALUES (%s, %s, 1)",
        (book_id, ids["author_id"]),
    )
    owner_db.execute("DELETE FROM books WHERE book_id = %s", (book_id,))
    left = owner_db.execute("SELECT count(*) FROM book_authors WHERE book_id = %s", (book_id,)).fetchone()[0]
    assert left == 0

    # Издательство с книгами удалить нельзя (RESTRICT).
    with pytest.raises(psycopg.errors.RestrictViolation):
        owner_db.execute("DELETE FROM publishers WHERE publisher_id = %s", (ids["publisher_id"],))


def test_one_active_loan_per_copy(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    reader = seed_reader(owner_db, password_hash, login="reader@test.local")

    loan_id = owner_db.execute(
        """
        INSERT INTO loans (copy_id, reader_id, issued_by, due_at)
        VALUES (%s, %s, %s, now() + interval '14 days')
        RETURNING loan_id
        """,
        (ids["copy_id"], reader["reader_id"], staff["employee_id"]),
    ).fetchone()[0]

    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute(
            """
            INSERT INTO loans (copy_id, reader_id, issued_by, due_at)
            VALUES (%s, %s, %s, now() + interval '14 days')
            """,
            (ids["copy_id"], reader["reader_id"], staff["employee_id"]),
        )

    # После закрытия выдачи экземпляр можно выдать снова.
    owner_db.execute("UPDATE loans SET status = 'returned' WHERE loan_id = %s", (loan_id,))
    owner_db.execute(
        """
        INSERT INTO loans (copy_id, reader_id, issued_by, due_at)
        VALUES (%s, %s, %s, now() + interval '14 days')
        """,
        (ids["copy_id"], reader["reader_id"], staff["employee_id"]),
    )
    assert (
        owner_db.execute("SELECT count(*) FROM loans WHERE copy_id = %s", (ids["copy_id"],)).fetchone()[0]
        == 2
    )


def test_loan_returns_is_optional_one_to_one(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    reader = seed_reader(owner_db, password_hash, login="reader@test.local")
    loan_id = owner_db.execute(
        """
        INSERT INTO loans (copy_id, reader_id, issued_by, due_at, status)
        VALUES (%s, %s, %s, now() + interval '14 days', 'returned')
        RETURNING loan_id
        """,
        (ids["copy_id"], reader["reader_id"], staff["employee_id"]),
    ).fetchone()[0]
    owner_db.execute(
        "INSERT INTO loan_returns (loan_id, accepted_by, return_condition) VALUES (%s, %s, 'good')",
        (loan_id, staff["employee_id"]),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute(
            "INSERT INTO loan_returns (loan_id, accepted_by, return_condition) VALUES (%s, %s, 'worn')",
            (loan_id, staff["employee_id"]),
        )


def test_reservation_state_check_and_partial_indexes(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    reader1 = seed_reader(owner_db, password_hash, login="reader1@test.local")
    reader2 = seed_reader(owner_db, password_hash, login="reader2@test.local")

    # Статус ready требует готовый экземпляр и сроки хранения.
    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute(
            "INSERT INTO reservations (reader_id, book_id, status) VALUES (%s, %s, 'ready')",
            (reader1["reader_id"], ids["book_id"]),
        )

    # Одна активная бронь книги одним читателем.
    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status) VALUES (%s, %s, 'waiting')",
        (reader1["reader_id"], ids["book_id"]),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute(
            "INSERT INTO reservations (reader_id, book_id, status) VALUES (%s, %s, 'waiting')",
            (reader1["reader_id"], ids["book_id"]),
        )

    # Закрываем waiting-бронь, чтобы освободить пару (читатель, книга) для ready.
    owner_db.execute(
        """
        UPDATE reservations
        SET status = 'cancelled', closed_at = now()
        WHERE reader_id = %s AND book_id = %s
        """,
        (reader1["reader_id"], ids["book_id"]),
    )

    # Один экземпляр может быть закреплён только за одной ready-бронью.
    second_copy = owner_db.execute(
        """
        INSERT INTO book_copies (book_id, inventory_number, barcode)
        VALUES (%s, 'INV-TEST-0002', 'BC-TEST-0002') RETURNING copy_id
        """,
        (ids["book_id"],),
    ).fetchone()[0]
    ready_sql = """
        INSERT INTO reservations
            (reader_id, book_id, status, created_at, ready_at, expires_at, ready_copy_id)
        VALUES (%s, %s, 'ready', now() - interval '2 hours', now() - interval '1 hour',
                now() + interval '2 days', %s)
    """
    owner_db.execute(ready_sql, (reader1["reader_id"], ids["book_id"], ids["copy_id"]))
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute(ready_sql, (reader2["reader_id"], ids["book_id"], ids["copy_id"]))
    owner_db.execute(ready_sql, (reader2["reader_id"], ids["book_id"], second_copy))


def test_fines_processing_state_and_unique_overdue(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    reader = seed_reader(owner_db, password_hash, login="reader@test.local")
    loan_id = owner_db.execute(
        """
        INSERT INTO loans (copy_id, reader_id, issued_by, due_at)
        VALUES (%s, %s, %s, now() + interval '14 days')
        RETURNING loan_id
        """,
        (ids["copy_id"], reader["reader_id"], staff["employee_id"]),
    ).fetchone()[0]

    # Оплаченный/списанный штраф требует closed_at и processed_by.
    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute(
            """
            INSERT INTO fines (reader_id, fine_type, amount, reason, status)
            VALUES (%s, 'damage', 100.00, 'Повреждение', 'paid')
            """,
            (reader["reader_id"],),
        )

    owner_db.execute(
        """
        INSERT INTO fines (reader_id, loan_id, fine_type, amount, reason)
        VALUES (%s, %s, 'overdue', 50.00, 'Просрочка')
        """,
        (reader["reader_id"], loan_id),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_db.execute(
            """
            INSERT INTO fines (reader_id, loan_id, fine_type, amount, reason)
            VALUES (%s, %s, 'overdue', 50.00, 'Просрочка повторно')
            """,
            (reader["reader_id"], loan_id),
        )


def test_user_accounts_role_link_check(owner_db, password_hash):
    seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    reader = seed_reader(owner_db, password_hash, login="reader@test.local", with_account=False)

    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute(
            """
            INSERT INTO user_accounts (login, password_hash, role, reader_id, employee_id)
            VALUES ('bad@test.local', %s, 'reader', %s, %s)
            """,
            (password_hash, reader["reader_id"], staff["employee_id"]),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        owner_db.execute(
            """
            INSERT INTO user_accounts (login, password_hash, role)
            VALUES ('bad2@test.local', %s, 'admin')
            """,
            (password_hash,),
        )


def test_app_role_least_privilege(owner_db):
    def has_table(table: str, privilege: str) -> bool:
        return bool(
            owner_db.execute(
                "SELECT has_table_privilege('library_app', %s, %s)", (table, privilege)
            ).fetchone()[0]
        )

    assert has_table("books", "SELECT")
    assert has_table("books", "INSERT")
    assert has_table("book_copies", "UPDATE")
    assert not has_table("loans", "INSERT")
    assert not has_table("loans", "UPDATE")
    assert not has_table("audit_log", "SELECT")
    assert not has_table("load_errors", "INSERT")

    can_update_last_login = owner_db.execute(
        "SELECT has_column_privilege('library_app', 'user_accounts', 'last_login_at', 'UPDATE')"
    ).fetchone()[0]
    can_update_password = owner_db.execute(
        "SELECT has_column_privilege('library_app', 'user_accounts', 'password_hash', 'UPDATE')"
    ).fetchone()[0]
    assert can_update_last_login
    assert not can_update_password

    can_create_schema_objects = owner_db.execute(
        "SELECT has_schema_privilege('library_app', 'public', 'CREATE')"
    ).fetchone()[0]
    assert not can_create_schema_objects
