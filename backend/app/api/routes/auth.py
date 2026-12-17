from datetime import UTC, datetime

from fastapi import APIRouter, Response
from sqlalchemy import func, select, text

from app.api.deps import CurrentUserDep, SessionDep
from app.core.errors import ApiError
from app.core.passwords import hash_password, verify_password
from app.core.security import create_access_token
from app.models.auth import UserAccount
from app.schemas.admin import PasswordChange
from app.schemas.auth import CurrentUser, LoginRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["Аутентификация"])

_UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}


@router.post("/login", response_model=TokenResponse, summary="Вход по логину и паролю")
async def login(payload: LoginRequest, session: SessionDep) -> TokenResponse:
    user = await session.scalar(
        select(UserAccount).where(func.lower(UserAccount.login) == payload.login.strip().lower())
    )
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise ApiError(
            401,
            "invalid_credentials",
            "Неверный логин или пароль",
            headers=_UNAUTHORIZED_HEADERS,
        )

    user.last_login_at = datetime.now(UTC)
    await session.commit()

    current_user = CurrentUser(
        user_id=user.user_id,
        login=user.login,
        role=user.role,
        reader_id=user.reader_id,
        employee_id=user.employee_id,
    )
    token = create_access_token(user_id=user.user_id, role=user.role)
    return TokenResponse(access_token=token, user=current_user)


@router.get("/me", response_model=CurrentUser, summary="Текущий пользователь")
async def me(current_user: CurrentUserDep) -> CurrentUser:
    return current_user


@router.post("/password", status_code=204, summary="Сменить собственный пароль")
async def change_password(
    payload: PasswordChange, current_user: CurrentUserDep, session: SessionDep
) -> Response:
    account = await session.get(UserAccount, current_user.user_id)
    if account is None or not verify_password(payload.current_password, account.password_hash):
        raise ApiError(400, "invalid_current_password", "Неверный текущий пароль")
    new_hash = hash_password(payload.new_password)
    await session.execute(
        text("SELECT set_account_password(:user_id, :password_hash)"),
        {"user_id": current_user.user_id, "password_hash": new_hash},
    )
    await session.commit()
    return Response(status_code=204)
