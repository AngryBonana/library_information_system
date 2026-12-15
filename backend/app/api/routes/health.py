from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.db.session import get_session

router = APIRouter(tags=["Система"])


@router.get("/health", summary="Проверка доступности API и БД")
async def health(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        raise ApiError(503, "database_unavailable", "База данных недоступна") from exc
    return {"status": "ok", "database": "ok"}
