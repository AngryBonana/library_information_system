from typing import Any

from fastapi import APIRouter, Query, Response
from sqlalchemy import and_, func, not_, select

from app.api.deps import SessionDep, StaffUser
from app.core.errors import ApiError
from app.models.catalog import Book, BookCopy
from app.models.circulation import Fine, Loan, LoanReturn, Reader
from app.schemas.circulation import LoanCreate, LoanRead, LoanReturnCreate, LoanStatus
from app.schemas.common import Page, build_page
from app.services.circulation import READER_NAME, call_db, paginate

router = APIRouter(tags=["Обслуживание: выдачи"])

IS_OVERDUE = and_(Loan.status == "active", Loan.due_at < func.now())


def _loan_query() -> Any:
    fines_total = (
        select(func.coalesce(func.sum(Fine.amount), 0))
        .where(Fine.loan_id == Loan.loan_id)
        .correlate(Loan)
        .scalar_subquery()
    )
    return (
        select(
            *Loan.__table__.c,
            BookCopy.barcode,
            Book.title.label("book_title"),
            READER_NAME.label("reader_name"),
            Reader.ticket_number,
            IS_OVERDUE.label("is_overdue"),
            LoanReturn.returned_at,
            LoanReturn.return_condition,
            fines_total.label("fines_total"),
        )
        .join(BookCopy, BookCopy.copy_id == Loan.copy_id)
        .join(Book, Book.book_id == BookCopy.book_id)
        .join(Reader, Reader.reader_id == Loan.reader_id)
        .outerjoin(LoanReturn, LoanReturn.loan_id == Loan.loan_id)
    )


async def load_loan(session: SessionDep, loan_id: int) -> LoanRead:
    row = (await session.execute(_loan_query().where(Loan.loan_id == loan_id))).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Выдача не найдена")
    return LoanRead.model_validate(dict(row))


@router.get("/loans", response_model=Page[LoanRead], summary="Список выдач")
async def list_loans(
    _: StaffUser,
    session: SessionDep,
    reader_id: int | None = Query(default=None, gt=0),
    copy_id: int | None = Query(default=None, gt=0),
    status: LoanStatus | None = None,
    overdue: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[LoanRead]:
    stmt = _loan_query()
    if reader_id:
        stmt = stmt.where(Loan.reader_id == reader_id)
    if copy_id:
        stmt = stmt.where(Loan.copy_id == copy_id)
    if status:
        stmt = stmt.where(Loan.status == status)
    if overdue is not None:
        stmt = stmt.where(IS_OVERDUE if overdue else not_(IS_OVERDUE))
    rows, total = await paginate(session, stmt.order_by(Loan.loan_id.desc()), page, page_size)
    return build_page([LoanRead.model_validate(dict(r)) for r in rows], page, page_size, total)


@router.post("/loans", response_model=LoanRead, status_code=201, summary="Выдать экземпляр")
async def create_loan(payload: LoanCreate, user: StaffUser, session: SessionDep) -> LoanRead:
    copy_id = payload.copy_id
    if copy_id is None:
        copy_id = await session.scalar(select(BookCopy.copy_id).where(BookCopy.barcode == payload.barcode))
        if copy_id is None:
            raise ApiError(404, "not_found", "Экземпляр с таким штрихкодом не найден")
    reader_id = payload.reader_id
    if reader_id is None:
        reader_id = await session.scalar(
            select(Reader.reader_id).where(Reader.ticket_number == payload.ticket_number)
        )
        if reader_id is None:
            raise ApiError(404, "not_found", "Читатель с таким билетом не найден")
    loan_id = await call_db(
        session,
        "SELECT issue_loan(:copy_id, :reader_id, :employee_id, :notes)",
        copy_id=copy_id,
        reader_id=reader_id,
        employee_id=user.employee_id,
        notes=payload.notes,
    )
    return await load_loan(session, loan_id)


@router.get("/loans/{loan_id}", response_model=LoanRead, summary="Выдача по ID")
async def get_loan(loan_id: int, _: StaffUser, session: SessionDep) -> LoanRead:
    return await load_loan(session, loan_id)


@router.post("/loans/{loan_id}/return", response_model=LoanRead, summary="Принять возврат")
async def return_loan(
    loan_id: int, payload: LoanReturnCreate, user: StaffUser, session: SessionDep
) -> LoanRead:
    await call_db(
        session,
        "SELECT return_loan(:loan_id, :employee_id, :condition, :comment, :damage_fine)",
        loan_id=loan_id,
        employee_id=user.employee_id,
        condition=payload.condition,
        comment=payload.comment,
        damage_fine=payload.damage_fine,
    )
    return await load_loan(session, loan_id)


@router.post("/loans/{loan_id}/renew", response_model=LoanRead, summary="Продлить срок")
async def renew(loan_id: int, _: StaffUser, session: SessionDep) -> LoanRead:
    await call_db(session, "SELECT renew_loan(:id)", id=loan_id)
    return await load_loan(session, loan_id)


@router.post("/loans/{loan_id}/lost", response_model=LoanRead, summary="Отметить утрату")
async def lost(loan_id: int, _: StaffUser, session: SessionDep) -> LoanRead:
    await call_db(session, "SELECT mark_loan_lost(:id)", id=loan_id)
    return await load_loan(session, loan_id)


@router.post("/copies/{copy_id}/write-off", status_code=204, summary="Списать экземпляр")
async def write_off(copy_id: int, _: StaffUser, session: SessionDep) -> Response:
    await call_db(session, "SELECT write_off_copy(:id)", id=copy_id)
    return Response(status_code=204)
