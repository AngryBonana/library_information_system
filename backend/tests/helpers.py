"""Вспомогательные функции тестов: создание сотрудников, читателей и справочников."""

from __future__ import annotations

from typing import Any
from zlib import crc32


def seed_staff(
    conn: Any,
    password_hash: str,
    *,
    login: str = "librarian@test.local",
    role: str = "librarian",
    is_active: bool = True,
) -> dict[str, Any]:
    employee_id = conn.execute(
        """
        INSERT INTO employees (personnel_number, last_name, first_name, email, position)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING employee_id
        """,
        (
            f"EMP-{crc32(login.encode('utf-8')) % 10**12:012d}",
            "Тестов",
            "Сотрудник",
            login,
            "Администратор" if role == "admin" else "Библиотекарь",
        ),
    ).fetchone()[0]
    user_id = conn.execute(
        """
        INSERT INTO user_accounts (login, password_hash, role, employee_id, is_active)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING user_id
        """,
        (login, password_hash, role, employee_id, is_active),
    ).fetchone()[0]
    return {
        "user_id": user_id,
        "employee_id": employee_id,
        "login": login,
        "role": role,
    }


def seed_reader(
    conn: Any,
    password_hash: str,
    *,
    login: str = "reader@test.local",
    is_active: bool = True,
    with_account: bool = True,
) -> dict[str, Any]:
    category_id = conn.execute(
        """
        INSERT INTO reader_categories (name, max_active_loans, loan_days, daily_fine, max_unpaid_fine)
        VALUES ('Студент', 5, 30, 5.00, 300.00)
        ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
        RETURNING reader_category_id
        """
    ).fetchone()[0]
    reader_id = conn.execute(
        """
        INSERT INTO readers (ticket_number, last_name, first_name, email, reader_category_id)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING reader_id
        """,
        (f"LIB-{crc32(login.encode('utf-8')) % 10**12:012d}", "Тестов", "Читатель", login, category_id),
    ).fetchone()[0]
    user_id = None
    if with_account:
        user_id = conn.execute(
            """
            INSERT INTO user_accounts (login, password_hash, role, reader_id, is_active)
            VALUES (%s, %s, 'reader', %s, %s)
            RETURNING user_id
            """,
            (login, password_hash, reader_id, is_active),
        ).fetchone()[0]
    return {
        "user_id": user_id,
        "reader_id": reader_id,
        "login": login,
        "reader_category_id": category_id,
    }


def seed_catalog(conn: Any) -> dict[str, int]:
    """Минимальный справочник: издательство, категория, автор, книга, экземпляр."""
    publisher_id = conn.execute(
        "INSERT INTO publishers (name, city) "
        "VALUES ('Тестовое издательство', 'Москва') RETURNING publisher_id"
    ).fetchone()[0]
    category_id = conn.execute(
        "INSERT INTO categories (name) VALUES ('Тестовая категория') RETURNING category_id"
    ).fetchone()[0]
    author_id = conn.execute(
        """
        INSERT INTO authors (last_name, first_name, middle_name)
        VALUES ('Иванов', 'Иван', 'Иванович')
        RETURNING author_id
        """
    ).fetchone()[0]
    book_id = conn.execute(
        """
        INSERT INTO books (title, publication_year, publisher_id, category_id)
        VALUES ('Тестовая книга', 2020, %s, %s)
        RETURNING book_id
        """,
        (publisher_id, category_id),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO book_authors (book_id, author_id, author_order) VALUES (%s, %s, 1)",
        (book_id, author_id),
    )
    copy_id = conn.execute(
        """
        INSERT INTO book_copies (book_id, inventory_number, barcode)
        VALUES (%s, 'INV-TEST-0001', 'BC-TEST-0001')
        RETURNING copy_id
        """,
        (book_id,),
    ).fetchone()[0]
    return {
        "publisher_id": publisher_id,
        "category_id": category_id,
        "author_id": author_id,
        "book_id": book_id,
        "copy_id": copy_id,
    }


async def login_headers(client: Any, login: str, password: str) -> dict[str, str]:
    response = await client.post("/api/v1/auth/login", json={"login": login, "password": password})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
