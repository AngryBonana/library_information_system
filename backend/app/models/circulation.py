"""ORM-модели обслуживания. Ограничения и внешние ключи заданы в БД."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Identity, Numeric, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

TZ = DateTime(timezone=True)


class Employee(Base):
    __tablename__ = "employees"

    employee_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    personnel_number: Mapped[str] = mapped_column(String(20))
    last_name: Mapped[str] = mapped_column(String(100))
    first_name: Mapped[str] = mapped_column(String(100))
    middle_name: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255))
    position: Mapped[str] = mapped_column(String(100))
    hired_at: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    dismissed_at: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ReaderCategory(Base):
    __tablename__ = "reader_categories"

    reader_category_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    max_active_loans: Mapped[int] = mapped_column(SmallInteger)
    loan_days: Mapped[int] = mapped_column(SmallInteger)
    daily_fine: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    max_unpaid_fine: Mapped[Decimal] = mapped_column(Numeric(10, 2))


class Reader(Base):
    __tablename__ = "readers"

    reader_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    ticket_number: Mapped[str] = mapped_column(String(20))
    last_name: Mapped[str] = mapped_column(String(100))
    first_name: Mapped[str] = mapped_column(String(100))
    middle_name: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(20))
    birth_date: Mapped[date | None] = mapped_column(Date)
    reader_category_id: Mapped[int] = mapped_column(BigInteger)
    registered_at: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    block_reason: Mapped[str | None] = mapped_column(Text)


class Loan(Base):
    __tablename__ = "loans"

    loan_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    copy_id: Mapped[int] = mapped_column(BigInteger)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    issued_at: Mapped[datetime] = mapped_column(TZ)
    due_at: Mapped[datetime] = mapped_column(TZ)
    status: Mapped[str] = mapped_column(String(10))
    notes: Mapped[str | None] = mapped_column(Text)
    renewed_count: Mapped[int] = mapped_column(SmallInteger)


class LoanReturn(Base):
    __tablename__ = "loan_returns"

    loan_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    returned_at: Mapped[datetime] = mapped_column(TZ)
    return_condition: Mapped[str] = mapped_column(String(20))


class Reservation(Base):
    __tablename__ = "reservations"

    reservation_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    book_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(TZ)
    ready_at: Mapped[datetime | None] = mapped_column(TZ)
    expires_at: Mapped[datetime | None] = mapped_column(TZ)
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
    ready_copy_id: Mapped[int | None] = mapped_column(BigInteger)
    fulfilled_loan_id: Mapped[int | None] = mapped_column(BigInteger)


class Fine(Base):
    __tablename__ = "fines"

    fine_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    reader_id: Mapped[int] = mapped_column(BigInteger)
    loan_id: Mapped[int | None] = mapped_column(BigInteger)
    fine_type: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    assessed_at: Mapped[datetime] = mapped_column(TZ)
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
