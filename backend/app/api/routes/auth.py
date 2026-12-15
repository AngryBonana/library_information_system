from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import CurrentUserDep, SessionDep
from app.core.errors import ApiError
from app.core.passwords import verify_password
from app.core.security import create_access_token
from app.models.auth import UserAccount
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
