"""Обслуживание читателей: новые колонки, функции, триггеры аудита.

Revision ID: 0002_circulation
Revises: 0001_initial_schema
Create Date: 2026-12-17
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0002_circulation"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_PATH = Path(__file__).resolve().parents[3] / "db" / "sql" / "0002_circulation.sql"

# Функции, которые вызывает приложение. Остальные остаются внутренними.
PUBLIC_API = (
    "issue_loan(bigint, bigint, bigint, text)",
    "return_loan(bigint, bigint, text, text, numeric)",
    "mark_loan_lost(bigint)",
    "renew_loan(bigint)",
    "reserve_book(bigint, bigint)",
    "cancel_reservation(bigint)",
    "mark_reservation_ready(bigint)",
    "expire_reservations()",
    "write_off_copy(bigint)",
    "pay_fine(bigint, bigint)",
    "waive_fine(bigint, bigint)",
    "archive_reader(bigint)",
)
INTERNAL = (
    "lib_audit_row()",
    "lib_touch_updated_at()",
    "lib_lock_book(bigint)",
    "lib_release_copy(bigint)",
    "lib_close_reservation(bigint, text)",
    "lib_expire_for_book(bigint)",
    "lib_assess_overdue(bigint, timestamptz)",
    "lib_close_fine(bigint, bigint, text)",
)


def _app_user() -> str:
    name = (os.getenv("LIBRARY_APP_USER") or "library_app").strip() or "library_app"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"Некорректное имя роли приложения: {name!r}")
    return name


def _run(sql: str) -> None:
    # no_parameters: psycopg не должен разбирать символы % внутри PL/pgSQL.
    op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def upgrade() -> None:
    _run(SQL_PATH.read_text(encoding="utf-8"))
    for signature in PUBLIC_API + INTERNAL:
        _run(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")

    app_user = _app_user()
    grants = [f"GRANT EXECUTE ON FUNCTION {s} TO {app_user};" for s in PUBLIC_API]
    grants.append(f"GRANT INSERT, UPDATE ON readers TO {app_user};")
    _run(
        "DO $grants$ BEGIN "
        f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_user}') THEN "
        f"{' '.join(grants)} END IF; END $grants$;"
    )


def downgrade() -> None:
    app_user = _app_user()
    _run(
        "DO $revoke$ BEGIN "
        f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_user}') THEN "
        f"REVOKE INSERT, UPDATE ON readers FROM {app_user}; END IF; END $revoke$;"
    )
    for table in ("books", "book_copies", "readers", "loans", "reservations", "fines"):
        _run(f"DROP TRIGGER IF EXISTS {table}_audit ON {table}")
    for table in ("readers", "loans", "reservations", "fines"):
        _run(f"DROP TRIGGER IF EXISTS {table}_touch ON {table}")
    for signature in PUBLIC_API + INTERNAL:
        _run(f"DROP FUNCTION IF EXISTS {signature}")
    for index in ("loans_reader_active_idx", "reservations_queue_idx", "fines_reader_unpaid_idx"):
        _run(f"DROP INDEX IF EXISTS {index}")
    _run("ALTER TABLE loans DROP COLUMN IF EXISTS renewed_count")
    _run("ALTER TABLE readers DROP COLUMN IF EXISTS block_reason")
