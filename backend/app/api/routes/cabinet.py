"""Читательский кабинет: только собственные данные текущего читателя."""

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import not_, select, text

from app.api.deps import ReaderUser, SessionDep
from app.api.routes.loans import IS_OVERDUE, _loan_query
from app.core.errors import ApiError
from app.models.catalog import Book
from app.models.circulation import Fine, Loan, Reader, Reservation
from app.schemas.circulation import (
    FineRead,
    FineStatus,
    LoanRead,
    LoanStatus,
    ReservationRead,
    ReservationStatus,
)
from app.schemas.common import Page, build_page
from app.schemas.reports import CabinetProfile, CabinetReservationCreate
from app.services.circulation import READER_NAME, call_db, paginate

router = APIRouter(prefix="/cabinet", tags=["Кабинет читателя"])


async def _profile(session: SessionDep, reader_id: int) -> CabinetProfile:
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT
                    r.reader_id,
                    r.ticket_number,
                    r.last_name,
                    r.first_name,
                    r.middle_name,
                    r.email,
                    r.phone,
                    r.birth_date,
                    r.registered_at,
                    r.status,
                    r.block_reason,
                    rc.reader_category_id,
                    rc.name AS category_name,
                    rc.max_active_loans,
                    rc.loan_days,
                    rc.daily_fine,
                    rc.max_unpaid_fine,
                    d.active_loans,
                    d.overdue_loans,
                    d.unpaid_fines_total
                FROM readers r
                JOIN reader_categories rc
                  ON rc.reader_category_id = r.reader_category_id
                JOIN v_reader_debts d ON d.reader_id = r.reader_id
                WHERE r.reader_id = :reader_id
                """
                ),
                {"reader_id": reader_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ApiError(404, "not_found", "Профиль читателя не найден")
    return CabinetProfile.model_validate(dict(row))


def _reservation_query() -> Any:
    return (
        select(
            *Reservation.__table__.c,
            READER_NAME.label("reader_name"),
            Book.title.label("book_title"),
        )
        .join(Reader, Reader.reader_id == Reservation.reader_id)
        .join(Book, Book.book_id == Reservation.book_id)
    )


async def _load_reservation(session: SessionDep, reader_id: int, reservation_id: int) -> ReservationRead:
    row = (
        (
            await session.execute(
                _reservation_query().where(
                    Reservation.reservation_id == reservation_id,
                    Reservation.reader_id == reader_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ApiError(404, "not_found", "Бронь не найдена")
    return ReservationRead.model_validate(dict(row))


@router.get("/profile", response_model=CabinetProfile, summary="Профиль читателя")
async def get_profile(user: ReaderUser, session: SessionDep) -> CabinetProfile:
    return await _profile(session, user.reader_id)


@router.get("/loans", response_model=Page[LoanRead], summary="Мои выдачи")
async def list_my_loans(
    user: ReaderUser,
    session: SessionDep,
    status: LoanStatus | None = None,
    overdue: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[LoanRead]:
    stmt = _loan_query().where(Loan.reader_id == user.reader_id)
    if status:
        stmt = stmt.where(Loan.status == status)
    if overdue is not None:
        stmt = stmt.where(IS_OVERDUE if overdue else not_(IS_OVERDUE))
    rows, total = await paginate(session, stmt.order_by(Loan.loan_id.desc()), page, page_size)
    return build_page([LoanRead.model_validate(dict(r)) for r in rows], page, page_size, total)


@router.get("/reservations", response_model=Page[ReservationRead], summary="Мои брони")
async def list_my_reservations(
    user: ReaderUser,
    session: SessionDep,
    status: ReservationStatus | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[ReservationRead]:
    stmt = _reservation_query().where(Reservation.reader_id == user.reader_id)
    if status:
        stmt = stmt.where(Reservation.status == status)
    stmt = stmt.order_by(Reservation.created_at.desc(), Reservation.reservation_id.desc())
    rows, total = await paginate(session, stmt, page, page_size)
    return build_page([ReservationRead.model_validate(dict(r)) for r in rows], page, page_size, total)


@router.post(
    "/reservations",
    response_model=ReservationRead,
    status_code=201,
    summary="Забронировать книгу",
)
async def create_my_reservation(
    payload: CabinetReservationCreate, user: ReaderUser, session: SessionDep
) -> ReservationRead:
    reservation_id = await call_db(
        session,
        "SELECT reserve_book(:reader_id, :book_id)",
        reader_id=user.reader_id,
        book_id=payload.book_id,
    )
    return await _load_reservation(session, user.reader_id, reservation_id)


@router.post(
    "/reservations/{reservation_id}/cancel",
    response_model=ReservationRead,
    summary="Отменить свою бронь",
)
async def cancel_my_reservation(
    reservation_id: int, user: ReaderUser, session: SessionDep
) -> ReservationRead:
    await _load_reservation(session, user.reader_id, reservation_id)
    await call_db(session, "SELECT cancel_reservation(:id)", id=reservation_id)
    return await _load_reservation(session, user.reader_id, reservation_id)


@router.get("/fines", response_model=Page[FineRead], summary="Мои штрафы")
async def list_my_fines(
    user: ReaderUser,
    session: SessionDep,
    status: FineStatus | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[FineRead]:
    stmt = select(*Fine.__table__.c, READER_NAME.label("reader_name")).join(
        Reader, Reader.reader_id == Fine.reader_id
    )
    stmt = stmt.where(Fine.reader_id == user.reader_id)
    if status:
        stmt = stmt.where(Fine.status == status)
    rows, total = await paginate(session, stmt.order_by(Fine.fine_id.desc()), page, page_size)
    return build_page([FineRead.model_validate(dict(r)) for r in rows], page, page_size, total)
