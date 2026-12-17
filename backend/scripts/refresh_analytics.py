"""Обновление аналитических материализованных представлений.

Примеры запуска (из каталога backend или контейнера migrate):

    uv run python -m scripts.refresh_analytics
    docker compose run --rm migrate python -m scripts.refresh_analytics

Требуется DSN владельца схемы (MIGRATION_DATABASE_URL) либо роли с правами
владельца MV: `REFRESH MATERIALIZED VIEW CONCURRENTLY` требует уникального
индекса на MV и не может выполняться от имени обычной runtime-роли без
соответствующих прав. Обновление идёт вне явной транзакции (autocommit), чтобы
не блокировать читателей на время пересчёта.

Через API то же обновление доступно администратору: POST /api/v1/reports/refresh
(вызывает SECURITY DEFINER функцию refresh_analytics()).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

MATERIALIZED_VIEWS = (
    "public.mv_popular_books",
    "public.mv_library_monthly_stats",
)


def normalize_dsn(dsn: str) -> str:
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )


def refresh(dsn: str) -> dict[str, tuple[int, float]]:
    stats: dict[str, tuple[int, float]] = {}
    with psycopg.connect(dsn, autocommit=True) as conn:
        for view in MATERIALIZED_VIEWS:
            started = time.perf_counter()
            conn.execute(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {view}")
            elapsed = time.perf_counter() - started
            rows = conn.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
            stats[view] = (rows, elapsed)
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Обновить аналитические материализованные представления")
    parser.add_argument(
        "--dsn",
        default=os.getenv("MIGRATION_DATABASE_URL") or os.getenv("DATABASE_URL"),
        help="DSN PostgreSQL (по умолчанию MIGRATION_DATABASE_URL или DATABASE_URL)",
    )
    args = parser.parse_args(argv)
    if not args.dsn:
        print("Не задан DSN: используйте --dsn или переменную MIGRATION_DATABASE_URL.", file=sys.stderr)
        return 2

    try:
        stats = refresh(normalize_dsn(args.dsn))
    except psycopg.Error as exc:
        print(f"Ошибка обновления MV: {exc}", file=sys.stderr)
        return 1

    for view, (rows, elapsed) in stats.items():
        print(f"REFRESH {view}: строк={rows}, время={elapsed:.3f} с")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
