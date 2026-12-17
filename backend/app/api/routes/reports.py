"""Отчётные и аналитические эндпоинты (staff/admin)."""

from typing import Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.api.deps import AdminUser, SessionDep, StaffUser
from app.schemas.common import Page, build_page
from app.schemas.reports import (
    DebtorRow,
    FundByCategoryRow,
    MonthlyStatsRow,
    OverdueLoanRow,
    PopularAuthorRow,
    PopularBookRow,
    RefreshResult,
    ReportSummary,
    ReservationEfficiencyRow,
)
from app.services.circulation import call_db

router = APIRouter(prefix="/reports", tags=["Отчёты"])

POPULAR_BOOK_SORT = {
    "total_loans": "total_loans",
    "loans_last_90_days": "loans_last_90_days",
    "title": "title",
    "last_loan_at": "last_loan_at",
}


@router.get("/summary", response_model=ReportSummary, summary="Сводка по фонду и обслуживанию")
async def summary(_: StaffUser, session: SessionDep) -> ReportSummary:
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT
                    (SELECT count(*) FROM books)::integer AS books_total,
                    (SELECT count(*) FROM book_copies)::integer AS copies_total,
                    (SELECT count(*) FROM book_copies WHERE status = 'available')
                        ::integer AS copies_available,
                    (SELECT count(*) FROM book_copies WHERE status = 'loaned')
                        ::integer AS copies_loaned,
                    (SELECT count(*) FROM book_copies WHERE status = 'reserved')
                        ::integer AS copies_reserved,
                    (SELECT count(*) FROM book_copies WHERE status = 'written_off')
                        ::integer AS copies_written_off,
                    (SELECT count(*) FROM book_copies WHERE status = 'lost')
                        ::integer AS copies_lost,
                    (SELECT count(*) FROM loans WHERE status = 'active')
                        ::integer AS active_loans,
                    (SELECT count(*) FROM v_active_loan_details WHERE is_overdue)
                        ::integer AS overdue_loans,
                    (SELECT count(*) FROM readers WHERE status = 'active')
                        ::integer AS readers_active,
                    (SELECT count(*) FROM readers WHERE status = 'blocked')
                        ::integer AS readers_blocked,
                    (SELECT count(*) FROM reservations WHERE status = 'waiting')
                        ::integer AS reservations_waiting,
                    (SELECT count(*) FROM reservations WHERE status = 'ready')
                        ::integer AS reservations_ready,
                    (SELECT COALESCE(sum(amount), 0) FROM fines WHERE status = 'unpaid')
                        ::numeric(12, 2) AS unpaid_fines_total,
                    (SELECT count(*) FROM fines WHERE status = 'unpaid')
                        ::integer AS unpaid_fines_count
                """
                )
            )
        )
        .mappings()
        .one()
    )
    return ReportSummary.model_validate(dict(row))


@router.get("/fund", response_model=list[FundByCategoryRow], summary="Состояние фонда по категориям")
async def fund_by_category(
    _: StaffUser,
    session: SessionDep,
    category_id: int | None = Query(default=None, gt=0),
) -> list[FundByCategoryRow]:
    rows = (
        (
            await session.execute(
                text(
                    """
                WITH books_by_category AS (
                    SELECT category_id, count(*) AS books_count
                    FROM books
                    GROUP BY category_id
                ),
                copies_by_category AS (
                    SELECT
                        b.category_id,
                        count(bc.copy_id) AS copies_total,
                        count(*) FILTER (WHERE bc.status = 'available') AS copies_available,
                        count(*) FILTER (WHERE bc.status = 'loaned') AS copies_loaned,
                        count(*) FILTER (WHERE bc.status = 'reserved') AS copies_reserved,
                        count(*) FILTER (WHERE bc.status = 'written_off') AS copies_written_off,
                        count(*) FILTER (WHERE bc.status = 'lost') AS copies_lost
                    FROM books b
                    LEFT JOIN book_copies bc ON bc.book_id = b.book_id
                    GROUP BY b.category_id
                )
                SELECT
                    c.category_id,
                    c.name AS category_name,
                    COALESCE(bb.books_count, 0)::integer AS books_count,
                    COALESCE(cc.copies_total, 0)::integer AS copies_total,
                    COALESCE(cc.copies_available, 0)::integer AS copies_available,
                    COALESCE(cc.copies_loaned, 0)::integer AS copies_loaned,
                    COALESCE(cc.copies_reserved, 0)::integer AS copies_reserved,
                    COALESCE(cc.copies_written_off, 0)::integer AS copies_written_off,
                    COALESCE(cc.copies_lost, 0)::integer AS copies_lost,
                    CASE
                        WHEN COALESCE(cc.copies_total, 0) > 0
                            THEN round(cc.copies_available::numeric / cc.copies_total, 4)
                        ELSE 0
                    END AS available_share
                FROM categories c
                LEFT JOIN books_by_category bb ON bb.category_id = c.category_id
                LEFT JOIN copies_by_category cc ON cc.category_id = c.category_id
                WHERE (CAST(:category_id AS bigint) IS NULL
                       OR c.category_id = CAST(:category_id AS bigint))
                ORDER BY COALESCE(cc.copies_total, 0) DESC, c.name
                """
                ),
                {"category_id": category_id},
            )
        )
        .mappings()
        .all()
    )
    return [FundByCategoryRow.model_validate(dict(row)) for row in rows]


@router.get("/popular-books", response_model=Page[PopularBookRow], summary="Рейтинг книг")
async def popular_books(
    _: StaffUser,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=200),
    category_name: str | None = Query(default=None, max_length=100),
    sort: Literal["total_loans", "loans_last_90_days", "title", "last_loan_at"] = "total_loans",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[PopularBookRow]:
    where: list[str] = []
    params: dict[str, Any] = {}
    if q and q.strip():
        where.append("(title ILIKE :pattern OR authors ILIKE :pattern)")
        params["pattern"] = f"%{q.strip()}%"
    if category_name and category_name.strip():
        where.append("category_name = :category_name")
        params["category_name"] = category_name.strip()
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    order_sql = POPULAR_BOOK_SORT[sort]
    direction = "ASC" if order == "asc" else "DESC"
    total = await session.scalar(text(f"SELECT count(*) FROM mv_popular_books {where_sql}"), params) or 0
    rows = (
        (
            await session.execute(
                text(
                    f"""
                SELECT book_id, title, authors, category_name, publisher_name,
                       total_loans::integer AS total_loans,
                       loans_last_90_days::integer AS loans_last_90_days,
                       last_loan_at,
                       active_loans::integer AS active_loans
                FROM mv_popular_books
                {where_sql}
                ORDER BY {order_sql} {direction}, book_id ASC
                LIMIT :limit OFFSET :offset
                """
                ),
                {**params, "limit": page_size, "offset": (page - 1) * page_size},
            )
        )
        .mappings()
        .all()
    )
    items = [PopularBookRow.model_validate(dict(row)) for row in rows]
    return build_page(items, page, page_size, int(total))


@router.get(
    "/popular-authors",
    response_model=list[PopularAuthorRow],
    summary="Популярность авторов за период",
)
async def popular_authors(
    _: StaffUser,
    session: SessionDep,
    days: int = Query(default=90, ge=1, le=3650),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[PopularAuthorRow]:
    rows = (
        (
            await session.execute(
                text(
                    """
                WITH book_loans AS (
                    SELECT bc.book_id, count(*) AS loans_count
                    FROM loans l
                    JOIN book_copies bc ON bc.copy_id = l.copy_id
                    WHERE l.issued_at >= now() - make_interval(days => CAST(:days AS integer))
                      AND l.issued_at < now()
                    GROUP BY bc.book_id
                ),
                author_stats AS (
                    SELECT
                        ba.author_id,
                        count(DISTINCT ba.book_id) AS books_count,
                        COALESCE(sum(bl.loans_count), 0) AS loans_count
                    FROM book_authors ba
                    LEFT JOIN book_loans bl ON bl.book_id = ba.book_id
                    GROUP BY ba.author_id
                )
                SELECT
                    a.author_id,
                    concat_ws(' ', a.last_name, a.first_name, a.middle_name) AS author_name,
                    a.country,
                    s.books_count::integer AS books_count,
                    s.loans_count::integer AS loans_count
                FROM author_stats s
                JOIN authors a ON a.author_id = s.author_id
                ORDER BY s.loans_count DESC, s.books_count DESC, author_name
                LIMIT :limit
                """
                ),
                {"days": days, "limit": limit},
            )
        )
        .mappings()
        .all()
    )
    return [PopularAuthorRow.model_validate(dict(row)) for row in rows]


@router.get("/overdue", response_model=Page[OverdueLoanRow], summary="Просроченные выдачи")
async def overdue_loans(
    _: StaffUser,
    session: SessionDep,
    reader_category_id: int | None = Query(default=None, gt=0),
    min_days: int = Query(default=1, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[OverdueLoanRow]:
    where = "WHERE d.days_overdue >= :min_days"
    params: dict[str, Any] = {"min_days": min_days}
    if reader_category_id:
        where += " AND r.reader_category_id = :reader_category_id"
        params["reader_category_id"] = reader_category_id
    total = (
        await session.scalar(
            text(
                f"""
                SELECT count(*)
                FROM v_active_loan_details d
                JOIN readers r ON r.reader_id = d.reader_id
                {where}
                """
            ),
            params,
        )
        or 0
    )
    rows = (
        (
            await session.execute(
                text(
                    f"""
                SELECT
                    d.loan_id,
                    d.reader_id,
                    d.ticket_number,
                    d.reader_name,
                    d.book_id,
                    d.book_title,
                    d.barcode,
                    d.due_at,
                    d.days_overdue,
                    rc.daily_fine,
                    (d.days_overdue * rc.daily_fine)::numeric(10, 2) AS potential_fine
                FROM v_active_loan_details d
                JOIN readers r ON r.reader_id = d.reader_id
                JOIN reader_categories rc ON rc.reader_category_id = r.reader_category_id
                {where}
                ORDER BY d.days_overdue DESC, d.due_at, d.loan_id
                LIMIT :limit OFFSET :offset
                """
                ),
                {**params, "limit": page_size, "offset": (page - 1) * page_size},
            )
        )
        .mappings()
        .all()
    )
    items = [OverdueLoanRow.model_validate(dict(row)) for row in rows]
    return build_page(items, page, page_size, int(total))


@router.get("/debtors", response_model=Page[DebtorRow], summary="Читатели с неоплаченными штрафами")
async def debtors(
    _: StaffUser,
    session: SessionDep,
    only_over_limit: bool = Query(default=False, description="Только превысившие max_unpaid_fine"),
    reader_category_id: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[DebtorRow]:
    where = "WHERE unpaid_fines_total > 0"
    params: dict[str, Any] = {}
    if only_over_limit:
        where += " AND exceeds_unpaid_limit"
    if reader_category_id:
        where += " AND reader_category_id = :reader_category_id"
        params["reader_category_id"] = reader_category_id
    total = await session.scalar(text(f"SELECT count(*) FROM v_reader_debts {where}"), params) or 0
    rows = (
        (
            await session.execute(
                text(
                    f"""
                SELECT
                    reader_id,
                    ticket_number,
                    reader_name,
                    reader_status,
                    category_name,
                    active_loans,
                    overdue_loans,
                    unpaid_fines_total,
                    max_unpaid_fine,
                    exceeds_unpaid_limit,
                    has_unpaid_fines
                FROM v_reader_debts
                {where}
                ORDER BY unpaid_fines_total DESC, reader_id
                LIMIT :limit OFFSET :offset
                """
                ),
                {**params, "limit": page_size, "offset": (page - 1) * page_size},
            )
        )
        .mappings()
        .all()
    )
    items = [DebtorRow.model_validate(dict(row)) for row in rows]
    return build_page(items, page, page_size, int(total))


@router.get("/monthly", response_model=list[MonthlyStatsRow], summary="Помесячная динамика")
async def monthly_stats(
    _: StaffUser,
    session: SessionDep,
    months: int = Query(default=12, ge=1, le=120),
) -> list[MonthlyStatsRow]:
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT month, loans_issued, loans_returned, loans_lost,
                       fines_assessed_count, fines_assessed_amount, fines_closed_amount
                FROM (
                    SELECT month, loans_issued, loans_returned, loans_lost,
                           fines_assessed_count, fines_assessed_amount, fines_closed_amount
                    FROM mv_library_monthly_stats
                    ORDER BY month DESC
                    LIMIT :months
                ) recent
                ORDER BY month
                """
                ),
                {"months": months},
            )
        )
        .mappings()
        .all()
    )
    return [MonthlyStatsRow.model_validate(dict(row)) for row in rows]


