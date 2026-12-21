from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError


def like_pattern(value: str) -> str:
    """Экранирует % и _ для безопасного ILIKE-поиска по подстроке."""
    escaped = value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


ICU_CI_COLLATION = "und-x-icu"


def ilike_ci(column: Any, pattern: str) -> Any:
    """Регистронезависимый поиск по подстроке, не зависящий от локали кластера.

    Явная ICU-коллация нужна, чтобы ILIKE корректно сворачивал регистр
    кириллицы и в кластерах с локалью C/POSIX.
    """
    return column.collate(ICU_CI_COLLATION).ilike(pattern, escape="\\")


def ensure_not_null_on_update(payload: BaseModel, required_fields: tuple[str, ...]) -> None:
    """PATCH не должен обнулять поля, у которых в БД NOT NULL."""
    fields_set = payload.model_fields_set
    for field in required_fields:
        if field in fields_set and getattr(payload, field) is None:
            raise ApiError(
                422,
                "validation_error",
                f"Поле {field} не может быть null",
                details={"field": field},
            )


async def get_or_404(session: AsyncSession, model: Any, pk: int, message: str) -> Any:
    obj = await session.get(model, pk)
    if obj is None:
        raise ApiError(404, "not_found", message)
    return obj
