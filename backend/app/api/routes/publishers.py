from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, or_, select

from app.api.deps import SessionDep, StaffUser
from app.models.catalog import Publisher
from app.schemas.catalog import PublisherCreate, PublisherRead, PublisherUpdate
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern

router = APIRouter(prefix="/publishers", tags=["Каталог: издательства"])

SORT_COLUMNS = {
    "name": Publisher.name,
    "city": Publisher.city,
    "publisher_id": Publisher.publisher_id,
}


@router.get("", response_model=Page[PublisherRead], summary="Список издательств")
async def list_publishers(
    session: SessionDep,
    q: str | None = Query(default=None, max_length=100, description="Поиск по названию или городу"),
    sort: Literal["name", "city", "publisher_id"] = "name",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[PublisherRead]:
    filters = []
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(Publisher.name, pattern),
                ilike_ci(Publisher.city, pattern),
            )
        )

    total = await session.scalar(select(func.count()).select_from(Publisher).where(*filters)) or 0
    column = SORT_COLUMNS[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "publisher_id" else [ordering, Publisher.publisher_id.asc()]

    items = (
        await session.scalars(
            select(Publisher)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return build_page(list(items), page, page_size, total)


@router.post("", response_model=PublisherRead, status_code=201, summary="Создать издательство")
async def create_publisher(payload: PublisherCreate, _: StaffUser, session: SessionDep) -> Publisher:
    publisher = Publisher(name=payload.name, city=payload.city, website=payload.website)
    session.add(publisher)
    await session.flush()
    await session.refresh(publisher)
    await session.commit()
    return publisher


@router.get("/{publisher_id}", response_model=PublisherRead, summary="Издательство по ID")
async def get_publisher(publisher_id: int, session: SessionDep) -> Publisher:
    return await get_or_404(session, Publisher, publisher_id, "Издательство не найдено")


@router.patch("/{publisher_id}", response_model=PublisherRead, summary="Изменить издательство")
async def update_publisher(
    publisher_id: int, payload: PublisherUpdate, _: StaffUser, session: SessionDep
) -> Publisher:
    publisher = await get_or_404(session, Publisher, publisher_id, "Издательство не найдено")
    ensure_not_null_on_update(payload, ("name",))
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(publisher, field, value)
    await session.commit()
    await session.refresh(publisher)
    return publisher


@router.delete("/{publisher_id}", status_code=204, summary="Удалить издательство")
async def delete_publisher(publisher_id: int, _: StaffUser, session: SessionDep) -> Response:
    await get_or_404(session, Publisher, publisher_id, "Издательство не найдено")
    await session.execute(delete(Publisher).where(Publisher.publisher_id == publisher_id))
    await session.commit()
    return Response(status_code=204)
