from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.auth import service
from app.auth.deps import TenantScope, get_tenant_scope
from app.auth.errors import (
    AuthenticationFailed,
    EmailAlreadyRegistered,
    TenantSelectionRequired,
    WeakPassword,
)
from app.auth.schemas import (
    LoginRequest,
    MeResponse,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
)
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.core.logging import current_request_id
from app.core.ratelimit import RateLimiter

router = APIRouter(prefix="/auth", tags=["auth"])

register_limit = RateLimiter("register", limit=5, window_seconds=60)
login_limit = RateLimiter("login", limit=10, window_seconds=60)
refresh_limit = RateLimiter("refresh", limit=30, window_seconds=60)

SessionDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=RegisterResponse,
    dependencies=[Depends(register_limit)],
)
def register(body: RegisterRequest, session: SessionDep) -> service.RegisteredAccount:
    try:
        return service.register(
            session,
            email=body.email,
            password=body.password,
            tenant_name=body.tenant_name,
            request_id=current_request_id(),
        )
    except EmailAlreadyRegistered:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered") from None
    except WeakPassword:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Weak password") from None


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(login_limit)])
def login(body: LoginRequest, session: SessionDep, settings: SettingsDep) -> service.TokenPair:
    try:
        return service.login(
            session,
            settings,
            email=body.email,
            password=body.password,
            tenant_id=body.tenant_id,
            request_id=current_request_id(),
        )
    except TenantSelectionRequired as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "tenant_selection_required",
                "tenants": [
                    {"tenant_id": str(c.tenant_id), "name": c.name, "role": c.role}
                    for c in exc.choices
                ],
            },
        ) from None
    except AuthenticationFailed:
        raise _unauthorized() from None


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(refresh_limit)])
def refresh(body: RefreshRequest, session: SessionDep, settings: SettingsDep) -> service.TokenPair:
    try:
        return service.refresh(
            session, settings, refresh_token=body.refresh_token, request_id=current_request_id()
        )
    except AuthenticationFailed:
        raise _unauthorized() from None


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(refresh_limit)]
)
def logout(body: RefreshRequest, session: SessionDep) -> Response:
    service.logout(session, refresh_token=body.refresh_token, request_id=current_request_id())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=MeResponse)
def me(scope: Annotated[TenantScope, Depends(get_tenant_scope)]) -> MeResponse:
    return MeResponse(user_id=scope.user_id, tenant_id=scope.tenant_id, role=scope.role)
