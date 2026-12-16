from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import SessionDep, StaffUser
from app.core.errors import ApiError
from app.models.circulation import Fine, Reader
from app.schemas.circulation import FineRead, FineStatus
from app.schemas.common import Page, build_page
from app.services.circulation import READER_NAME, call_db, paginate

router = APIRouter(tags=["Обслуживание: штрафы"])


def _query() -> Any:
    return select(*Fine.__table__.c, READER_NAME.label("reader_name")).join(
        Reader, Reader.reader_id == Fine.reader_id
    )


async def _load(session: SessionDep, fine_id: int) -> FineRead:
    row = (await session.execute(_query().where(Fine.fine_id == fine_id))).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "Штраф не найден")
    return FineRead.model_validate(dict(row))


@router.get("/fines", response_model=Page[FineRead], summary="Список штрафов")
async def list_fines(
    _: StaffUser,
    session: SessionDep,
    reader_id: int | None = Query(default=None, gt=0),
    status: FineStatus | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[FineRead]:
    stmt = _query()
    if reader_id:
        stmt = stmt.where(Fine.reader_id == reader_id)
    if status:
        stmt = stmt.where(Fine.status == status)
    rows, total = await paginate(session, stmt.order_by(Fine.fine_id.desc()), page, page_size)
    return build_page([FineRead.model_validate(dict(r)) for r in rows], page, page_size, total)


@router.post("/fines/{fine_id}/pay", response_model=FineRead, summary="Оплатить штраф")
async def pay(fine_id: int, user: StaffUser, session: SessionDep) -> FineRead:
    await call_db(session, "SELECT pay_fine(:id, :emp)", id=fine_id, emp=user.employee_id)
    return await _load(session, fine_id)


@router.post("/fines/{fine_id}/waive", response_model=FineRead, summary="Списать штраф")
async def waive(fine_id: int, user: StaffUser, session: SessionDep) -> FineRead:
    await call_db(session, "SELECT waive_fine(:id, :emp)", id=fine_id, emp=user.employee_id)
    return await _load(session, fine_id)
