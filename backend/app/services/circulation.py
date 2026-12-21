from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.circulation import Reader

READER_NAME = func.concat_ws(" ", Reader.last_name, Reader.first_name, Reader.middle_name)


async def call_db(session: AsyncSession, sql: str, **params: Any) -> Any:
    """Вызывает функцию БД и фиксирует транзакцию. Ошибки SQLSTATE обрабатывает общий handler."""
    result = await session.scalar(text(sql), params)
    await session.commit()
    return result


async def paginate(session: AsyncSession, stmt: Any, page: int, page_size: int) -> tuple[list[Any], int]:
    total = await session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = (await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))).mappings().all()
    return list(rows), total
