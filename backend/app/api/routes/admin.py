from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Query, Response
from sqlalchemy import delete, func, or_, select, text

from app.api.deps import AdminUser, SessionDep
from app.core.errors import ApiError
from app.core.passwords import hash_password
from app.models.auth import UserAccount
from app.models.circulation import Employee, Reader
from app.schemas.admin import (
    AuditLogRead,
    AuditOperation,
    EmployeeCreate,
    EmployeeRead,
    EmployeeUpdate,
    PasswordReset,
    Role,
    UserAccountCreate,
    UserAccountRead,
    UserAccountUpdate,
)
from app.schemas.common import Page, build_page
from app.services.catalog import ensure_not_null_on_update, get_or_404, ilike_ci, like_pattern
from app.services.circulation import call_db

router = APIRouter(prefix="/admin", tags=["Администрирование"])

EMPLOYEE_NAME = func.concat_ws(" ", Employee.last_name, Employee.first_name, Employee.middle_name)

EMPLOYEE_SORT = {
    "employee_id": Employee.employee_id,
    "last_name": Employee.last_name,
    "personnel_number": Employee.personnel_number,
    "hired_at": Employee.hired_at,
    "position": Employee.position,
}
ACCOUNT_SORT = {
    "user_id": UserAccount.user_id,
    "login": UserAccount.login,
    "role": UserAccount.role,
    "created_at": UserAccount.created_at,
    "last_login_at": UserAccount.last_login_at,
}
OPERATIONS = ("INSERT", "UPDATE", "DELETE")


def _validation(message: str, field: str) -> ApiError:
    return ApiError(422, "validation_error", message, details={"field": field})


def _check_schedule(hired_at: date, dismissed_at: date | None) -> None:
    if dismissed_at is not None and dismissed_at < hired_at:
        raise _validation("Дата увольнения не может быть раньше даты приёма", "dismissed_at")


def _check_role_link(role: str, reader_id: int | None, employee_id: int | None) -> None:
    if role == "reader":
        if reader_id is None or employee_id is not None:
            raise _validation("Для роли reader обязателен reader_id и запрещён employee_id", "role")
    elif employee_id is None or reader_id is not None:
        raise _validation("Для роли librarian/admin обязателен employee_id и запрещён reader_id", "role")


async def _check_account_references(
    session: SessionDep, role: str, reader_id: int | None, employee_id: int | None
) -> None:
    if role == "reader":
        if await session.get(Reader, reader_id) is None:
            raise ApiError(
                422,
                "reference_not_found",
                "Читатель не найден",
                details={"field": "reader_id"},
            )
    elif await session.get(Employee, employee_id) is None:
        raise ApiError(
            422,
            "reference_not_found",
            "Сотрудник не найден",
            details={"field": "employee_id"},
        )


async def _check_login_unique(session: SessionDep, login: str, exclude_user_id: int | None = None) -> None:
    stmt = select(UserAccount.user_id).where(func.lower(UserAccount.login) == login.lower())
    if exclude_user_id is not None:
        stmt = stmt.where(UserAccount.user_id != exclude_user_id)
    if await session.scalar(stmt) is not None:
        raise ApiError(409, "conflict", "Логин уже используется", details={"field": "login"})


def _account_read(account: UserAccount) -> UserAccountRead:
    return UserAccountRead.model_validate(account)


# ---------------------------------------------------------------------------
# Сотрудники
# ---------------------------------------------------------------------------


