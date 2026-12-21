"""Пакетная загрузка книг и экземпляров из CSV с валидацией и журналом ошибок.

Примеры запуска (из каталога backend или контейнера api):

    uv run python -m scripts.load_batch --entity books --file ../docs/examples/books.csv
    uv run python -m scripts.load_batch --entity copies --file ../docs/examples/copies.csv

Требуется DSN владельца схемы (MIGRATION_DATABASE_URL) либо роли с правом
INSERT в books, book_authors, book_copies и load_errors: загрузчик пишет
отклонённые строки в служебную таблицу load_errors, куда runtime-роль
приложения (library_app) доступа не имеет.

Валидные строки вставляются в рамках батчей (--batch-size строк на commit).
Отклонённые строки не прерывают загрузку: причина сохраняется в load_errors
с общим batch_id, который печатается в отчёте.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

ISBN_RE = re.compile(r"^[0-9Xx -]{10,20}$")
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}$")
INT_RE = re.compile(r"^[+-]?\d+$")

COPY_CONDITIONS = {"new", "good", "worn", "damaged"}
MAX_AUTHORS = 20

BOOK_REQUIRED = {"title", "publication_year", "publisher_name", "category_name", "authors"}
COPY_REQUIRED = {"book_id", "inventory_number", "barcode"}


@dataclass
class LoadSummary:
    entity: str
    source_file: str
    batch_id: str
    total: int = 0
    loaded: int = 0
    rejected: int = 0
    error_examples: list[str] = field(default_factory=list)

    def add_error(self, row_number: int, message: str) -> None:
        self.rejected += 1
        if len(self.error_examples) < 5:
            self.error_examples.append(f"строка {row_number}: {message}")


def normalize_dsn(dsn: str) -> str:
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )


def db_error_text(exc: psycopg.Error) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else exc.__class__.__name__


def normalize_raw(raw: dict[Any, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in raw.items():
        name = "_extra" if key is None else str(key)
        if isinstance(value, list):
            result[name] = ";".join(str(item) for item in value)
        elif value is None:
            result[name] = ""
        else:
            result[name] = str(value)
    return result


def log_error(
    conn: psycopg.Connection,
    *,
    batch_id: uuid.UUID,
    source_file: str,
    row_number: int,
    entity_type: str,
    raw_data: dict[str, str],
    message: str,
) -> None:
    conn.execute(
        """
        INSERT INTO load_errors
            (batch_id, source_file, row_number, entity_type, raw_data, error_message)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (batch_id, source_file, row_number, entity_type, Jsonb(raw_data), message),
    )


def parse_int(value: str, *, field_name: str, errors: list[str], required: bool = False) -> int | None:
    text = value.strip()
    if not text:
        if required:
            errors.append(f"не заполнено обязательное поле {field_name}")
        return None
    if not INT_RE.match(text):
        errors.append(f"поле {field_name} должно быть целым числом")
        return None
    return int(text)


def parse_decimal(value: str, *, field_name: str, errors: list[str]) -> Decimal:
    text = value.strip()
    if not text:
        return Decimal("0")
    try:
        number = Decimal(text.replace(",", "."))
    except InvalidOperation:
        errors.append(f"поле {field_name} должно быть числом")
        return Decimal("0")
    if not number.is_finite():
        errors.append(f"поле {field_name} должно быть конечным числом")
        return Decimal("0")
    if number < 0:
        errors.append(f"поле {field_name} не может быть отрицательным")
    if number > Decimal("99999999.99"):
        errors.append(f"поле {field_name} слишком велико")
    exponent = number.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        errors.append(f"поле {field_name} допускает не более 2 знаков после запятой")
    return number


def open_csv(path: Path, encoding: str, required: set[str]) -> tuple[Any, csv.DictReader, list[str]]:
    handle = path.open("r", encoding=encoding, newline="")
    reader = csv.DictReader(handle)
    if reader.fieldnames is None:
        handle.close()
        raise ValueError(f"Файл {path} пуст: отсутствует строка заголовков")
    cleaned = [name.strip() for name in reader.fieldnames]
    reader.fieldnames = cleaned
    missing = sorted(required - set(cleaned))
    if missing:
        handle.close()
        raise ValueError(f"В CSV {path} отсутствуют обязательные колонки: {', '.join(missing)}")
    return handle, reader, cleaned


