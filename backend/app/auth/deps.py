import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.config import Settings, get_settings
from app.core.db import get_db, set_db_context
from app.core.logging import current_request_id
from app.core.security import InvalidTokenError, decode_access_token
from app.models import Role

_bearer = HTTPBearer(auto_error=False)
_RANK = {Role.VIEWER: 0, Role.STAFF: 1, Role.MANAGER: 2, Role.OWNER: 3}


@dataclass(frozen=True)
class TenantScope:
    """A session whose transaction already carries a validated user and tenant context.

    Read-only endpoints just return. Write endpoints must call session.commit() themselves.
    """

    session: Session
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: Role


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_tenant_scope(
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> TenantScope:
    """Membership validation: is this user currently active in this tenant?"""
    if creds is None:
        raise _unauthorized()
    try:
        claims = decode_access_token(creds.credentials, settings)
    except InvalidTokenError:
        raise _unauthorized() from None

    # Stage 1: user context only. The token's tenant is checked against real rows.
    set_db_context(session, user_id=claims.user_id)
    role = session.execute(
        text(
            """
            SELECT m.role FROM users u
            JOIN memberships m ON m.user_id = u.id
            JOIN tenants t ON t.id = m.tenant_id
            WHERE u.id = :user AND m.tenant_id = :tenant
              AND u.is_active AND m.is_active AND t.is_active
            """
        ),
        {"user": claims.user_id, "tenant": claims.tenant_id},
    ).scalar_one_or_none()
    if role is None:
        raise _unauthorized()

    # Stage 2: the tenant is validated, so it may now become the RLS context.
    set_db_context(session, tenant_id=claims.tenant_id)
    return TenantScope(session, claims.user_id, claims.tenant_id, Role(role))


def require_role(minimum: Role) -> Callable[[TenantScope], TenantScope]:
    """Authorization: does this member's role meet the minimum? Role comes from the DB."""

    def dependency(scope: Annotated[TenantScope, Depends(get_tenant_scope)]) -> TenantScope:
        if _RANK[scope.role] < _RANK[minimum]:
            scope.session.rollback()  # release the connection, then reuse the session
            with scope.session.begin():
                set_db_context(scope.session, tenant_id=scope.tenant_id, user_id=scope.user_id)
                write_audit(
                    scope.session,
                    action="authz.denied",
                    outcome="failure",
                    tenant_id=scope.tenant_id,
                    actor_user_id=scope.user_id,
                    request_id=current_request_id(),
                    details={"required_role": minimum.value, "actual_role": scope.role.value},
                )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return scope

    return dependency
