from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.schemas.circulation import EMAIL_PATTERN
from app.schemas.common import InputModel, ReadModel

Role = Literal["reader", "librarian", "admin"]
AuditOperation = Literal["INSERT", "UPDATE", "DELETE"]


class EmployeeCreate(InputModel):
    personnel_number: str = Field(min_length=1, max_length=20)
    last_name: str = Field(min_length=1, max_length=100)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    email: str = Field(max_length=255, pattern=EMAIL_PATTERN)
    position: str = Field(min_length=1, max_length=100)
    hired_at: date | None = None
    dismissed_at: date | None = None


class EmployeeUpdate(InputModel):
    personnel_number: str | None = Field(default=None, min_length=1, max_length=20)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=255, pattern=EMAIL_PATTERN)
    position: str | None = Field(default=None, min_length=1, max_length=100)
    hired_at: date | None = None
    dismissed_at: date | None = None


class EmployeeRead(ReadModel):
    employee_id: int
    personnel_number: str
    last_name: str
    first_name: str
    middle_name: str | None
    email: str
    position: str
    hired_at: date
    dismissed_at: date | None
    created_at: datetime
    updated_at: datetime


class UserAccountCreate(InputModel):
    login: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    role: Role
    reader_id: int | None = Field(default=None, gt=0)
    employee_id: int | None = Field(default=None, gt=0)
    is_active: bool = True

    @model_validator(mode="after")
    def check_role_link(self) -> "UserAccountCreate":
        if self.role == "reader":
            if self.reader_id is None or self.employee_id is not None:
                raise ValueError("Для роли reader обязателен reader_id и запрещён employee_id")
        elif self.employee_id is None or self.reader_id is not None:
            raise ValueError("Для роли librarian/admin обязателен employee_id и запрещён reader_id")
        return self


class UserAccountUpdate(InputModel):
    login: str | None = Field(default=None, min_length=1, max_length=100)
    role: Role | None = None
    reader_id: int | None = Field(default=None, gt=0)
    employee_id: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class UserAccountRead(ReadModel):
    user_id: int
    login: str
    role: str
    reader_id: int | None
    employee_id: int | None
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class PasswordReset(InputModel):
    new_password: str = Field(min_length=8, max_length=128)


class PasswordChange(InputModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AuditLogRead(ReadModel):
    audit_id: int
    entity_name: str
    entity_id: int | None
    operation: str
    changed_at: datetime
    db_user: str
    app_user_id: int | None
    transaction_id: int
    old_data: dict[str, Any] | None
    new_data: dict[str, Any] | None


class AuditLogFilters(InputModel):
    entity_name: str | None = Field(default=None, max_length=100)
    entity_id: int | None = Field(default=None, gt=0)
    operation: AuditOperation | None = None
    changed_from: datetime | None = None
    changed_to: datetime | None = None
    app_user_id: int | None = Field(default=None, gt=0)