# ---------------------------------------------------------------------------
# Книги
# ---------------------------------------------------------------------------


def preload_book_lookups(conn: psycopg.Connection) -> dict[str, Any]:
    publishers: dict[str, int] = {}
    for publisher_id, name in conn.execute("SELECT publisher_id, name FROM publishers ORDER BY publisher_id"):
        publishers.setdefault(name.strip().lower(), publisher_id)

    categories: dict[str, int] = {}
    for category_id, name in conn.execute("SELECT category_id, name FROM categories ORDER BY category_id"):
        categories.setdefault(name.strip().lower(), category_id)

    authors: dict[tuple[str, str, str], int] = {}
    ambiguous_authors: set[tuple[str, str, str]] = set()
    for author_id, last_name, first_name, middle_name in conn.execute(
        "SELECT author_id, last_name, first_name, middle_name FROM authors ORDER BY author_id"
    ):
        key = (last_name.strip().lower(), first_name.strip().lower(), (middle_name or "").strip().lower())
        if key in authors:
            ambiguous_authors.add(key)
        else:
            authors[key] = author_id

    existing_isbns = {
        row[0] for row in conn.execute("SELECT isbn FROM books WHERE isbn IS NOT NULL").fetchall()
    }
    return {
        "publishers": publishers,
        "categories": categories,
        "authors": authors,
        "ambiguous_authors": ambiguous_authors,
        "isbns": existing_isbns,
    }


