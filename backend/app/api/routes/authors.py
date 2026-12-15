from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, or_, select

from app.api.deps import SessionDep, StaffUser
from app.models.catalog import Author
from app.schemas.catalog import AuthorCreate, AuthorRead, AuthorUpdate
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern

router = APIRouter(prefix="/authors", tags=["Каталог: авторы"])

SORT_COLUMNS = {
    "last_name": Author.last_name,
    "first_name": Author.first_name,
    "author_id": Author.author_id,
}


@router.get("", response_model=Page[AuthorRead], summary="Список авторов")
async def list_authors(
    session: SessionDep,
    q: str | None = Query(default=None, max_length=100, description="Поиск по ФИО"),
    sort: Literal["last_name", "first_name", "author_id"] = "last_name",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[AuthorRead]:
    filters = []
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(Author.last_name, pattern),
                ilike_ci(Author.first_name, pattern),
                ilike_ci(Author.middle_name, pattern),
            )
        )

    total = await session.scalar(select(func.count()).select_from(Author).where(*filters)) or 0
    column = SORT_COLUMNS[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    if sort == "last_name":
        order_by = [ordering, Author.first_name.asc(), Author.author_id.asc()]
    elif sort == "first_name":
        order_by = [ordering, Author.last_name.asc(), Author.author_id.asc()]
    else:
        order_by = [ordering]

    items = (
        await session.scalars(
            select(Author).where(*filters).order_by(*order_by).offset((page - 1) * page_size).limit(page_size)
        )
    ).all()
    return build_page(list(items), page, page_size, total)


@router.post("", response_model=AuthorRead, status_code=201, summary="Создать автора")
async def create_author(payload: AuthorCreate, _: StaffUser, session: SessionDep) -> Author:
    author = Author(
        last_name=payload.last_name,
        first_name=payload.first_name,
        middle_name=payload.middle_name,
        country=payload.country,
        biography=payload.biography,
    )
    session.add(author)
    await session.flush()
    await session.refresh(author)
    await session.commit()
    return author


@router.get("/{author_id}", response_model=AuthorRead, summary="Автор по ID")
async def get_author(author_id: int, session: SessionDep) -> Author:
    return await get_or_404(session, Author, author_id, "Автор не найден")


@router.patch("/{author_id}", response_model=AuthorRead, summary="Изменить автора")
async def update_author(author_id: int, payload: AuthorUpdate, _: StaffUser, session: SessionDep) -> Author:
    author = await get_or_404(session, Author, author_id, "Автор не найден")
    ensure_not_null_on_update(payload, ("last_name", "first_name"))
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(author, field, value)
    await session.commit()
    await session.refresh(author)
    return author


@router.delete("/{author_id}", status_code=204, summary="Удалить автора")
async def delete_author(author_id: int, _: StaffUser, session: SessionDep) -> Response:
    await get_or_404(session, Author, author_id, "Автор не найден")
    await session.execute(delete(Author).where(Author.author_id == author_id))
    await session.commit()
    return Response(status_code=204)
