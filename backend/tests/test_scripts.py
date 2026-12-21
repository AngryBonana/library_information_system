"""Тесты генератора данных и пакетного загрузчика CSV."""

from __future__ import annotations

import shutil
from pathlib import Path

import psycopg

from scripts.generate_data import PROFILES, check_and_prepare, generate
from scripts.load_batch import load_file
from tests.conftest import TEST_MIGRATION_URL, normalize_dsn

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "docs" / "examples"


def _seed_loader_references(conn: psycopg.Connection) -> None:
    for name, city in (
        ("Эксмо", "Москва"),
        ("АСТ", "Москва"),
        ("Азбука-Аттикус", "Санкт-Петербург"),
    ):
        conn.execute("INSERT INTO publishers (name, city) VALUES (%s, %s)", (name, city))
    for name in ("Современная проза", "Детективы"):
        conn.execute("INSERT INTO categories (name) VALUES (%s)", (name,))
    for last_name, first_name, middle_name in (
        ("Николаев", "Виктор", "Борисович"),
        ("Макаров", "Михаил", "Алексеевич"),
        ("Петров", "Вадим", "Борисович"),
        ("Иванова", "Юлия", "Николаевна"),
    ):
        conn.execute(
            "INSERT INTO authors (last_name, first_name, middle_name) VALUES (%s, %s, %s)",
            (last_name, first_name, middle_name),
        )
    publisher_id = conn.execute("SELECT publisher_id FROM publishers WHERE name = 'Эксмо'").fetchone()[0]
    category_id = conn.execute(
        "SELECT category_id FROM categories WHERE name = 'Современная проза'"
    ).fetchone()[0]
    for idx in (1, 2):
        conn.execute(
            """
            INSERT INTO books (title, publication_year, publisher_id, category_id)
            VALUES (%s, 2020, %s, %s)
            """,
            (f"Книга {idx}", publisher_id, category_id),
        )
    conn.commit()


def test_books_loader_loads_valid_and_logs_invalid(owner_db):
    _seed_loader_references(owner_db)

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        summary = load_file(conn, "books", EXAMPLES_DIR / "books.csv", batch_size=2)

    assert summary.total == 4
    assert summary.loaded == 3
    assert summary.rejected == 1
    assert summary.entity == "books"

    books = owner_db.execute(
        "SELECT title, isbn, pages FROM books WHERE title NOT IN ('Книга 1', 'Книга 2') ORDER BY book_id"
    ).fetchall()
    assert len(books) == 3
    assert [row[0] for row in books] == [
        "Северный ветер над городом",
        "Тайны старого архива",
        "Дом у моря",
    ]
    assert "Книга с ошибками в данных" not in {row[0] for row in books}

    # Авторы второго валидного ряда загружены в правильном порядке.
    second_book_id = owner_db.execute(
        "SELECT book_id FROM books WHERE isbn = '978-5-00111-002-8'"
    ).fetchone()[0]
    authors = owner_db.execute(
        """
        SELECT a.last_name
        FROM book_authors ba
        JOIN authors a ON a.author_id = ba.author_id
        WHERE ba.book_id = %s
        ORDER BY ba.author_order
        """,
        (second_book_id,),
    ).fetchall()
    assert [row[0] for row in authors] == ["Макаров", "Петров"]

    # Отклонённая строка сохранена в load_errors с batch_id, номером строки и raw_data.
    errors = owner_db.execute(
        "SELECT row_number, entity_type, raw_data, error_message FROM load_errors WHERE batch_id = %s",
        (summary.batch_id,),
    ).fetchall()
    assert len(errors) == 1
    row_number, entity_type, raw_data, error_message = errors[0]
    assert row_number == 4
    assert entity_type == "book"
    assert raw_data["title"] == "Книга с ошибками в данных"
    assert "издательство не найдено" in error_message
    assert "автор не найден" in error_message
    assert "isbn" in error_message


def test_copies_loader_validates_references_uniqueness_and_defaults(owner_db):
    _seed_loader_references(owner_db)

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        summary = load_file(conn, "copies", EXAMPLES_DIR / "copies.csv", batch_size=2)

    assert summary.total == 5
    assert summary.loaded == 3
    assert summary.rejected == 2

    loaded = owner_db.execute(
        "SELECT inventory_number, barcode, status, copy_condition, replacement_price "
        "FROM book_copies ORDER BY copy_id"
    ).fetchall()
    assert len(loaded) == 3
    assert all(row[2] == "available" for row in loaded)
    assert loaded[0][0] == "LOAD-2026-0001"
    assert loaded[0][4] == 750

    errors = owner_db.execute(
        "SELECT row_number, entity_type, raw_data, error_message "
        "FROM load_errors WHERE batch_id = %s ORDER BY row_number",
        (summary.batch_id,),
    ).fetchall()
    assert [row[0] for row in errors] == [5, 6]
    assert all(row[1] == "book_copy" for row in errors)
    assert "не найдена" in errors[0][3]
    assert errors[0][2]["book_id"] == "999999"
    assert "уже существует" in errors[1][3]
    assert errors[1][2]["inventory_number"] == "LOAD-2026-0003"

    # Повторная загрузка того же файла не создаёт дублей: все строки отклонены.
    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        second = load_file(conn, "copies", EXAMPLES_DIR / "copies.csv")
    assert second.loaded == 0
    assert second.rejected == 5
    count = owner_db.execute("SELECT count(*) FROM book_copies").fetchone()[0]
    assert count == 3


def test_loader_rejects_csv_without_required_columns(owner_db, tmp_path):
    bad_csv = tmp_path / "bad_copies.csv"
    bad_csv.write_text("inventory_number,barcode\nINV-1,BC-1\n", encoding="utf-8")

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        try:
            load_file(conn, "copies", bad_csv)
        except ValueError as exc:
            assert "book_id" in str(exc)
        else:
            raise AssertionError("Ожидалась ошибка отсутствия обязательных колонок")


