from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from app.schemas.common import InputModel, ReadModel


class ReportSummary(ReadModel):
    books_total: int
    copies_total: int
    copies_available: int
    copies_loaned: int
    copies_reserved: int
    copies_written_off: int
    copies_lost: int
    active_loans: int
    overdue_loans: int
    readers_active: int
    readers_blocked: int
    reservations_waiting: int
    reservations_ready: int
    unpaid_fines_total: Decimal
    unpaid_fines_count: int


class FundByCategoryRow(ReadModel):
    category_id: int
    category_name: str
    books_count: int
    copies_total: int
    copies_available: int
    copies_loaned: int
    copies_reserved: int
    copies_written_off: int
    copies_lost: int
    available_share: Decimal


class PopularBookRow(ReadModel):
    book_id: int
    title: str
    authors: str
    category_name: str
    publisher_name: str
    total_loans: int
    loans_last_90_days: int
    last_loan_at: datetime | None
    active_loans: int


class PopularAuthorRow(ReadModel):
    author_id: int
    author_name: str
    country: str | None
    books_count: int
    loans_count: int


class OverdueLoanRow(ReadModel):
    loan_id: int
    reader_id: int
    ticket_number: str
    reader_name: str
    book_id: int
    book_title: str
    barcode: str
    due_at: datetime
    days_overdue: int
    daily_fine: Decimal
    potential_fine: Decimal


class DebtorRow(ReadModel):
    reader_id: int
    ticket_number: str
    reader_name: str
    reader_status: str
    category_name: str
    active_loans: int
    overdue_loans: int
    unpaid_fines_total: Decimal
    max_unpaid_fine: Decimal
    exceeds_unpaid_limit: bool
    has_unpaid_fines: bool


class MonthlyStatsRow(ReadModel):
    month: date
    loans_issued: int
    loans_returned: int
    loans_lost: int
    fines_assessed_count: int
    fines_assessed_amount: Decimal
    fines_closed_amount: Decimal


class ReservationEfficiencyRow(ReadModel):
    total: int
    waiting: int
    ready: int
    fulfilled: int
    cancelled: int
    expired: int
    conversion_rate: Decimal
    avg_wait_hours_to_ready: Decimal
    avg_wait_hours_to_fulfill: Decimal


class RefreshResult(ReadModel):
    refreshed_at: datetime


class CabinetProfile(ReadModel):
    reader_id: int
    ticket_number: str
    last_name: str
    first_name: str
    middle_name: str | None
    email: str
    phone: str | None
    birth_date: date | None
    registered_at: date
    status: str
    block_reason: str | None
    reader_category_id: int
    category_name: str
    max_active_loans: int
    loan_days: int
    daily_fine: Decimal
    max_unpaid_fine: Decimal
    active_loans: int
    overdue_loans: int
    unpaid_fines_total: Decimal


class CabinetReservationCreate(InputModel):
    book_id: int = Field(gt=0)
