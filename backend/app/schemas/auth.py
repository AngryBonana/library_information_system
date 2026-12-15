from pydantic import BaseModel, Field

from app.schemas.common import InputModel


class LoginRequest(InputModel):
    login: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class CurrentUser(BaseModel):
    user_id: int
    login: str
    role: str
    reader_id: int | None = None
    employee_id: int | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: CurrentUser
