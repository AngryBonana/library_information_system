"""Общие фикстуры интеграционных тестов.

Тесты работают с реальным PostgreSQL. Перед запуском должны быть заданы:

    TEST_MIGRATION_URL — DSN владельца схемы (создание тестовой БД, Alembic,
                         генератор, загрузчик, служебные проверки);
    TEST_DATABASE_URL  — DSN роли приложения library_app (используется API).

Тестовая БД пересоздаётся один раз за сессию, между тестами все таблицы
очищаются через TRUNCATE ... RESTART IDENTITY CASCADE.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import make_url

if sys.platform == "win32":
    # psycopg в асинхронном режиме не поддерживает ProactorEventLoop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

BACKEND_DIR = Path(__file__).resolve().parents[1]

TEST_MIGRATION_URL = os.getenv("TEST_MIGRATION_URL")
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

if not TEST_MIGRATION_URL or not TEST_DATABASE_URL:
    raise RuntimeError(
        "Для запуска тестов задайте TEST_MIGRATION_URL (владелец схемы) и "
        "TEST_DATABASE_URL (роль library_app). Пример — в README.md."
    )

# Важно: переменные выставляются до импорта app.*, т.к. настройки читаются при импорте.
os.environ["MIGRATION_DATABASE_URL"] = TEST_MIGRATION_URL
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("JWT_SECRET", "test-secret-key-at-least-32-characters-long")
os.environ["DB_DISABLE_POOL"] = "true"

DEFAULT_PASSWORD = "Test-pass-12345"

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


def normalize_dsn(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )


def _run_migrations() -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    old_url = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = TEST_MIGRATION_URL
    try:
        command.upgrade(cfg, "head")
    finally:
        if old_url is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = old_url


@pytest.fixture(scope="session", autouse=True)
def prepare_database() -> Iterator[None]:
    import psycopg
    from psycopg import sql as pgsql

    parsed = make_url(TEST_MIGRATION_URL)
    if not parsed.database:
        raise RuntimeError("В TEST_MIGRATION_URL не указано имя тестовой БД")
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)

    with psycopg.connect(normalize_dsn(admin_url), autocommit=True) as admin:
        admin.execute(
            pgsql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(pgsql.Identifier(parsed.database))
        )
        admin.execute(pgsql.SQL("CREATE DATABASE {}").format(pgsql.Identifier(parsed.database)))

    _run_migrations()
    yield


@pytest.fixture(autouse=True)
def clean_tables(prepare_database: Any) -> Iterator[None]:
    import psycopg

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL), autocommit=True) as conn:
        conn.execute(f"TRUNCATE TABLE {', '.join(ALL_TABLES)} RESTART IDENTITY CASCADE")
        conn.execute("REFRESH MATERIALIZED VIEW public.mv_popular_books")
        conn.execute("REFRESH MATERIALIZED VIEW public.mv_library_monthly_stats")
    yield


@pytest.fixture
def owner_db() -> Iterator[Any]:
    """Соединение владельца схемы в autocommit-режиме для подготовки и проверок."""
    import psycopg

    with psycopg.connect(normalize_dsn(TEST_MIGRATION_URL), autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
def password_hash() -> str:
    from app.core.passwords import hash_password

    return hash_password(DEFAULT_PASSWORD)


@pytest.fixture
def app() -> Any:
    from app.main import create_app

    return create_app()


@pytest.fixture
async def client(app: Any) -> Any:
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.fixture
async def librarian_headers(client: Any, owner_db: Any, password_hash: str) -> dict[str, str]:
    from tests.helpers import login_headers, seed_staff

    seed_staff(
        owner_db,
        password_hash,
        login="librarian@test.local",
        role="librarian",
    )
    return await login_headers(client, "librarian@test.local", DEFAULT_PASSWORD)


@pytest.fixture
async def admin_headers(client: Any, owner_db: Any, password_hash: str) -> dict[str, str]:
    from tests.helpers import login_headers, seed_staff

    seed_staff(
        owner_db,
        password_hash,
        login="admin@test.local",
        role="admin",
    )
    return await login_headers(client, "admin@test.local", DEFAULT_PASSWORD)
