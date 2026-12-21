"""Аналитика, представления, MV, индексы, аудит-API и администрирование.

Revision ID: 0003_analytics
Revises: 0002_circulation
Create Date: 2026-12-17
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0003_analytics"
down_revision: str | None = "0002_circulation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_PATH = Path(__file__).resolve().parents[3] / "db" / "sql" / "0003_analytics.sql"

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
INDEXES = (
    "books_publisher_id_idx",
    "books_category_id_idx",
    "book_authors_author_id_idx",
    "book_copies_book_status_idx",
    "readers_category_idx",
    "readers_status_category_idx",
    "loans_reader_history_idx",
    "loans_status_due_idx",
    "loans_copy_id_idx",
    "loans_issued_at_idx",
    "loan_returns_returned_at_idx",
    "reservations_book_status_idx",
    "reservations_reader_status_idx",
    "fines_reader_status_idx",
    "fines_status_assessed_idx",
    "fines_loan_id_idx",
    "audit_log_entity_idx",
    "audit_log_changed_at_idx",
    "audit_log_app_user_idx",
    "mv_popular_books_book_uq",
    "mv_popular_books_total_loans_idx",
    "mv_library_monthly_stats_month_uq",
)


def _app_user() -> str:
    name = (os.getenv("LIBRARY_APP_USER") or "library_app").strip() or "library_app"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"Некорректное имя роли приложения: {name!r}")
    return name


def _run(sql: str) -> None:
    op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def _grants(app_user: str) -> str:
    return " ".join(
        [
            f"GRANT SELECT ON {', '.join(VIEWS + MATERIALIZED_VIEWS)} TO {app_user};",
            f"GRANT INSERT, UPDATE, DELETE ON employees TO {app_user};",
            "GRANT INSERT (login, password_hash, role, reader_id, employee_id, is_active, "
            f"last_login_at) ON user_accounts TO {app_user};",
            f"GRANT UPDATE (login, role, reader_id, employee_id, is_active) ON user_accounts TO {app_user};",
            *[f"GRANT EXECUTE ON FUNCTION {signature} TO {app_user};" for signature in FUNCTIONS],
        ]
    )


def upgrade() -> None:
    _run(SQL_PATH.read_text(encoding="utf-8"))
    for view in VIEWS:
        _run(f"REVOKE ALL ON {view} FROM PUBLIC")
    for view in MATERIALIZED_VIEWS:
        _run(f"REVOKE ALL ON {view} FROM PUBLIC")
    for signature in FUNCTIONS:
        _run(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")

    app_user = _app_user()
    _run(
        "DO $grants$ BEGIN "
        f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_user}') THEN "
        f"{_grants(app_user)} END IF; END $grants$;"
    )


def downgrade() -> None:
    app_user = _app_user()
    _run(
        "DO $revoke$ BEGIN "
        f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_user}') THEN "
        f"REVOKE ALL ON {', '.join(VIEWS + MATERIALIZED_VIEWS)} FROM {app_user}; "
        f"REVOKE INSERT, UPDATE, DELETE ON employees FROM {app_user}; "
        "REVOKE INSERT (login, password_hash, role, reader_id, employee_id, is_active, "
        f"last_login_at) ON user_accounts FROM {app_user}; "
        "REVOKE UPDATE (login, role, reader_id, employee_id, is_active) "
        f"ON user_accounts FROM {app_user}; "
        f"REVOKE EXECUTE ON FUNCTION {', '.join(FUNCTIONS)} FROM {app_user}; "
        "END IF; END $revoke$;"
    )
    for signature in FUNCTIONS:
        _run(f"DROP FUNCTION IF EXISTS {signature}")
    for view in VIEWS:
        _run(f"DROP VIEW IF EXISTS {view}")
    for view in MATERIALIZED_VIEWS:
        _run(f"DROP MATERIALIZED VIEW IF EXISTS {view}")
    for index in INDEXES:
        _run(f"DROP INDEX IF EXISTS {index}")
