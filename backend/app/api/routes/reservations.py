from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import SessionDep, StaffUser
from app.api.routes.loans import load_loan
from app.core.errors import ApiError
from app.models.catalog import Book
from app.models.circulation import Reader, Reservation
from app.schemas.circulation import (
    ExpireResult,
    LoanRead,
    ReservationCreate,
    ReservationRead,
    ReservationStatus,
)
from app.schemas.common import Page, build_page
from app.services.circulation import READER_NAME, call_db, paginate

router = APIRouter(tags=["Обслуживание: брони"])


def _query() -> Any:
    return (
        select(*Reservation.__table__.c, READER_NAME.label("reader_name"), Book.title.label("book_title"))
        .join(Reader, Reader.reader_id == Reservation.reader_id)
        .join(Book, Book.book_id == Reservation.book_id)
    )


async def _load(session: SessionDep, reservation_id: int) -> ReservationRead:
    stmt = _query().where(Reservation.reservation_id == reservation_id)
    row = (await session.execute(stmt)).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Бронь не найдена")
    return ReservationRead.model_validate(dict(row))


@router.get("/reservations", response_model=Page[ReservationRead], summary="Список броней")
async def list_reservations(
    _: StaffUser,
    session: SessionDep,
    reader_id: int | None = Query(default=None, gt=0),
    book_id: int | None = Query(default=None, gt=0),
    status: ReservationStatus | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[ReservationRead]:
    stmt = _query()
    if reader_id:
        stmt = stmt.where(Reservation.reader_id == reader_id)
    if book_id:
        stmt = stmt.where(Reservation.book_id == book_id)
    if status:
        stmt = stmt.where(Reservation.status == status)
    stmt = stmt.order_by(Reservation.created_at, Reservation.reservation_id)
    rows, total = await paginate(session, stmt, page, page_size)
    return build_page([ReservationRead.model_validate(dict(r)) for r in rows], page, page_size, total)


@router.post("/reservations", response_model=ReservationRead, status_code=201, summary="Забронировать")
async def create(payload: ReservationCreate, _: StaffUser, session: SessionDep) -> ReservationRead:
    reservation_id = await call_db(
        session,
        "SELECT reserve_book(:reader_id, :book_id)",
        reader_id=payload.reader_id,
        book_id=payload.book_id,
    )
    return await _load(session, reservation_id)


@router.post("/reservations/expire", response_model=ExpireResult, summary="Закрыть просроченные брони")
async def expire(_: StaffUser, session: SessionDep) -> ExpireResult:
    return ExpireResult(expired=await call_db(session, "SELECT expire_reservations()"))


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationRead, summary="Отменить")
async def cancel(reservation_id: int, _: StaffUser, session: SessionDep) -> ReservationRead:
    await call_db(session, "SELECT cancel_reservation(:id)", id=reservation_id)
    return await _load(session, reservation_id)


@router.post("/reservations/{reservation_id}/ready", response_model=ReservationRead, summary="Готова")
async def ready(reservation_id: int, _: StaffUser, session: SessionDep) -> ReservationRead:
    await call_db(session, "SELECT mark_reservation_ready(:id)", id=reservation_id)
    return await _load(session, reservation_id)


@router.post("/reservations/{reservation_id}/issue", response_model=LoanRead, summary="Выдать по брони")
async def issue(reservation_id: int, user: StaffUser, session: SessionDep) -> LoanRead:
    reservation = await _load(session, reservation_id)
    if reservation.status != "ready":
        raise ApiError(409, "reservation_not_active", "Бронь не готова к выдаче")
    loan_id = await call_db(
        session,
        "SELECT issue_loan(:copy_id, :reader_id, :employee_id)",
        copy_id=reservation.ready_copy_id,
        reader_id=reservation.reader_id,
        employee_id=user.employee_id,
    )
    return await load_loan(session, loan_id)
