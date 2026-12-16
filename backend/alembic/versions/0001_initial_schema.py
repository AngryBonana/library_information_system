"""Начальная схема БД: 13 предметных и 3 служебные таблицы.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-15
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROOT_DIR = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT_DIR / "db" / "schema_0001.sql"

# Выдаётся роли приложения, если она создана (в Docker Compose создаётся
# init-скриптом db/postgres/init/01-create-app-role.sh). Права владельца схемы
# и DDL роли приложения не выдаются. Новые объекты участники 2 и 3 добавляют
# в своих миграциях вместе с необходимыми GRANT/EXECUTE.
APP_USER_DEFAULT = "library_app"
APP_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def get_app_user() -> str:
    name = (os.getenv("LIBRARY_APP_USER") or APP_USER_DEFAULT).strip() or APP_USER_DEFAULT
    if not APP_USER_RE.fullmatch(name):
        raise ValueError(f"Некорректное имя роли приложения: {name!r}")
    return name


def build_app_privileges_sql(app_user: str) -> str:
    return f"""
DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_user}') THEN
        EXECUTE 'GRANT USAGE ON SCHEMA public TO {app_user}';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON
                 publishers, authors, categories, books, book_authors, book_copies
                 TO {app_user}';
        EXECUTE 'GRANT SELECT ON
                 readers, reader_categories, employees, loans, loan_returns, reservations, fines
                 TO {app_user}';
        EXECUTE 'GRANT SELECT ON user_accounts TO {app_user}';
        EXECUTE 'GRANT UPDATE (last_login_at) ON user_accounts TO {app_user}';
        EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app_user}';
    END IF;
END
$grants$;
"""


TABLES_IN_DROP_ORDER = (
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


def _split_sql(script: str) -> list[str]:
    """Разбивает schema.sql на SQL-операторы, учитывая кавычки и комментарии.

    Точка с запятой внутри строкового литерала (например, в COMMENT ON)
    не считается разделителем. Dollar-quoted блоков в schema.sql нет.
    """
    statements: list[str] = []
    buffer: list[str] = []
    in_quote = False
    i = 0
    length = len(script)
    while i < length:
        ch = script[i]
        if not in_quote and ch == "-" and i + 1 < length and script[i + 1] == "-":
            while i < length and script[i] != "\n":
                i += 1
            continue
        buffer.append(ch)
        if ch == "'":
            if in_quote and i + 1 < length and script[i + 1] == "'":
                buffer.append(script[i + 1])
                i += 2
                continue
            in_quote = not in_quote
        elif ch == ";" and not in_quote:
            buffer.pop()
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
        i += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def upgrade() -> None:
    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"Не найден файл схемы: {SCHEMA_PATH}")

    bind = op.get_bind()
    for statement in _split_sql(SCHEMA_PATH.read_text(encoding="utf-8")):
        bind.exec_driver_sql(statement)
    bind.exec_driver_sql(build_app_privileges_sql(get_app_user()))


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(f"DROP TABLE IF EXISTS {', '.join(TABLES_IN_DROP_ORDER)} CASCADE")
