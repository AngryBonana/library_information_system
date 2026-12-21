from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import (
    admin,
    auth,
    authors,
    books,
    cabinet,
    categories,
    copies,
    fines,
    health,
    loans,
    publishers,
    readers,
    reports,
    reservations,
)
from app.core.config import settings
from app.core.exception_handlers import register_exception_handlers
from app.db.session import engine

DESCRIPTION = """
REST API информационной системы библиотеки.

- Каталог книг и справочников, физический фонд экземпляров.
- Аутентификация по JWT, роли: `reader`, `librarian`, `admin`.
- Изменение каталога и обслуживание доступно ролям `librarian` и `admin`.
- Читательский кабинет (`/cabinet/*`) — только собственные данные читателя.
- Отчёты (`/reports/*`) — чтение представлений/MV; обновление MV — только `admin`.
- Администрирование (`/admin/*`) — сотрудники, учётные записи и журнал аудита, только `admin`.

Единый формат ошибок: `{"error": {"code": "...", "message": "...", "details": ...}}`.
"""


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        openapi_tags=[
            {"name": "Система", "description": "Проверка доступности сервиса"},
            {"name": "Аутентификация", "description": "Вход и текущий пользователь"},
            {"name": "Каталог: издательства", "description": "Справочник издательств"},
            {"name": "Каталог: авторы", "description": "Справочник авторов"},
            {"name": "Каталог: категории", "description": "Жанры и тематические категории"},
            {"name": "Каталог: книги", "description": "Библиографические записи и поиск по каталогу"},
            {"name": "Каталог: экземпляры", "description": "Физические экземпляры библиотечного фонда"},
            {"name": "Обслуживание: читатели", "description": "Читатели и их категории"},
            {"name": "Обслуживание: выдачи", "description": "Выдача, возврат, продление, утрата"},
            {"name": "Обслуживание: брони", "description": "Очередь бронирований"},
            {"name": "Обслуживание: штрафы", "description": "Оплата и списание"},
            {"name": "Кабинет читателя", "description": "Профиль, выдачи, брони и штрафы читателя"},
            {"name": "Отчёты", "description": "Аналитические отчёты по представлениям и MV"},
            {
                "name": "Администрирование",
                "description": "Сотрудники, учётные записи и журнал аудита (admin)",
            },
        ],
    )
    register_exception_handlers(application)

    application.include_router(health.router)
    application.include_router(auth.router, prefix=settings.api_v1_prefix)
    application.include_router(publishers.router, prefix=settings.api_v1_prefix)
    application.include_router(authors.router, prefix=settings.api_v1_prefix)
    application.include_router(categories.router, prefix=settings.api_v1_prefix)
    application.include_router(books.router, prefix=settings.api_v1_prefix)
    application.include_router(copies.router, prefix=settings.api_v1_prefix)
    for module in (readers, loans, reservations, fines, cabinet, reports, admin):
        application.include_router(module.router, prefix=settings.api_v1_prefix)
    return application


app = create_app()