def validate_book_row(
    raw: dict[str, str], lookups: dict[str, Any], seen_isbns: set[str]
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    row = {key.strip(): value for key, value in raw.items()}

    title = row.get("title", "").strip()
    if not title:
        errors.append("не заполнено обязательное поле title")
    elif len(title) > 300:
        errors.append("поле title длиннее 300 символов")

    subtitle = row.get("subtitle", "").strip() or None
    if subtitle is not None and len(subtitle) > 300:
        errors.append("поле subtitle длиннее 300 символов")

    isbn = row.get("isbn", "").strip() or None
    if isbn is not None:
        if not ISBN_RE.match(isbn):
            errors.append("поле isbn не соответствует формату ISBN")
        elif isbn in lookups["isbns"] or isbn in seen_isbns:
            errors.append(f"ISBN {isbn} уже существует")

    year = parse_int(
        row.get("publication_year", ""), field_name="publication_year", errors=errors, required=True
    )
    if year is not None and not (1400 <= year <= 2100):
        errors.append("publication_year должен быть в диапазоне 1400..2100")

    language_code = row.get("language_code", "").strip().lower() or "ru"
    if not LANGUAGE_RE.match(language_code):
        errors.append("language_code должен состоять из 2–3 латинских букв в нижнем регистре")

    pages = parse_int(row.get("pages", ""), field_name="pages", errors=errors)
    if pages is not None and not (1 <= pages <= 20000):
        errors.append("pages должен быть в диапазоне 1..20000")

    publisher_name = row.get("publisher_name", "").strip()
    publisher_id = lookups["publishers"].get(publisher_name.lower()) if publisher_name else None
    if not publisher_name:
        errors.append("не заполнено обязательное поле publisher_name")
    elif publisher_id is None:
        errors.append(f"издательство не найдено: {publisher_name}")

    category_name = row.get("category_name", "").strip()
    category_id = lookups["categories"].get(category_name.lower()) if category_name else None
    if not category_name:
        errors.append("не заполнено обязательное поле category_name")
    elif category_id is None:
        errors.append(f"категория не найдена: {category_name}")

    authors_text = row.get("authors", "").strip()
    author_ids: list[int] = []
    seen_author_ids: set[int] = set()
    if not authors_text:
        errors.append("не заполнено обязательное поле authors")
    else:
        parts = [part.strip() for part in authors_text.split(";") if part.strip()]
        if not parts:
            errors.append("не заполнено обязательное поле authors")
        elif len(parts) > MAX_AUTHORS:
            errors.append(f"указано более {MAX_AUTHORS} авторов")
        else:
            for part in parts:
                words = part.split()
                if len(words) not in (2, 3):
                    errors.append(f"автор '{part}' должен быть указан как 'Фамилия Имя [Отчество]'")
                    continue
                key = (
                    words[0].lower(),
                    words[1].lower(),
                    words[2].lower() if len(words) == 3 else "",
                )
                if key in lookups["ambiguous_authors"]:
                    errors.append(f"автор '{part}' неоднозначен (несколько совпадений в справочнике)")
                    continue
                author_id = lookups["authors"].get(key)
                if author_id is None:
                    errors.append(f"автор не найден: {part}")
                    continue
                if author_id in seen_author_ids:
                    errors.append(f"автор '{part}' указан более одного раза")
                    continue
                seen_author_ids.add(author_id)
                author_ids.append(author_id)

    description = row.get("description", "").strip() or None

    if errors:
        return None, errors
    return (
        {
            "title": title,
            "subtitle": subtitle,
            "isbn": isbn,
            "publication_year": year,
            "language_code": language_code,
            "publisher_id": publisher_id,
            "category_id": category_id,
            "pages": pages,
            "description": description,
            "author_ids": author_ids,
        },
        [],
    )


def insert_book(conn: psycopg.Connection, book: dict[str, Any]) -> int:
    with conn.transaction():
        book_id = conn.execute(
            """
            INSERT INTO books
                (title, subtitle, isbn, publication_year, language_code,
                 publisher_id, category_id, pages, description)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING book_id
            """,
            (
                book["title"],
                book["subtitle"],
                book["isbn"],
                book["publication_year"],
                book["language_code"],
                book["publisher_id"],
                book["category_id"],
                book["pages"],
                book["description"],
            ),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO book_authors (book_id, author_id, author_order) VALUES (%s, %s, %s)",
                [(book_id, author_id, order) for order, author_id in enumerate(book["author_ids"], start=1)],
            )
    return int(book_id)


def load_books(
    conn: psycopg.Connection,
    path: Path,
    *,
    encoding: str = "utf-8-sig",
    batch_size: int = 500,
    batch_id: uuid.UUID | None = None,
) -> LoadSummary:
    batch_id = batch_id or uuid.uuid4()
    summary = LoadSummary(entity="books", source_file=str(path), batch_id=str(batch_id))
    handle, reader, _ = open_csv(path, encoding, BOOK_REQUIRED)
    try:
        conn.commit()
        lookups = preload_book_lookups(conn)
        seen_isbns: set[str] = set()
        processed_in_batch = 0

        for raw in reader:
            summary.total += 1
            row_number = reader.line_num
            raw_data = normalize_raw(raw)
            book, errors = validate_book_row(raw, lookups, seen_isbns)
            if errors:
                message = "; ".join(errors)
                log_error(
                    conn,
                    batch_id=batch_id,
                    source_file=str(path),
                    row_number=row_number,
                    entity_type="book",
                    raw_data=raw_data,
                    message=message,
                )
                summary.add_error(row_number, message)
            else:
                assert book is not None
                try:
                    insert_book(conn, book)
                    summary.loaded += 1
                    if book["isbn"] is not None:
                        seen_isbns.add(book["isbn"])
                except psycopg.Error as exc:
                    message = f"ошибка БД: {db_error_text(exc)}"
                    log_error(
                        conn,
                        batch_id=batch_id,
                        source_file=str(path),
                        row_number=row_number,
                        entity_type="book",
                        raw_data=raw_data,
                        message=message,
                    )
                    summary.add_error(row_number, message)

            processed_in_batch += 1
            if processed_in_batch >= batch_size:
                conn.commit()
                processed_in_batch = 0

        conn.commit()
    finally:
        handle.close()
    return summary


# ---------------------------------------------------------------------------
# Экземпляры
# ---------------------------------------------------------------------------


def preload_copy_lookups(conn: psycopg.Connection) -> dict[str, Any]:
    book_ids = {row[0] for row in conn.execute("SELECT book_id FROM books").fetchall()}
    inventory_numbers = {
        row[0] for row in conn.execute("SELECT inventory_number FROM book_copies").fetchall()
    }
    barcodes = {row[0] for row in conn.execute("SELECT barcode FROM book_copies").fetchall()}
    return {"book_ids": book_ids, "inventory_numbers": inventory_numbers, "barcodes": barcodes}


def validate_copy_row(
    raw: dict[str, str], lookups: dict[str, Any], seen: dict[str, set[str]]
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    row = {key.strip(): value for key, value in raw.items()}

    book_id = parse_int(row.get("book_id", ""), field_name="book_id", errors=errors, required=True)
    if book_id is not None:
        if book_id <= 0:
            errors.append("book_id должен быть положительным")
        elif book_id not in lookups["book_ids"]:
            errors.append(f"книга с book_id={book_id} не найдена")

    inventory_number = row.get("inventory_number", "").strip()
    if not inventory_number:
        errors.append("не заполнено обязательное поле inventory_number")
    elif len(inventory_number) > 30:
        errors.append("поле inventory_number длиннее 30 символов")
    elif inventory_number in lookups["inventory_numbers"] or inventory_number in seen["inventory_numbers"]:
        errors.append(f"инвентарный номер {inventory_number} уже существует")

    barcode = row.get("barcode", "").strip()
    if not barcode:
        errors.append("не заполнено обязательное поле barcode")
    elif len(barcode) > 50:
        errors.append("поле barcode длиннее 50 символов")
    elif barcode in lookups["barcodes"] or barcode in seen["barcodes"]:
        errors.append(f"штрихкод {barcode} уже существует")

    shelf_location = row.get("shelf_location", "").strip() or None
    if shelf_location is not None and len(shelf_location) > 100:
        errors.append("поле shelf_location длиннее 100 символов")

    copy_condition = row.get("copy_condition", "").strip().lower() or "good"
    if copy_condition not in COPY_CONDITIONS:
        errors.append("copy_condition должен быть одним из: new, good, worn, damaged")

    acquired_text = row.get("acquired_at", "").strip()
    acquired_at: date | None = None
    if acquired_text:
        try:
            acquired_at = date.fromisoformat(acquired_text)
        except ValueError:
            errors.append("acquired_at должен быть датой в формате YYYY-MM-DD")

    replacement_price = parse_decimal(
        row.get("replacement_price", ""), field_name="replacement_price", errors=errors
    )

    if errors:
        return None, errors
    return (
        {
            "book_id": book_id,
            "inventory_number": inventory_number,
            "barcode": barcode,
            "shelf_location": shelf_location,
            "copy_condition": copy_condition,
            "acquired_at": acquired_at,
            "replacement_price": replacement_price,
        },
        [],
    )


def insert_copy(conn: psycopg.Connection, copy: dict[str, Any]) -> int:
    with conn.transaction():
        copy_id = conn.execute(
            """
            INSERT INTO book_copies
                (book_id, inventory_number, barcode, shelf_location,
                 copy_condition, status, acquired_at, replacement_price)
            VALUES (%s, %s, %s, %s, %s, 'available', COALESCE(%s, CURRENT_DATE), %s)
            RETURNING copy_id
            """,
            (
                copy["book_id"],
                copy["inventory_number"],
                copy["barcode"],
                copy["shelf_location"],
                copy["copy_condition"],
                copy["acquired_at"],
                copy["replacement_price"],
            ),
        ).fetchone()[0]
    return int(copy_id)


def load_copies(
    conn: psycopg.Connection,
    path: Path,
    *,
    encoding: str = "utf-8-sig",
    batch_size: int = 500,
    batch_id: uuid.UUID | None = None,
) -> LoadSummary:
    batch_id = batch_id or uuid.uuid4()
    summary = LoadSummary(entity="copies", source_file=str(path), batch_id=str(batch_id))
    handle, reader, _ = open_csv(path, encoding, COPY_REQUIRED)
    try:
        conn.commit()
        lookups = preload_copy_lookups(conn)
        seen: dict[str, set[str]] = {"inventory_numbers": set(), "barcodes": set()}
        processed_in_batch = 0

        for raw in reader:
            summary.total += 1
            row_number = reader.line_num
            raw_data = normalize_raw(raw)
            copy, errors = validate_copy_row(raw, lookups, seen)
            if errors:
                message = "; ".join(errors)
                log_error(
                    conn,
                    batch_id=batch_id,
                    source_file=str(path),
                    row_number=row_number,
                    entity_type="book_copy",
                    raw_data=raw_data,
                    message=message,
                )
                summary.add_error(row_number, message)
            else:
                assert copy is not None
                try:
                    insert_copy(conn, copy)
                    summary.loaded += 1
                    seen["inventory_numbers"].add(copy["inventory_number"])
                    seen["barcodes"].add(copy["barcode"])
                except psycopg.Error as exc:
                    message = f"ошибка БД: {db_error_text(exc)}"
                    log_error(
                        conn,
                        batch_id=batch_id,
                        source_file=str(path),
                        row_number=row_number,
                        entity_type="book_copy",
                        raw_data=raw_data,
                        message=message,
                    )
                    summary.add_error(row_number, message)

            processed_in_batch += 1
            if processed_in_batch >= batch_size:
                conn.commit()
                processed_in_batch = 0

        conn.commit()
    finally:
        handle.close()
    return summary


def load_file(
    conn: psycopg.Connection,
    entity: str,
    path: Path,
    *,
    encoding: str = "utf-8-sig",
    batch_size: int = 500,
) -> LoadSummary:
    if batch_size < 1:
        raise ValueError("batch_size должен быть больше нуля")
    if entity == "books":
        return load_books(conn, path, encoding=encoding, batch_size=batch_size)
    if entity == "copies":
        return load_copies(conn, path, encoding=encoding, batch_size=batch_size)
    raise ValueError(f"Неизвестный тип сущности: {entity}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Пакетная загрузка CSV в БД библиотечной ИС")
    parser.add_argument("--entity", choices=["books", "copies"], required=True, help="Тип загружаемых данных")
    parser.add_argument("--file", required=True, type=Path, help="Путь к CSV-файлу")
    parser.add_argument(
        "--dsn",
        default=os.getenv("MIGRATION_DATABASE_URL") or os.getenv("DATABASE_URL"),
        help="DSN PostgreSQL владельца схемы (по умолчанию MIGRATION_DATABASE_URL или DATABASE_URL)",
    )
    parser.add_argument("--encoding", default="utf-8-sig", help="Кодировка CSV (по умолчанию utf-8-sig)")
    parser.add_argument("--batch-size", type=int, default=500, help="Строк на один commit (по умолчанию 500)")
    args = parser.parse_args(argv)

    if not args.dsn:
        print(
            "Не задан DSN: используйте --dsn или переменную MIGRATION_DATABASE_URL/DATABASE_URL.",
            file=sys.stderr,
        )
        return 2
    if not args.file.is_file():
        print(f"Файл не найден: {args.file}", file=sys.stderr)
        return 2
    if args.batch_size < 1:
        print("--batch-size должен быть больше нуля.", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(normalize_dsn(args.dsn)) as conn:
            summary = load_file(
                conn,
                args.entity,
                args.file,
                encoding=args.encoding,
                batch_size=args.batch_size,
            )
    except (ValueError, OSError, UnicodeError) as exc:
        print(f"Ошибка подготовки файла: {exc}", file=sys.stderr)
        return 2
    except psycopg.Error as exc:
        print(f"Ошибка PostgreSQL: {db_error_text(exc)}", file=sys.stderr)
        return 1

    print(f"Сущность: {summary.entity}")
    print(f"Файл: {summary.source_file}")
    print(f"batch_id: {summary.batch_id}")
    print(f"Всего строк: {summary.total}")
    print(f"Загружено: {summary.loaded}")
    print(f"Отклонено: {summary.rejected}")
    for example in summary.error_examples:
        print(f"  - {example}")
    if summary.rejected > 5:
        print(f"  ... и ещё {summary.rejected - 5} ошибок(и)")
    if summary.rejected:
        print(
            "Полный список ошибок: SELECT row_number, raw_data, error_message "
            f"FROM load_errors WHERE batch_id = '{summary.batch_id}' ORDER BY row_number;"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