@router.get(
    "/reservations",
    response_model=ReservationEfficiencyRow,
    summary="Эффективность бронирований",
)
async def reservation_efficiency(_: StaffUser, session: SessionDep) -> ReservationEfficiencyRow:
    row = (
        (
            await session.execute(
                text(
                    """
                WITH agg AS (
                    SELECT
                        count(*) AS total,
                        count(*) FILTER (WHERE status = 'waiting') AS waiting,
                        count(*) FILTER (WHERE status = 'ready') AS ready,
                        count(*) FILTER (WHERE status = 'fulfilled') AS fulfilled,
                        count(*) FILTER (WHERE status = 'cancelled') AS cancelled,
                        count(*) FILTER (WHERE status = 'expired') AS expired,
                        avg(EXTRACT(EPOCH FROM (ready_at - created_at)) / 3600.0)
                            FILTER (WHERE ready_at IS NOT NULL) AS avg_wait_hours_to_ready,
                        avg(EXTRACT(EPOCH FROM (closed_at - created_at)) / 3600.0)
                            FILTER (WHERE status = 'fulfilled' AND closed_at IS NOT NULL)
                            AS avg_wait_hours_to_fulfill
                    FROM reservations
                )
                SELECT
                    total::integer AS total,
                    waiting::integer AS waiting,
                    ready::integer AS ready,
                    fulfilled::integer AS fulfilled,
                    cancelled::integer AS cancelled,
                    expired::integer AS expired,
                    CASE
                        WHEN fulfilled + cancelled + expired > 0
                            THEN round(fulfilled::numeric / (fulfilled + cancelled + expired), 4)
                        ELSE 0
                    END AS conversion_rate,
                    round(COALESCE(avg_wait_hours_to_ready, 0)::numeric, 2)
                        AS avg_wait_hours_to_ready,
                    round(COALESCE(avg_wait_hours_to_fulfill, 0)::numeric, 2)
                        AS avg_wait_hours_to_fulfill
                FROM agg
                """
                )
            )
        )
        .mappings()
        .one()
    )
    return ReservationEfficiencyRow.model_validate(dict(row))


@router.post("/refresh", response_model=RefreshResult, summary="Обновить материализованные представления")
async def refresh(_: AdminUser, session: SessionDep) -> RefreshResult:
    refreshed_at = await call_db(session, "SELECT refresh_analytics()")
    return RefreshResult(refreshed_at=refreshed_at)