@router.get("/employees", response_model=Page[EmployeeRead], summary="Список сотрудников")
async def list_employees(
    _: AdminUser,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=200),
    dismissed: bool | None = Query(default=None, description="true — уволенные, false — работающие"),
    sort: Literal["employee_id", "last_name", "personnel_number", "hired_at", "position"] = ("last_name"),
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[EmployeeRead]:
    filters = []
    if dismissed is not None:
        filters.append(Employee.dismissed_at.is_not(None) if dismissed else Employee.dismissed_at.is_(None))
    if q and q.strip():
        pattern = like_pattern(q)
        filters.append(
            or_(
                ilike_ci(EMPLOYEE_NAME, pattern),
                ilike_ci(Employee.personnel_number, pattern),
                ilike_ci(Employee.email, pattern),
                ilike_ci(Employee.position, pattern),
            )
        )
    total = await session.scalar(select(func.count(Employee.employee_id)).where(*filters)) or 0
    column = EMPLOYEE_SORT[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "employee_id" else [ordering, Employee.employee_id.asc()]
    employees = (
        await session.scalars(
            select(Employee)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return build_page([EmployeeRead.model_validate(item) for item in employees], page, page_size, total)


@router.post("/employees", response_model=EmployeeRead, status_code=201, summary="Создать сотрудника")
async def create_employee(payload: EmployeeCreate, _: AdminUser, session: SessionDep) -> Employee:
    hired_at = payload.hired_at or date.today()
    _check_schedule(hired_at, payload.dismissed_at)
    employee = Employee(
        personnel_number=payload.personnel_number,
        last_name=payload.last_name,
        first_name=payload.first_name,
        middle_name=payload.middle_name,
        email=payload.email,
        position=payload.position,
        hired_at=hired_at,
        dismissed_at=payload.dismissed_at,
    )
    session.add(employee)
    await session.flush()
    await session.refresh(employee)
    await session.commit()
    return employee


@router.get("/employees/{employee_id}", response_model=EmployeeRead, summary="Сотрудник по ID")
async def get_employee(employee_id: int, _: AdminUser, session: SessionDep) -> Employee:
    return await get_or_404(session, Employee, employee_id, "Сотрудник не найден")


@router.patch("/employees/{employee_id}", response_model=EmployeeRead, summary="Изменить сотрудника")
async def update_employee(
    employee_id: int, payload: EmployeeUpdate, _: AdminUser, session: SessionDep
) -> Employee:
    employee = await get_or_404(session, Employee, employee_id, "Сотрудник не найден")
    ensure_not_null_on_update(
        payload,
        ("personnel_number", "last_name", "first_name", "email", "position", "hired_at"),
    )
    data = payload.model_dump(exclude_unset=True)
    hired_at = data.get("hired_at", employee.hired_at)
    dismissed_at = data.get("dismissed_at", employee.dismissed_at)
    _check_schedule(hired_at, dismissed_at)
    for field, value in data.items():
        setattr(employee, field, value)
    employee.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(employee)
    return employee


@router.delete("/employees/{employee_id}", status_code=204, summary="Удалить сотрудника")
async def delete_employee(employee_id: int, _: AdminUser, session: SessionDep) -> Response:
    await get_or_404(session, Employee, employee_id, "Сотрудник не найден")
    await session.execute(delete(Employee).where(Employee.employee_id == employee_id))
    await session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Учётные записи
# ---------------------------------------------------------------------------


@router.get("/accounts", response_model=Page[UserAccountRead], summary="Список учётных записей")
async def list_accounts(
    _: AdminUser,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=100, description="Поиск по логину"),
    role: Role | None = None,
    is_active: bool | None = None,
    reader_id: int | None = Query(default=None, gt=0),
    employee_id: int | None = Query(default=None, gt=0),
    sort: Literal["user_id", "login", "role", "created_at", "last_login_at"] = "user_id",
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[UserAccountRead]:
    filters = []
    if role is not None:
        filters.append(UserAccount.role == role)
    if is_active is not None:
        filters.append(UserAccount.is_active.is_(is_active))
    if reader_id is not None:
        filters.append(UserAccount.reader_id == reader_id)
    if employee_id is not None:
        filters.append(UserAccount.employee_id == employee_id)
    if q and q.strip():
        filters.append(ilike_ci(UserAccount.login, like_pattern(q)))
    total = await session.scalar(select(func.count(UserAccount.user_id)).where(*filters)) or 0
    column = ACCOUNT_SORT[sort]
    ordering = column.asc() if order == "asc" else column.desc()
    order_by = [ordering] if sort == "user_id" else [ordering, UserAccount.user_id.asc()]
    accounts = (
        await session.scalars(
            select(UserAccount)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return build_page([_account_read(a) for a in accounts], page, page_size, total)


@router.post("/accounts", response_model=UserAccountRead, status_code=201, summary="Создать учётную запись")
async def create_account(payload: UserAccountCreate, _: AdminUser, session: SessionDep) -> UserAccountRead:
    _check_role_link(payload.role, payload.reader_id, payload.employee_id)
    await _check_account_references(session, payload.role, payload.reader_id, payload.employee_id)
    await _check_login_unique(session, payload.login)
    account = UserAccount(
        login=payload.login,
        password_hash=hash_password(payload.password),
        role=payload.role,
        reader_id=payload.reader_id,
        employee_id=payload.employee_id,
        is_active=payload.is_active,
    )
    session.add(account)
    await session.flush()
    await session.refresh(account)
    await session.commit()
    return _account_read(account)


@router.get("/accounts/{user_id}", response_model=UserAccountRead, summary="Учётная запись по ID")
async def get_account(user_id: int, _: AdminUser, session: SessionDep) -> UserAccountRead:
    account = await get_or_404(session, UserAccount, user_id, "Учётная запись не найдена")
    return _account_read(account)


@router.patch("/accounts/{user_id}", response_model=UserAccountRead, summary="Изменить учётную запись")
async def update_account(
    user_id: int, payload: UserAccountUpdate, current_user: AdminUser, session: SessionDep
) -> UserAccountRead:
    account = await get_or_404(session, UserAccount, user_id, "Учётная запись не найдена")
    data = payload.model_dump(exclude_unset=True)
    for required in ("login", "role", "is_active"):
        if required in data and data[required] is None:
            raise _validation(f"Поле {required} не может быть null", required)

    new_role = data.get("role", account.role)
    new_reader_id = data.get("reader_id", account.reader_id)
    new_employee_id = data.get("employee_id", account.employee_id)
    _check_role_link(new_role, new_reader_id, new_employee_id)
    await _check_account_references(session, new_role, new_reader_id, new_employee_id)

    if "login" in data:
        await _check_login_unique(session, data["login"], exclude_user_id=account.user_id)
    if account.user_id == current_user.user_id:
        if data.get("is_active") is False:
            raise ApiError(409, "cannot_deactivate_self", "Нельзя отключить собственную учётную запись")
        if new_role != account.role:
            raise ApiError(409, "cannot_change_own_role", "Нельзя изменить роль собственной учётной записи")

    for field, value in data.items():
        setattr(account, field, value)
    await session.commit()
    await session.refresh(account)
    return _account_read(account)


@router.post(
    "/accounts/{user_id}/reset-password",
    status_code=204,
    summary="Сбросить пароль учётной записи",
)
async def reset_password(user_id: int, payload: PasswordReset, _: AdminUser, session: SessionDep) -> Response:
    await get_or_404(session, UserAccount, user_id, "Учётная запись не найдена")
    password_hash = hash_password(payload.new_password)
    await call_db(
        session,
        "SELECT set_account_password(:user_id, :password_hash)",
        user_id=user_id,
        password_hash=password_hash,
    )
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Журнал аудита (чтение через SECURITY DEFINER функции; прямых прав на audit_log нет)
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=Page[AuditLogRead], summary="Журнал аудита")
async def list_audit(
    _: AdminUser,
    session: SessionDep,
    entity_name: str | None = Query(default=None, max_length=100),
    entity_id: int | None = Query(default=None, gt=0),
    operation: AuditOperation | None = None,
    changed_from: datetime | None = None,
    changed_to: datetime | None = None,
    app_user_id: int | None = Query(default=None, gt=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[AuditLogRead]:
    if changed_from and changed_to and changed_from > changed_to:
        raise _validation("changed_from не может быть позже changed_to", "changed_from")
    params: dict[str, Any] = {
        "entity_name": entity_name.strip() if entity_name else None,
        "entity_id": entity_id,
        "operation": operation,
        "changed_from": changed_from,
        "changed_to": changed_to,
        "app_user_id": app_user_id,
    }
    total = (
        await session.scalar(
            text(
                "SELECT count_audit_log("
                "CAST(:entity_name AS text), CAST(:entity_id AS bigint), CAST(:operation AS text), "
                "CAST(:changed_from AS timestamptz), CAST(:changed_to AS timestamptz), "
                "CAST(:app_user_id AS bigint))"
            ),
            params,
        )
        or 0
    )
    rows = (
        await session.execute(
            text(
                "SELECT * FROM get_audit_log("
                "CAST(:entity_name AS text), CAST(:entity_id AS bigint), CAST(:operation AS text), "
                "CAST(:changed_from AS timestamptz), CAST(:changed_to AS timestamptz), "
                "CAST(:app_user_id AS bigint), CAST(:limit AS integer), CAST(:offset AS integer))"
            ),
            {**params, "limit": page_size, "offset": (page - 1) * page_size},
        )
    ).mappings()
    items = [AuditLogRead.model_validate(dict(row)) for row in rows.all()]
    return build_page(items, page, page_size, total)
