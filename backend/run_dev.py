"""Локальный запуск API (в том числе на Windows).

На Windows асинхронный psycopg не поддерживает ProactorEventLoop, который
uvicorn использует по умолчанию, поэтому event loop создаётся явно через
asyncio.SelectorEventLoop. В Docker (Linux) API запускается обычной командой
uvicorn.

Пример:
    uv run python run_dev.py
    uv run python run_dev.py --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Запуск FastAPI-приложения библиотеки")
    parser.add_argument("--host", default="127.0.0.1", help="Интерфейс прослушивания")
    parser.add_argument("--port", type=int, default=8000, help="Порт API")
    args = parser.parse_args()

    config = uvicorn.Config("app.main:app", host=args.host, port=args.port, log_level="info")
    server = uvicorn.Server(config)
    if sys.platform == "win32":
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        server.run()


if __name__ == "__main__":
    main()
