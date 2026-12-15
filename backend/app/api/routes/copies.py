from datetime import date
from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, or_, select

from app.api.deps import SessionDep, StaffUser
from app.core.errors import ApiError
from app.models.catalog import Book, BookCopy
from app.schemas.catalog import BookCopyCreate, BookCopyRead, BookCopyUpdate, CopyCondition
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern

router = APIRouter(tags=["Каталог: экземпляры"])

SORT_COLUMNS = {
    "copy_id": BookCopy.copy_id,
    "inventory_number": BookCopy.inventory_number,
    "acquired_at": BookCopy.acquired_at,
    "status": BookCopy.status,
}

CopyStatus = Literal["available", "loaned", "reserved", "written_off", "lost"]


def _to_read(copy: BookCopy, book_title: str) -> BookCopyRead:
    return BookCopyRead(
        copy_id=copy.copy_id,
        book_id=copy.book_id,
        book_title=book_title,
        inventory_number=copy.inventory_number,
        barcode=copy.barcode,
        shelf_location=copy.shelf_location,
        copy_condition=copy.copy_condition,
        status=copy.status,
        acquired_at=copy.acquired_at,
        replacement_price=copy.replacement_price,
        created_at=copy.created_at,
        updated_at=copy.updated_at,
    )


async def _load_copy(session: SessionDep, copy_id: int) -> BookCopyRead:
    stmt = (
        select(BookCopy, Book.title)
        .join(Book, BookCopy.book_id == Book.book_id)
        .where(BookCopy.copy_id == copy_id)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Экземпляр не найден")
    copy, book_title = row
    return _to_read(copy, book_title)


@router.get("/copies", response_model=Page[BookCopyRead], summary="Список экземпляров фонда")
async def list_copies(
    session: SessionDep,
    book_id: int | None = Query(default=None, gt=0),
    status: CopyStatus | None = Query(default=None),
    copy_condition: CopyCondition | None = Query(default=None),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Поиск по инвентарному номеру, штрихкоду, месту хранения или названию книги",
    ),
    sort: Literal["copy_id", "inventory_number", "acquired_at", "status"] = "copy_id",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[BookCopyRead]:
    filters = []
    if book_id is not None:
        filters.append(BookCopy.book_id == book_id)
    if status is not None:
        filters.append(BookCopy.status == status)
    if copy_condition is not None:
        filters.append(BookCopy.copy_condition == copy_condition)
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(BookCopy.inventory_number, pattern),
                ilike_ci(BookCopy.barcode, pattern),
                ilike_ci(BookCopy.shelf_location, pattern),
                ilike_ci(Book.title, pattern),
            )
        )

    total = (
        await session.scalar(
            select(func.count(BookCopy.copy_id)).join(Book, BookCopy.book_id == Book.book_id).where(*filters)
        )
        or 0
    )

    column = SORT_COLUMNS[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "copy_id" else [ordering, BookCopy.copy_id.asc()]

    rows = (
        await session.execute(
            select(BookCopy, Book.title)
            .join(Book, BookCopy.book_id == Book.book_id)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    items = [_to_read(copy, book_title) for copy, book_title in rows]
    return build_page(items, page, page_size, total)


@router.post(
    "/books/{book_id}/copies",
    response_model=BookCopyRead,
    status_code=201,
    summary="Добавить экземпляр в фонд",
)
async def create_copy(
    book_id: int, payload: BookCopyCreate, _: StaffUser, session: SessionDep
) -> BookCopyRead:
    book = await session.get(Book, book_id)
    if book is None:
        raise ApiError(404, "not_found", "Книга не найдена")

    copy = BookCopy(
        book_id=book_id,
        inventory_number=payload.inventory_number,
        barcode=payload.barcode,
        shelf_location=payload.shelf_location,
        copy_condition=payload.copy_condition,
        status="available",
        acquired_at=payload.acquired_at or date.today(),
        replacement_price=payload.replacement_price,
    )
    session.add(copy)
    await session.flush()
    await session.refresh(copy)
    await session.commit()
    return await _load_copy(session, copy.copy_id)


@router.get("/copies/{copy_id}", response_model=BookCopyRead, summary="Экземпляр по ID")
async def get_copy(copy_id: int, session: SessionDep) -> BookCopyRead:
    return await _load_copy(session, copy_id)


@router.patch("/copies/{copy_id}", response_model=BookCopyRead, summary="Изменить учётные данные экземпляра")
async def update_copy(
    copy_id: int, payload: BookCopyUpdate, _: StaffUser, session: SessionDep
) -> BookCopyRead:
    copy = await get_or_404(session, BookCopy, copy_id, "Экземпляр не найден")
    ensure_not_null_on_update(
        payload,
        ("inventory_number", "barcode", "copy_condition", "acquired_at", "replacement_price"),
    )
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(copy, field, value)
    await session.commit()
    return await _load_copy(session, copy_id)


@router.delete("/copies/{copy_id}", status_code=204, summary="Удалить доступный экземпляр без истории")
async def delete_copy(copy_id: int, _: StaffUser, session: SessionDep) -> Response:
    copy = await get_or_404(session, BookCopy, copy_id, "Экземпляр не найден")
    if copy.status != "available":
        raise ApiError(
            409,
            "copy_in_use",
            "Удалить можно только доступный экземпляр; для остальных используйте списание",
            details={"status": copy.status},
        )
    await session.execute(delete(BookCopy).where(BookCopy.copy_id == copy_id))
    await session.commit()
    return Response(status_code=204)
