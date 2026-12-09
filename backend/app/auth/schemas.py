import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models import Role

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]
TenantName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[str, Field(min_length=12, max_length=128)]
RefreshTokenValue = Annotated[str, Field(min_length=20, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterRequest(_Strict):
    email: Email
    password: Password
    tenant_name: TenantName


class RegisterResponse(BaseModel):
    user_id: uuid.UUID
    tenant_id: uuid.UUID


class LoginRequest(_Strict):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=128)]
    tenant_id: uuid.UUID | None = None


class RefreshRequest(_Strict):
    refresh_token: RefreshTokenValue


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    tenant_id: uuid.UUID


class MeResponse(BaseModel):
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: Role


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    role: Role
    is_active: bool


class RoleChangeRequest(_Strict):
    role: Role


class RoleChangeResponse(BaseModel):
    user_id: uuid.UUID
    role: Role
