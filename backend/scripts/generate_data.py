"""Детерминированный генератор демонстрационных и нагрузочных данных.

Примеры запуска (из каталога backend или внутри контейнера api):

    uv run python -m scripts.generate_data --profile demo --reset
    uv run python -m scripts.generate_data --profile perf --reset

Профиль perf создаёт свыше 100 000 записей и предназначен для отдельной БД:
нагрузочные данные не должны смешиваться с демонстрационными.

Генератор пишет напрямую через COPY (явные ID + сброс последовательностей),
поэтому не зависит от процедур обслуживания и заполняет все состояния
бизнес-процессов: активные и просроченные выдачи, возвраты, брони всех
статусов, штрафы, списанные и утраченные экземпляры.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

from app.core.passwords import hash_password

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

# ---------------------------------------------------------------------------
# Профили объёмов (умножаются на --scale)
# ---------------------------------------------------------------------------

PROFILES: dict[str, dict[str, int]] = {
    "demo": {
        "publishers": 20,
        "authors": 60,
        "books": 250,
        "readers": 250,
        "employees": 8,
        "loans_history": 900,
        "active_loans": 260,
        "reservations": 90,
        "fines_manual": 40,
    },
    "perf": {
        "publishers": 40,
        "authors": 2000,
        "books": 12000,
        "readers": 20000,
        "employees": 30,
        "loans_history": 220000,
        "active_loans": 20000,
        "reservations": 25000,
        "fines_manual": 15000,
    },
}

ALL_TABLES = (
    "load_errors",
    "audit_log",
    "user_accounts",
    "fines",
    "reservations",
    "loan_returns",
    "loans",
    "employees",
    "readers",
    "reader_categories",
    "book_copies",
    "book_authors",
    "books",
    "categories",
    "authors",
    "publishers",
)

IDENTITY_COLUMNS: dict[str, str] = {
    "publishers": "publisher_id",
    "authors": "author_id",
    "categories": "category_id",
    "books": "book_id",
    "book_copies": "copy_id",
    "reader_categories": "reader_category_id",
    "readers": "reader_id",
    "employees": "employee_id",
    "loans": "loan_id",
    "reservations": "reservation_id",
    "fines": "fine_id",
    "user_accounts": "user_id",
    "audit_log": "audit_id",
    "load_errors": "error_id",
}

CATEGORY_NAMES = [
    ("Классическая литература", "Русская и зарубежная классика"),
    ("Современная проза", "Романы и повести современных авторов"),
    ("Фантастика и фэнтези", "Научная фантастика, фэнтези, антиутопии"),
    ("Детективы", "Классические и современные детективы"),
    ("Научно-популярное", "Наука, технологии, медицина для широкого читателя"),
    ("История", "Исторические исследования и биографии"),
    ("Философия", "Философия, этика, эстетика"),
    ("Психология", "Психология личности и отношений"),
    ("Экономика и бизнес", "Экономика, менеджмент, финансы"),
    ("Учебная литература", "Учебники и учебные пособия"),
    ("Детская литература", "Книги для детей и подростков"),
    ("Искусство", "Живопись, музыка, архитектура, дизайн"),
]

PUBLISHER_POOL = [
    ("Эксмо", "Москва"),
    ("АСТ", "Москва"),
    ("Азбука-Аттикус", "Санкт-Петербург"),
    ("Питер", "Санкт-Петербург"),
    ("МИФ", "Москва"),
    ("Альпина Паблишер", "Москва"),
    ("Синдбад", "Москва"),
    ("Колибри", "Москва"),
    ("Феникс", "Ростов-на-Дону"),
    ("Юрайт", "Москва"),
    ("КноРус", "Москва"),
    ("Инфра-М", "Москва"),
    ("Лань", "Санкт-Петербург"),
    ("ДМК Пресс", "Москва"),
    ("БХВ-Петербург", "Санкт-Петербург"),
    ("Наука", "Москва"),
    ("Академический проект", "Москва"),
    ("Рипол-Классик", "Москва"),
    ("Центрполиграф", "Москва"),
    ("Вече", "Москва"),
]

LAST_NAMES = [
    "Иванов",
    "Петров",
    "Сидоров",
    "Смирнов",
    "Кузнецов",
    "Попов",
    "Васильев",
    "Соколов",
    "Михайлов",
    "Новиков",
    "Фёдоров",
    "Морозов",
    "Волков",
    "Алексеев",
    "Лебедев",
    "Семёнов",
    "Егоров",
    "Павлов",
    "Козлов",
    "Степанов",
    "Николаев",
    "Орлов",
    "Андреев",
    "Макаров",
    "Никитин",
    "Захаров",
    "Зайцев",
    "Соловьёв",
    "Борисов",
    "Яковлев",
]

FIRST_NAMES_MALE = [
    "Александр",
    "Алексей",
    "Андрей",
    "Антон",
    "Артём",
    "Борис",
    "Вадим",
    "Василий",
    "Виктор",
    "Владимир",
    "Григорий",
    "Дмитрий",
    "Евгений",
    "Иван",
    "Игорь",
    "Кирилл",
    "Максим",
    "Михаил",
    "Николай",
    "Павел",
    "Роман",
    "Сергей",
]

FIRST_NAMES_FEMALE = [
    "Александра",
    "Алина",
    "Анна",
    "Валентина",
    "Вера",
    "Виктория",
    "Галина",
    "Дарья",
    "Екатерина",
    "Елена",
    "Ирина",
    "Ксения",
    "Людмила",
    "Мария",
    "Наталья",
    "Ольга",
    "Полина",
    "Светлана",
    "Софья",
    "Татьяна",
    "Юлия",
    "Яна",
]

MIDDLE_NAMES_MALE = [
    "Александрович",
    "Алексеевич",
    "Андреевич",
    "Борисович",
    "Викторович",
    "Владимирович",
    "Дмитриевич",
    "Евгеньевич",
    "Иванович",
    "Игоревич",
    "Михайлович",
    "Николаевич",
    "Павлович",
    "Петрович",
    "Сергеевич",
]

ADJECTIVES = [
    "Тихий",
    "Последний",
    "Забытый",
    "Северный",
    "Красный",
    "Тёмный",
    "Летний",
    "Вечный",
    "Хрустальный",
    "Железный",
    "Тайный",
    "Далёкий",
    "Утренний",
    "Зимний",
    "Старый",
    "Новый",
]

NOUNS = [
    "берег",
    "город",
    "сад",
    "роман",
    "архив",
    "маяк",
    "поезд",
    "остров",
    "дворец",
    "ветер",
    "путь",
    "дом",
    "мост",
    "лес",
    "горизонт",
    "портрет",
    "час",
    "снег",
    "огонь",
    "круг",
]

SHELVES = [
    "Абонемент, стеллаж 1",
    "Абонемент, стеллаж 2",
    "Абонемент, стеллаж 3",
    "Абонемент, стеллаж 4",
    "Читальный зал, стеллаж 1",
    "Читальный зал, стеллаж 2",
    "Книгохранилище, стеллаж 1",
    "Книгохранилище, стеллаж 2",
    "Книгохранилище, стеллаж 3",
]

READER_CATEGORIES = [
    ("Студент", 5, 30, Decimal("5.00"), Decimal("300.00")),
    ("Преподаватель", 10, 60, Decimal("3.00"), Decimal("500.00")),
    ("Школьник", 3, 14, Decimal("3.00"), Decimal("150.00")),
    ("Взрослый читатель", 5, 30, Decimal("5.00"), Decimal("300.00")),
]


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------


def normalize_dsn(dsn: str) -> str:
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )


def copy_rows(cur: psycopg.Cursor, table: str, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
    if not rows:
        return
    cols = ", ".join(columns)
    with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def female_last_name(last_name: str) -> str:
    if last_name.endswith("ий"):
        return last_name[:-2] + "ая"
    return last_name + "а"


def female_middle_name(middle_name: str) -> str:
    return middle_name[:-2] + "на" if middle_name.endswith("ич") else middle_name


def make_person(rng: random.Random) -> tuple[str, str, str]:
    """Возвращает (фамилия, имя, отчество) с согласованием по полу."""
    last = rng.choice(LAST_NAMES)
    if rng.random() < 0.5:
        return last, rng.choice(FIRST_NAMES_MALE), rng.choice(MIDDLE_NAMES_MALE)
    return (
        female_last_name(last),
        rng.choice(FIRST_NAMES_FEMALE),
        female_middle_name(rng.choice(MIDDLE_NAMES_MALE)),
    )


def ean13_check_digit(first_twelve: str) -> str:
    total = sum(int(digit) * (1 if idx % 2 == 0 else 3) for idx, digit in enumerate(first_twelve))
    return str((10 - total % 10) % 10)


def make_isbn(rng: random.Random, used: set[str]) -> str:
    while True:
        body = f"9785{rng.randint(100, 999):03d}{rng.randint(10000, 99999):05d}"
        check = ean13_check_digit(body)
        isbn = f"978-5-{body[4:7]}-{body[7:12]}-{check}"
        if isbn not in used:
            used.add(isbn)
            return isbn


def random_date(rng: random.Random, start: date, end: date) -> date:
    if end <= start:
        return start
    return date.fromordinal(rng.randint(start.toordinal(), end.toordinal()))


def random_dt(rng: random.Random, start: datetime, end: datetime) -> datetime:
    if end <= start:
        return start
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randint(0, seconds))


def allocate_counts(total: int) -> dict[str, int]:
    """Распределяет брони по статусам, гарантируя наличие каждого состояния."""
    ready = max(1, total // 6)
    fulfilled = max(1, total // 4)
    cancelled = max(1, total // 10)
    expired = max(1, total // 12)
    minimum = ready + fulfilled + cancelled + expired + 1
    if total < minimum:
        total = minimum
    waiting = total - ready - fulfilled - cancelled - expired
    return {
        "ready": ready,
        "fulfilled": fulfilled,
        "cancelled": cancelled,
        "expired": expired,
        "waiting": waiting,
    }


def scaled(base: int, scale: float, minimum: int) -> int:
    return max(minimum, int(round(base * scale)))


def choose_amount(rng: random.Random, low: int, high: int) -> Decimal:
    return Decimal(rng.randint(low, high)).quantize(Decimal("0.01"))


def money_from_days(days: int, daily_fine: Decimal) -> Decimal:
    return (Decimal(days) * daily_fine).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Генерация
# ---------------------------------------------------------------------------


def check_and_prepare(conn: psycopg.Connection, reset: bool) -> None:
    with conn.cursor() as cur:
        existing = cur.execute(
            "SELECT (SELECT count(*) FROM publishers) + (SELECT count(*) FROM books) "
            "+ (SELECT count(*) FROM readers) + (SELECT count(*) FROM loans)"
        ).fetchone()[0]
        if existing and not reset:
            print(
                "База уже содержит данные. Передайте --reset, чтобы очистить таблицы перед генерацией.",
                file=sys.stderr,
            )
            raise SystemExit(2)
        if existing or reset:
            cur.execute(f"TRUNCATE TABLE {', '.join(ALL_TABLES)} RESTART IDENTITY CASCADE")


def reset_sequences(cur: psycopg.Cursor) -> None:
    for table, column in IDENTITY_COLUMNS.items():
        cur.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), "
            f"COALESCE((SELECT max({column}) FROM {table}), 0) + 1, false)"
        )


def generate(
    conn: psycopg.Connection,
    profile: str,
    scale: float,
    seed: int,
    demo_password: str,
) -> dict[str, int]:
    if profile not in PROFILES:
        raise ValueError(f"Неизвестный профиль: {profile}")

    cfg = PROFILES[profile]
    rng = random.Random(seed)
    now = datetime.now(UTC).replace(microsecond=0)
    today = now.date()
    current_year = today.year
    password_hash = hash_password(demo_password)
    counts: dict[str, int] = {}

    with conn.cursor() as cur:
        # Массовая вставка не пишется в аудит (действует только для владельца схемы).
        cur.execute("SELECT set_config('app.skip_audit', 'on', true)")
        # ---------------- Издательства ----------------
        n_publishers = scaled(cfg["publishers"], scale, 5)
        publishers = []
        for idx in range(n_publishers):
            base_name, city = PUBLISHER_POOL[idx % len(PUBLISHER_POOL)]
            name = (
                base_name if idx < len(PUBLISHER_POOL) else f"{base_name} №{idx // len(PUBLISHER_POOL) + 1}"
            )
            publishers.append((idx + 1, name, city, f"https://publisher{idx + 1}.example.com"))
        copy_rows(cur, "publishers", ["publisher_id", "name", "city", "website"], publishers)
        counts["publishers"] = len(publishers)

        # ---------------- Категории ----------------
        n_categories = min(len(CATEGORY_NAMES), scaled(12, max(scale, 0.34), 4))
        categories = []
        for idx, (name, description) in enumerate(CATEGORY_NAMES[:n_categories], start=1):
            categories.append((idx, name, description))
        copy_rows(cur, "categories", ["category_id", "name", "description"], categories)
        counts["categories"] = len(categories)

        # ---------------- Авторы ----------------
        n_authors = scaled(cfg["authors"], scale, 8)
        authors = []
        for idx in range(1, n_authors + 1):
            last, first, middle = make_person(rng)
            country = (
                "Россия"
                if rng.random() < 0.9
                else rng.choice(["Беларусь", "Казахстан", "Франция", "Германия"])
            )
            biography = f"{first} {middle} {last} — автор художественной и научно-популярной литературы."
            authors.append((idx, last, first, middle, country, biography))
        copy_rows(
            cur,
            "authors",
            ["author_id", "last_name", "first_name", "middle_name", "country", "biography"],
            authors,
        )
        counts["authors"] = len(authors)

        # ---------------- Книги и связи с авторами ----------------
        n_books = scaled(cfg["books"], scale, 12)
        used_isbns: set[str] = set()
        books: list[dict[str, Any]] = []
        book_author_rows: list[tuple[int, int, int]] = []
        book_columns = [
            "book_id",
            "title",
            "subtitle",
            "isbn",
            "publication_year",
            "language_code",
            "publisher_id",
            "category_id",
            "pages",
            "description",
        ]
        book_rows: list[tuple[Any, ...]] = []
        for idx in range(1, n_books + 1):
            title = f"{rng.choice(ADJECTIVES)} {rng.choice(NOUNS)}"
            subtitle = rng.choice([None, "роман", "повесть", "сборник", "исследование", "учебное пособие"])
            isbn = make_isbn(rng, used_isbns)
            year = rng.randint(1980, current_year)
            publisher_id = rng.randint(1, n_publishers)
            category_id = rng.randint(1, n_categories)
            pages = rng.randint(96, 900)
            description_kind = rng.choice(
                [
                    "Художественная литература",
                    "Научно-популярный текст",
                    "Учебный курс",
                    "Историческое исследование",
                ]
            )
            description = f"Издание {year} года. {description_kind}."
            book_rows.append(
                (idx, title, subtitle, isbn, year, "ru", publisher_id, category_id, pages, description)
            )
            books.append(
                {
                    "book_id": idx,
                    "publication_year": year,
                    "category_id": category_id,
                    "publisher_id": publisher_id,
                }
            )
            n_book_authors = rng.choices([1, 2, 3], weights=[70, 25, 5])[0]
            chosen = rng.sample(range(1, n_authors + 1), k=min(n_book_authors, n_authors))
            for order, author_id in enumerate(chosen, start=1):
                book_author_rows.append((idx, author_id, order))
        copy_rows(cur, "books", book_columns, book_rows)
        copy_rows(cur, "book_authors", ["book_id", "author_id", "author_order"], book_author_rows)
        counts["books"] = len(book_rows)
        counts["book_authors"] = len(book_author_rows)

        # ---------------- Экземпляры ----------------
        copies: list[dict[str, Any]] = []
        copy_id = 0
        for book in books:
            copies_per_book = rng.randint(2, 5)
            year_start = date(book["publication_year"], 1, 1)
            earliest_acquire = max(today - timedelta(days=365 * 8), year_start)
            for _ in range(copies_per_book):
                copy_id += 1
                acquired_at = random_date(rng, earliest_acquire, today)
                copies.append(
                    {
                        "copy_id": copy_id,
                        "book_id": book["book_id"],
                        "inventory_number": f"INV-{acquired_at.year}-{copy_id:06d}",
                        "barcode": f"20{copy_id:011d}",
                        "shelf_location": rng.choice(SHELVES),
                        "copy_condition": rng.choices(
                            ["new", "good", "worn", "damaged"], weights=[15, 62, 19, 4]
                        )[0],
                        "status": "available",
                        "acquired_at": acquired_at,
                        "replacement_price": choose_amount(rng, 300, 2500),
                    }
                )
        counts["copies"] = len(copies)

        # ---------------- Категории читателей ----------------
        reader_category_rows = [
            (idx, name, max_loans, loan_days, daily_fine, max_fine)
            for idx, (name, max_loans, loan_days, daily_fine, max_fine) in enumerate(
                READER_CATEGORIES, start=1
            )
        ]
        copy_rows(
            cur,
            "reader_categories",
            [
                "reader_category_id",
                "name",
                "max_active_loans",
                "loan_days",
                "daily_fine",
                "max_unpaid_fine",
            ],
            reader_category_rows,
        )
        counts["reader_categories"] = len(reader_category_rows)
        # (max_active_loans, loan_days, daily_fine) по reader_category_id
        category_rules = {
            idx: (max_loans, loan_days, daily_fine)
            for idx, (_, max_loans, loan_days, daily_fine, _) in enumerate(READER_CATEGORIES, start=1)
        }

        # ---------------- Читатели ----------------
        n_readers = scaled(cfg["readers"], scale, 12)
        readers: list[dict[str, Any]] = []
        reader_rows: list[tuple[Any, ...]] = []
        for idx in range(1, n_readers + 1):
            last, first, middle = make_person(rng)
            reg_year = rng.randint(current_year - 5, current_year)
            registered_at = random_date(rng, max(date(current_year - 6, 1, 1), date(reg_year, 1, 1)), today)
            category_id = rng.choices([1, 2, 3, 4], weights=[45, 15, 15, 25])[0]
            status = rng.choices(["active", "blocked", "archived"], weights=[94, 4, 2])[0]
            birth_date = random_date(rng, date(1955, 1, 1), today - timedelta(days=365 * 16))
            phone = (
                f"+7-9{rng.randint(10, 99)}-{rng.randint(100, 999)}-"
                f"{rng.randint(10, 99)}-{rng.randint(10, 99)}"
            )
            email = f"reader{idx:05d}@example.com"
            ticket = f"LIB-{registered_at.year}-{idx:05d}"
            reader_rows.append(
                (
                    idx,
                    ticket,
                    last,
                    first,
                    middle,
                    email,
                    phone,
                    birth_date,
                    category_id,
                    registered_at,
                    status,
                )
            )
            readers.append(
                {
                    "reader_id": idx,
                    "reader_category_id": category_id,
                    "registered_at": registered_at,
                    "status": status,
                    "email": email,
                }
            )
        # Гарантируем наличие заблокированного и архивного читателя в демо-наборах.
        if n_readers >= 12:
            readers[0]["status"] = "blocked"
            reader_rows[0] = (*reader_rows[0][:-1], "blocked")
            readers[1]["status"] = "archived"
            reader_rows[1] = (*reader_rows[1][:-1], "archived")
            # Гарантируем активную демо-учётную запись читателя.
            readers[2]["status"] = "active"
            reader_rows[2] = (*reader_rows[2][:-1], "active")
        copy_rows(
            cur,
            "readers",
            [
                "reader_id",
                "ticket_number",
                "last_name",
                "first_name",
                "middle_name",
                "email",
                "phone",
                "birth_date",
                "reader_category_id",
                "registered_at",
                "status",
            ],
            reader_rows,
        )
        counts["readers"] = len(reader_rows)

        # ---------------- Сотрудники ----------------
        n_employees = scaled(cfg["employees"], scale, 3)
        employees: list[dict[str, Any]] = []
        employee_rows: list[tuple[Any, ...]] = []
        for idx in range(1, n_employees + 1):
            last, first, middle = make_person(rng)
            is_admin = idx == 1
            email = "admin@library.local" if is_admin else f"librarian{idx - 1:02d}@library.local"
            position = "Администратор" if is_admin else "Библиотекарь"
            hired_at = random_date(rng, today - timedelta(days=365 * 15), today - timedelta(days=30))
            employee_rows.append(
                (idx, f"EMP-{idx:04d}", last, first, middle, email, position, hired_at, None)
            )
            employees.append(
                {"employee_id": idx, "email": email, "role": "admin" if is_admin else "librarian"}
            )
        copy_rows(
            cur,
            "employees",
            [
                "employee_id",
                "personnel_number",
                "last_name",
                "first_name",
                "middle_name",
                "email",
                "position",
                "hired_at",
                "dismissed_at",
            ],
            employee_rows,
        )
        counts["employees"] = len(employee_rows)

        # ---------------- Учётные записи ----------------
        account_rows: list[tuple[Any, ...]] = []
        user_id = 0
        for employee in employees:
            user_id += 1
            account_rows.append(
                (
                    user_id,
                    employee["email"],
                    password_hash,
                    employee["role"],
                    None,
                    employee["employee_id"],
                    True,
                )
            )
        if profile == "demo":
            for reader in readers:
                user_id += 1
                account_rows.append(
                    (
                        user_id,
                        reader["email"],
                        password_hash,
                        "reader",
                        reader["reader_id"],
                        None,
                        reader["status"] == "active",
                    )
                )
        copy_rows(
            cur,
            "user_accounts",
            ["user_id", "login", "password_hash", "role", "reader_id", "employee_id", "is_active"],
            account_rows,
        )
        counts["user_accounts"] = len(account_rows)

        active_readers = [reader for reader in readers if reader["status"] == "active"]
        employee_ids = [employee["employee_id"] for employee in employees]

        # ---------------- Возвраты, история выдач и штрафы за просрочку ----------------
        n_history = scaled(cfg["loans_history"], scale, 30)
        loan_rows: list[tuple[Any, ...]] = []
        return_rows: list[tuple[Any, ...]] = []
        overdue_fine_rows: list[tuple[Any, ...]] = []
        returned_loans: list[dict[str, Any]] = []  # для fulfilled-броней
        loan_id = 0
        fine_id = 0
        attempts = 0
        max_attempts = n_history * 6 + 1000
        while loan_id < n_history and attempts < max_attempts:
            attempts += 1
            copy = rng.choice(copies)
            reader = rng.choice(readers)
            max_loans, loan_days, daily_fine = category_rules[reader["reader_category_id"]]

            duration_days = rng.randint(1, 50)
            returned_at = now - timedelta(days=rng.randint(0, 45), hours=rng.randint(0, 23))
            issued_at = returned_at - timedelta(days=duration_days, hours=rng.randint(0, 8))
            earliest = datetime.combine(
                max(copy["acquired_at"], reader["registered_at"]), datetime.min.time(), tzinfo=UTC
            )
            if issued_at < earliest:
                continue
            due_at = issued_at + timedelta(days=loan_days)
            loan_id += 1
            accepted_by = rng.choice(employee_ids)
            return_condition = rng.choices(["good", "worn", "damaged"], weights=[86, 11, 3])[0]
            loan_rows.append(
                (
                    loan_id,
                    copy["copy_id"],
                    reader["reader_id"],
                    accepted_by,
                    issued_at,
                    due_at,
                    "returned",
                    None,
                )
            )
            return_rows.append((loan_id, returned_at, accepted_by, return_condition, None))
            returned_loans.append(
                {
                    "loan_id": loan_id,
                    "copy_id": copy["copy_id"],
                    "book_id": copy["book_id"],
                    "reader_id": reader["reader_id"],
                    "issued_at": issued_at,
                    "returned_at": returned_at,
                }
            )

            overdue_days = max(0, (returned_at.date() - due_at.date()).days)
            if overdue_days > 0 and daily_fine > 0:
                fine_id += 1
                amount = money_from_days(overdue_days, daily_fine)
                status = rng.choices(["paid", "waived", "unpaid"], weights=[55, 10, 35])[0]
                assessed_at = returned_at + timedelta(minutes=rng.randint(5, 120))
                closed_at = None
                processed_by = None
                if status != "unpaid":
                    closed_at = min(
                        now, assessed_at + timedelta(days=rng.randint(0, 20), hours=rng.randint(0, 12))
                    )
                    if closed_at < assessed_at:
                        closed_at = assessed_at
                    processed_by = rng.choice(employee_ids)
                reason = f"Просрочка возврата на {overdue_days} дн. (ставка {daily_fine:.2f} руб./день)"
                overdue_fine_rows.append(
                    (
                        fine_id,
                        reader["reader_id"],
                        loan_id,
                        "overdue",
                        amount,
                        reason,
                        status,
                        assessed_at,
                        closed_at,
                        processed_by,
                    )
                )
        counts["loans_history"] = loan_id
        counts["loan_returns"] = len(return_rows)
        counts["returned_loans_buffer"] = len(returned_loans)

        # ---------------- Активные выдачи ----------------
        n_active_target = min(scaled(cfg["active_loans"], scale, 4), max(1, len(copies) - len(books) - 5))
        active_reader_counts: dict[int, int] = {}
        free_copy_ids = {copy["copy_id"] for copy in copies}
        active_loan_rows: list[tuple[Any, ...]] = []
        active_copy_ids: set[int] = set()
        active_reader_ids = [reader["reader_id"] for reader in active_readers]
        attempts = 0
        while len(active_loan_rows) < n_active_target and attempts < n_active_target * 20 + 500:
            attempts += 1
            if not active_reader_ids or not free_copy_ids:
                break
            reader = readers[rng.choice(active_reader_ids) - 1]
            max_loans, loan_days, _ = category_rules[reader["reader_category_id"]]
            if active_reader_counts.get(reader["reader_id"], 0) >= max_loans:
                continue
            copy_pool = list(free_copy_ids)
            copy = copies[rng.choice(copy_pool) - 1]
            overdue = rng.random() < 0.25
            if overdue:
                issued_at = now - timedelta(days=loan_days + rng.randint(1, 12), hours=rng.randint(0, 20))
            else:
                issued_at = now - timedelta(days=rng.randint(0, loan_days - 1), hours=rng.randint(1, 20))
            due_at = issued_at + timedelta(days=loan_days)
            loan_id += 1
            active_loan_rows.append(
                (
                    loan_id,
                    copy["copy_id"],
                    reader["reader_id"],
                    rng.choice(employee_ids),
                    issued_at,
                    due_at,
                    "active",
                    None,
                )
            )
            active_reader_counts[reader["reader_id"]] = active_reader_counts.get(reader["reader_id"], 0) + 1
            free_copy_ids.remove(copy["copy_id"])
            active_copy_ids.add(copy["copy_id"])
            copy["status"] = "loaned"
        counts["active_loans"] = len(active_loan_rows)

        # ---------------- Утраченные экземпляры ----------------
        lost_loan_rows: list[tuple[Any, ...]] = []
        lost_target = 1 if len(copies) < 60 else max(2, len(copies) // 150)
        lost_candidates = [copy for copy in copies if copy["copy_id"] in free_copy_ids]
        for copy in rng.sample(lost_candidates, k=min(lost_target, len(lost_candidates))):
            reader = rng.choice(active_readers)
            _, loan_days, _ = category_rules[reader["reader_category_id"]]
            loan_id += 1
            issued_at = now - timedelta(days=rng.randint(40, 180), hours=rng.randint(0, 20))
            lost_loan_rows.append(
                (
                    loan_id,
                    copy["copy_id"],
                    reader["reader_id"],
                    rng.choice(employee_ids),
                    issued_at,
                    issued_at + timedelta(days=loan_days),
                    "lost",
                    "Экземпляр признан утраченным",
                )
            )
            free_copy_ids.remove(copy["copy_id"])
            copy["status"] = "lost"
        counts["lost_loans"] = len(lost_loan_rows)
        all_loan_rows = loan_rows + active_loan_rows + lost_loan_rows

        # ---------------- Брони ----------------
        res_counts = allocate_counts(scaled(cfg["reservations"], scale, 5))
        reservation_rows: list[tuple[Any, ...]] = []
        reservation_id = 0
        active_pairs: set[tuple[int, int]] = set()
        ready_copies: set[int] = set()

        # fulfilled: привязываем к уже возвращённым выдачам
        fulfilled_pool = rng.sample(returned_loans, k=min(res_counts["fulfilled"], len(returned_loans)))
        for loan in fulfilled_pool:
            reservation_id += 1
            issued_at = loan["issued_at"]
            created_at = issued_at - timedelta(days=rng.randint(2, 5), hours=rng.randint(1, 12))
            ready_at = issued_at - timedelta(days=1, hours=rng.randint(1, 12))
            if ready_at <= created_at:
                ready_at = created_at + timedelta(hours=12)
            expires_at = ready_at + timedelta(days=3)
            closed_at = issued_at
            reservation_rows.append(
                (
                    reservation_id,
                    loan["reader_id"],
                    loan["book_id"],
                    "fulfilled",
                    created_at,
                    ready_at,
                    expires_at,
                    closed_at,
                    loan["copy_id"],
                    loan["loan_id"],
                )
            )
        counts["reservations_fulfilled"] = len(fulfilled_pool)

        # ready: закрепляем свободные экземпляры
        ready_target = res_counts["ready"]
        ready_created = 0
        attempts = 0
        while ready_created < ready_target and attempts < ready_target * 25 + 300:
            attempts += 1
            reader = rng.choice(active_readers)
            copy_candidates = [copy for copy in copies if copy["copy_id"] in free_copy_ids]
            if not copy_candidates:
                break
            copy = rng.choice(copy_candidates)
            pair = (reader["reader_id"], copy["book_id"])
            if pair in active_pairs:
                continue
            reservation_id += 1
            ready_at = now - timedelta(days=rng.randint(0, 3), hours=rng.randint(1, 20))
            created_at = ready_at - timedelta(days=rng.randint(1, 5), hours=rng.randint(1, 20))
            expires_at = ready_at + timedelta(days=3)
            reservation_rows.append(
                (
                    reservation_id,
                    reader["reader_id"],
                    copy["book_id"],
                    "ready",
                    created_at,
                    ready_at,
                    expires_at,
                    None,
                    copy["copy_id"],
                    None,
                )
            )
            active_pairs.add(pair)
            ready_copies.add(copy["copy_id"])
            free_copy_ids.remove(copy["copy_id"])
            copy["status"] = "reserved"
            ready_created += 1
        counts["reservations_ready"] = ready_created

        # waiting
        waiting_created = 0
        attempts = 0
        while waiting_created < res_counts["waiting"] and attempts < res_counts["waiting"] * 40 + 300:
            attempts += 1
            reader = rng.choice(active_readers)
            book = rng.choice(books)
            pair = (reader["reader_id"], book["book_id"])
            if pair in active_pairs:
                continue
            # Для реалистичности: бронь обычно возникает, когда свободных экземпляров нет.
            book_has_free = any(
                copy["book_id"] == book["book_id"] and copy["status"] == "available" for copy in copies
            )
            if book_has_free and rng.random() < 0.7:
                continue
            reservation_id += 1
            created_at = now - timedelta(days=rng.randint(0, 10), hours=rng.randint(1, 23))
            reservation_rows.append(
                (
                    reservation_id,
                    reader["reader_id"],
                    book["book_id"],
                    "waiting",
                    created_at,
                    None,
                    None,
                    None,
                    None,
                    None,
                )
            )
            active_pairs.add(pair)
            waiting_created += 1
        counts["reservations_waiting"] = waiting_created

        # cancelled / expired
        for status, key in (("cancelled", "cancelled"), ("expired", "expired")):
            for _ in range(res_counts[key]):
                reader = rng.choice(readers)
                reservation_id += 1
                created_at = now - timedelta(days=rng.randint(10, 70), hours=rng.randint(1, 23))
                closed_at = min(
                    now, created_at + timedelta(days=rng.randint(1, 12), hours=rng.randint(0, 20))
                )
                if closed_at < created_at:
                    closed_at = created_at
                reservation_rows.append(
                    (
                        reservation_id,
                        reader["reader_id"],
                        rng.choice(books)["book_id"],
                        status,
                        created_at,
                        None,
                        None,
                        closed_at,
                        None,
                        None,
                    )
                )
        counts["reservations_cancelled"] = res_counts["cancelled"]
        counts["reservations_expired"] = res_counts["expired"]
        counts["reservations"] = len(reservation_rows)

        # ---------------- Списание части неиспользуемых экземпляров ----------------
        written_off_target = max(1, len(copies) // 30)
        free_now = [copy for copy in copies if copy["copy_id"] in free_copy_ids]
        for copy in rng.sample(free_now, k=min(written_off_target, len(free_now))):
            copy["status"] = "written_off"
        counts["written_off"] = sum(1 for copy in copies if copy["status"] == "written_off")

        copy_rows(
            cur,
            "book_copies",
            [
                "copy_id",
                "book_id",
                "inventory_number",
                "barcode",
                "shelf_location",
                "copy_condition",
                "status",
                "acquired_at",
                "replacement_price",
            ],
            [
                (
                    copy["copy_id"],
                    copy["book_id"],
                    copy["inventory_number"],
                    copy["barcode"],
                    copy["shelf_location"],
                    copy["copy_condition"],
                    copy["status"],
                    copy["acquired_at"],
                    copy["replacement_price"],
                )
                for copy in copies
            ],
        )

        # ---------------- Выдачи, возвраты и брони (после экземпляров) ----------------
        copy_rows(
            cur,
            "loans",
            ["loan_id", "copy_id", "reader_id", "issued_by", "issued_at", "due_at", "status", "notes"],
            all_loan_rows,
        )
        copy_rows(
            cur,
            "loan_returns",
            ["loan_id", "returned_at", "accepted_by", "return_condition", "comment"],
            return_rows,
        )
        copy_rows(
            cur,
            "reservations",
            [
                "reservation_id",
                "reader_id",
                "book_id",
                "status",
                "created_at",
                "ready_at",
                "expires_at",
                "closed_at",
                "ready_copy_id",
                "fulfilled_loan_id",
            ],
            reservation_rows,
        )

        # ---------------- Ручные штрафы ----------------
        manual_fine_rows: list[tuple[Any, ...]] = []
        n_manual = scaled(cfg["fines_manual"], scale, 2)
        for _ in range(n_manual):
            fine_id += 1
            reader = rng.choice(readers)
            fine_type = rng.choice(["damage", "loss", "other"])
            reason_by_type = {
                "damage": "Повреждение экземпляра при возврате",
                "loss": "Утрата экземпляра",
                "other": "Иное нарушение правил пользования библиотекой",
            }
            assessed_at = now - timedelta(days=rng.randint(1, 90), hours=rng.randint(0, 23))
            status = rng.choices(["paid", "waived", "unpaid"], weights=[50, 10, 40])[0]
            closed_at = None
            processed_by = None
            if status != "unpaid":
                closed_at = min(
                    now, assessed_at + timedelta(days=rng.randint(0, 15), hours=rng.randint(0, 12))
                )
                if closed_at < assessed_at:
                    closed_at = assessed_at
                processed_by = rng.choice(employee_ids)
            manual_fine_rows.append(
                (
                    fine_id,
                    reader["reader_id"],
                    None,
                    fine_type,
                    choose_amount(rng, 100, 1500),
                    reason_by_type[fine_type],
                    status,
                    assessed_at,
                    closed_at,
                    processed_by,
                )
            )
        fine_rows = overdue_fine_rows + manual_fine_rows
        copy_rows(
            cur,
            "fines",
            [
                "fine_id",
                "reader_id",
                "loan_id",
                "fine_type",
                "amount",
                "reason",
                "status",
                "assessed_at",
                "closed_at",
                "processed_by",
            ],
            fine_rows,
        )
        counts["fines_overdue"] = len(overdue_fine_rows)
        counts["fines_manual"] = len(manual_fine_rows)
        counts["fines"] = len(fine_rows)

        reset_sequences(cur)

    conn.commit()
    # служебные счётчики не являются таблицами
    counts.pop("returned_loans_buffer", None)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Генератор данных библиотечной ИС")
    parser.add_argument(
        "--dsn",
        default=os.getenv("MIGRATION_DATABASE_URL") or os.getenv("DATABASE_URL"),
        help="DSN PostgreSQL (по умолчанию MIGRATION_DATABASE_URL или DATABASE_URL)",
    )
    parser.add_argument("--profile", choices=sorted(PROFILES), default="demo")
    parser.add_argument(
        "--scale", type=float, default=1.0, help="Множитель объёма (например, 0.1 для быстрой проверки)"
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reset", action="store_true", help="Очистить таблицы перед генерацией")
    parser.add_argument(
        "--demo-password",
        default=os.getenv("DEMO_PASSWORD", "demo12345"),
        help="Пароль демонстрационных учётных записей",
    )
    args = parser.parse_args(argv)

    if not args.dsn:
        print("Не задан DSN: используйте --dsn или переменную DATABASE_URL.", file=sys.stderr)
        return 2
    if args.scale <= 0:
        print("--scale должен быть больше нуля.", file=sys.stderr)
        return 2

    dsn = normalize_dsn(args.dsn)
    try:
        with psycopg.connect(dsn) as conn:
            check_and_prepare(conn, reset=args.reset)
            conn.commit()
            counts = generate(
                conn,
                profile=args.profile,
                scale=args.scale,
                seed=args.seed,
                demo_password=args.demo_password,
            )
    except psycopg.Error as exc:
        print(f"Ошибка PostgreSQL: {exc}", file=sys.stderr)
        return 1

    print(f"Профиль: {args.profile}, scale={args.scale}, seed={args.seed}")
    for key, value in counts.items():
        print(f"  {key}: {value}")
    table_keys = (
        "publishers",
        "categories",
        "authors",
        "books",
        "book_authors",
        "copies",
        "reader_categories",
        "readers",
        "employees",
        "user_accounts",
        "loans_history",
        "active_loans",
        "lost_loans",
        "reservations",
        "fines",
    )
    print(f"  Всего записей в основных таблицах: {sum(counts[k] for k in table_keys)}")
    if args.profile == "demo":
        print("\nДемо-учётные записи (пароль у всех — значение --demo-password/DEMO_PASSWORD):")
        print("  администратор: admin@library.local")
        print("  библиотекарь:  librarian01@library.local")
        print("  читатель:      reader00003@example.com (reader00001 заблокирован, reader00002 в архиве)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
