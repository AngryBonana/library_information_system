from typing import Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, or_, select

from app.api.deps import SessionDep, StaffUser
from app.core.errors import ApiError
from app.models.circulation import Fine, Loan, Reader, ReaderCategory
from app.schemas.circulation import (
    ReaderCard,
    ReaderCategoryRead,
    ReaderCreate,
    ReaderRead,
    ReaderStatus,
    ReaderUpdate,
)
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern
from app.services.circulation import READER_NAME, call_db

router = APIRouter(tags=["Обслуживание: читатели"])


@router.get("/reader-categories", response_model=list[ReaderCategoryRead], summary="Категории читателей")
async def list_reader_categories(_: StaffUser, session: SessionDep) -> list[ReaderCategory]:
    stmt = select(ReaderCategory).order_by(ReaderCategory.reader_category_id)
    return list((await session.scalars(stmt)).all())


@router.get("/readers", response_model=Page[ReaderRead], summary="Список читателей")
async def list_readers(
    _: StaffUser,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=200),
    status: ReaderStatus | None = None,
    reader_category_id: int | None = Query(default=None, gt=0),
    sort: Literal["last_name", "ticket_number", "registered_at"] = "last_name",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[ReaderRead]:
    filters = []
    if status:
        filters.append(Reader.status == status)
    if reader_category_id:
        filters.append(Reader.reader_category_id == reader_category_id)
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(READER_NAME, pattern),
                ilike_ci(Reader.ticket_number, pattern),
                ilike_ci(Reader.email, pattern),
            )
        )
    total = await session.scalar(select(func.count(Reader.reader_id)).where(*filters)) or 0
    column = getattr(Reader, sort)
    stmt = (
        select(Reader)
        .where(*filters)
        .order_by(column.asc() if order == "asc" else column.desc(), Reader.reader_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [ReaderRead.model_validate(r) for r in (await session.scalars(stmt)).all()]
    return build_page(items, page, page_size, total)


async def _card(session: SessionDep, reader_id: int) -> ReaderCard:
    reader = await session.get(Reader, reader_id, populate_existing=True)
    if reader is None:
        raise ApiError(404, "not_found", "Читатель не найден")
    active = await session.scalar(
        select(func.count(Loan.loan_id)).where(Loan.reader_id == reader_id, Loan.status == "active")
    )
    unpaid = await session.scalar(
        select(func.coalesce(func.sum(Fine.amount), 0)).where(
            Fine.reader_id == reader_id, Fine.status == "unpaid"
        )
    )
    base = ReaderRead.model_validate(reader).model_dump()
    return ReaderCard(**base, active_loans=active, unpaid_fines=unpaid)


@router.post("/readers", response_model=ReaderCard, status_code=201, summary="Зарегистрировать читателя")
async def create_reader(payload: ReaderCreate, _: StaffUser, session: SessionDep) -> ReaderCard:
    # Учётная запись для входа здесь не создаётся (администрирование — участник 3).
    reader = Reader(**payload.model_dump())
    session.add(reader)
    await session.flush()
    reader_id = reader.reader_id
    await session.commit()
    return await _card(session, reader_id)


@router.get("/readers/{reader_id}", response_model=ReaderCard, summary="Карточка читателя")
async def get_reader(reader_id: int, _: StaffUser, session: SessionDep) -> ReaderCard:
    return await _card(session, reader_id)


@router.patch("/readers/{reader_id}", response_model=ReaderCard, summary="Изменить читателя / блокировка")
async def update_reader(
    reader_id: int, payload: ReaderUpdate, _: StaffUser, session: SessionDep
) -> ReaderCard:
    reader = await get_or_404(session, Reader, reader_id, "Читатель не найден")
    ensure_not_null_on_update(
        payload,
        ("ticket_number", "last_name", "first_name", "email", "reader_category_id", "status"),
    )
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(reader, field, value)
    if reader.status != "blocked":
        reader.block_reason = None
    await session.commit()
    return await _card(session, reader_id)


@router.delete("/readers/{reader_id}", status_code=204, summary="Архивировать читателя")
async def archive(reader_id: int, _: StaffUser, session: SessionDep) -> Response:
    await call_db(session, "SELECT archive_reader(:id)", id=reader_id)
    return Response(status_code=204)