def test_loader_rejects_duplicate_isbn_within_one_file(owner_db, tmp_path):
    _seed_loader_references(owner_db)
    fixture = tmp_path / "books_dup.csv"
    shutil.copyfile(EXAMPLES_DIR / "books.csv", fixture)
    content = fixture.read_text(encoding="utf-8")
    content += (
        "Дубль ISBN,,978-5-00111-001-1,2024,ru,Эксмо,Современная проза,100,,Николаев Виктор Борисович\n"
    )
    fixture.write_text(content, encoding="utf-8")

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        summary = load_file(conn, "books", fixture)

    assert summary.loaded == 3
    assert summary.rejected == 2
    errors = owner_db.execute(
        "SELECT row_number, error_message FROM load_errors WHERE batch_id = %s ORDER BY row_number",
        (summary.batch_id,),
    ).fetchall()
    assert [row[0] for row in errors] == [4, 6]
    assert "уже существует" in errors[1][1]


async def test_generator_demo_profile_counts_invariants_and_login(client, owner_db):
    demo_password = "Demo-test-pass-1"
    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        counts = generate(
            conn,
            profile="demo",
            scale=0.1,
            seed=123,
            demo_password=demo_password,
        )

    assert counts["books"] == 25
    assert counts["readers"] == 25
    assert counts["loans_history"] == 90
    assert counts["loan_returns"] == 90
    assert counts["active_loans"] > 0
    assert counts["reservations"] == sum(
        counts[key]
        for key in (
            "reservations_fulfilled",
            "reservations_ready",
            "reservations_waiting",
            "reservations_cancelled",
            "reservations_expired",
        )
    )
    assert owner_db.execute("SELECT count(*) FROM books").fetchone()[0] == counts["books"]
    assert owner_db.execute("SELECT count(*) FROM book_copies").fetchone()[0] == counts["copies"]

    # Статус экземпляров согласован с активными выдачами и бронями.
    bad_status = owner_db.execute(
        """
        SELECT count(*)
        FROM book_copies c
        WHERE (c.status = 'loaned' AND NOT EXISTS (
                   SELECT 1 FROM loans l WHERE l.copy_id = c.copy_id AND l.status = 'active'))
           OR (c.status = 'reserved' AND NOT EXISTS (
                   SELECT 1 FROM reservations r
                   WHERE r.ready_copy_id = c.copy_id AND r.status = 'ready'))
           OR (c.status = 'available' AND (
                   EXISTS (SELECT 1 FROM loans l WHERE l.copy_id = c.copy_id AND l.status = 'active')
                   OR EXISTS (SELECT 1 FROM reservations r
                              WHERE r.ready_copy_id = c.copy_id AND r.status = 'ready')))
        """
    ).fetchone()[0]
    assert bad_status == 0

    active_counts = owner_db.execute(
        "SELECT count(*), count(DISTINCT copy_id) FROM loans WHERE status = 'active'"
    ).fetchone()
    assert active_counts[0] == counts["active_loans"]
    assert active_counts[0] == active_counts[1]

    # Нет читателей с превышением лимита активных выдач.
    over_limit = owner_db.execute(
        """
        SELECT count(*)
        FROM (
            SELECT l.reader_id, count(*) AS cnt, rc.max_active_loans
            FROM loans l
            JOIN readers r ON r.reader_id = l.reader_id
            JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
            WHERE l.status = 'active'
            GROUP BY l.reader_id, rc.max_active_loans
        ) t
        WHERE cnt > max_active_loans
        """
    ).fetchone()[0]
    assert over_limit == 0

    statuses = dict(owner_db.execute("SELECT status, count(*) FROM readers GROUP BY status").fetchall())
    assert statuses["blocked"] >= 1
    assert statuses["archived"] >= 1
    assert statuses["active"] >= 1

    # Демо-учётные записи: администратор, библиотекарь и активный читатель.
    admin_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "admin@library.local", "password": demo_password},
    )
    assert admin_login.status_code == 200, admin_login.text
    assert admin_login.json()["user"]["role"] == "admin"

    reader_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "reader00003@example.com", "password": demo_password},
    )
    assert reader_login.status_code == 200, reader_login.text
    assert reader_login.json()["user"]["role"] == "reader"

    blocked_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "reader00001@example.com", "password": demo_password},
    )
    assert blocked_login.status_code == 401

    # Повторная генерация без --reset запрещена.
    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        try:
            check_and_prepare(conn, reset=False)
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("Ожидался отказ генерации при непустой БД")


def test_generator_perf_profile_small_scale_and_volume_plan(owner_db):
    # Полный профиль perf должен давать существенно больше 100 000 записей.
    cfg = PROFILES["perf"]
    planned_minimum = (
        cfg["books"]
        + cfg["readers"]
        + cfg["loans_history"]
        + cfg["active_loans"]
        + cfg["reservations"]
        + cfg["fines_manual"]
    )
    assert planned_minimum >= 100_000

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL)) as conn:
        counts = generate(
            conn,
            profile="perf",
            scale=0.02,
            seed=7,
            demo_password="Perf-test-pass-1",
        )

    assert counts["books"] == 240
    assert counts["readers"] == 400
    assert counts["loans_history"] == 4400
    assert counts["user_accounts"] == counts["employees"]
    assert owner_db.execute("SELECT count(*) FROM books").fetchone()[0] == counts["books"]
    # В perf-профиле учётные записи читателей не создаются.
    reader_accounts = owner_db.execute("SELECT count(*) FROM user_accounts WHERE role = 'reader'").fetchone()[
        0
    ]
    assert reader_accounts == 0
