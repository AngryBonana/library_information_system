from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.security import decode_access_token
from app.db.session import get_session
from app.models.auth import UserAccount
from app.schemas.auth import CurrentUser

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT, полученный в POST /api/v1/auth/login (передаётся как Bearer-токен)",
)

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> CurrentUser:
    unauthorized_headers = {"WWW-Authenticate": "Bearer"}
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "not_authenticated", "Требуется аутентификация", headers=unauthorized_headers)

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise ApiError(
            401,
            "invalid_token",
            "Недействительный или истёкший токен",
            headers=unauthorized_headers,
        ) from exc

    user = await session.get(UserAccount, user_id)
    if user is None or not user.is_active:
        raise ApiError(
            401,
            "invalid_token",
            "Учётная запись не найдена или отключена",
            headers=unauthorized_headers,
        )

    # Автор изменений для триггеров аудита (действует до конца транзакции).
    await session.execute(select(func.set_config("app.user_id", str(user.user_id), True)))

    return CurrentUser(
        user_id=user.user_id,
        login=user.login,
        role=user.role,
        reader_id=user.reader_id,
        employee_id=user.employee_id,
    )


def require_roles(*roles: str) -> Callable:
    async def dependency(current_user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if current_user.role not in roles:
            raise ApiError(403, "forbidden", "Недостаточно прав для выполнения операции")
        return current_user

    return dependency


async def require_reader(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
) -> CurrentUser:
    if current_user.role != "reader" or current_user.reader_id is None:
        raise ApiError(403, "forbidden", "Раздел доступен только читателям библиотеки")
    return current_user


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
StaffUser = Annotated[CurrentUser, Depends(require_roles("librarian", "admin"))]
AdminUser = Annotated[CurrentUser, Depends(require_roles("admin"))]
ReaderUser = Annotated[CurrentUser, Depends(require_reader)]
