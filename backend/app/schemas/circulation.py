from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import InputModel, ReadModel

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
PHONE_PATTERN = r"^[0-9+() -]{5,20}$"

ReaderStatus = Literal["active", "blocked", "archived"]
LoanStatus = Literal["active", "returned", "lost"]
ReservationStatus = Literal["waiting", "ready", "fulfilled", "cancelled", "expired"]
FineStatus = Literal["unpaid", "paid", "waived"]


class ReaderCategoryRead(ReadModel):
    reader_category_id: int
    name: str
    max_active_loans: int
    loan_days: int
    daily_fine: Decimal
    max_unpaid_fine: Decimal


class ReaderCreate(InputModel):
    ticket_number: str = Field(min_length=1, max_length=20)
    last_name: str = Field(min_length=1, max_length=100)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    email: str = Field(max_length=255, pattern=EMAIL_PATTERN)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    birth_date: date | None = Field(default=None, ge=date(1900, 1, 1))
    reader_category_id: int = Field(gt=0)


class ReaderUpdate(InputModel):
    ticket_number: str | None = Field(default=None, min_length=1, max_length=20)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=255, pattern=EMAIL_PATTERN)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    birth_date: date | None = Field(default=None, ge=date(1900, 1, 1))
    reader_category_id: int | None = Field(default=None, gt=0)
    # Архивирование выполняется отдельно: DELETE /readers/{id}.
    status: Literal["active", "blocked"] | None = None
    block_reason: str | None = Field(default=None, max_length=500)


class ReaderRead(ReadModel):
    reader_id: int
    ticket_number: str
    last_name: str
    first_name: str
    middle_name: str | None
    email: str
    phone: str | None
    birth_date: date | None
    reader_category_id: int
    registered_at: date
    status: str
    block_reason: str | None


class ReaderCard(ReaderRead):
    active_loans: int
    unpaid_fines: Decimal


class LoanCreate(InputModel):
    copy_id: int | None = Field(default=None, gt=0)
    barcode: str | None = Field(default=None, min_length=1, max_length=50)
    reader_id: int | None = Field(default=None, gt=0)
    ticket_number: str | None = Field(default=None, min_length=1, max_length=20)
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def exactly_one_reference(self) -> "LoanCreate":
        if (self.copy_id is None) == (self.barcode is None):
            raise ValueError("Укажите copy_id или barcode")
        if (self.reader_id is None) == (self.ticket_number is None):
            raise ValueError("Укажите reader_id или ticket_number")
        return self


class LoanReturnCreate(InputModel):
    condition: Literal["good", "worn", "damaged"] = "good"
    comment: str | None = Field(default=None, max_length=1000)
    damage_fine: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)

    @model_validator(mode="after")
    def damage_fine_only_for_damaged(self) -> "LoanReturnCreate":
        if self.damage_fine is not None and self.condition != "damaged":
            raise ValueError("damage_fine допустим только для состояния damaged")
        return self


class LoanRead(ReadModel):
    loan_id: int
    copy_id: int
    barcode: str
    book_title: str
    reader_id: int
    reader_name: str
    ticket_number: str
    issued_at: datetime
    due_at: datetime
    status: str
    renewed_count: int
    notes: str | None
    is_overdue: bool
    returned_at: datetime | None
    return_condition: str | None
    fines_total: Decimal


class ReservationCreate(InputModel):
    reader_id: int = Field(gt=0)
    book_id: int = Field(gt=0)


class ReservationRead(ReadModel):
    reservation_id: int
    reader_id: int
    reader_name: str
    book_id: int
    book_title: str
    status: str
    created_at: datetime
    ready_at: datetime | None
    expires_at: datetime | None
    closed_at: datetime | None
    ready_copy_id: int | None
    fulfilled_loan_id: int | None


class FineRead(ReadModel):
    fine_id: int
    reader_id: int
    reader_name: str
    loan_id: int | None
    fine_type: str
    amount: Decimal
    reason: str
    status: str
    assessed_at: datetime
    closed_at: datetime | None


class ExpireResult(ReadModel):
    expired: int
