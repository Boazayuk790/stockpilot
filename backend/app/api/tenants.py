import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text

from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.auth.schemas import MemberOut, RoleChangeRequest, RoleChangeResponse
from app.core.audit import write_audit
from app.core.logging import current_request_id
from app.models import Role
from app.tenancy.schemas import TenantSettings, TenantSettingsUpdate

router = APIRouter(prefix="/tenant", tags=["tenant"])


@router.get("/members", response_model=list[MemberOut])
def list_members(
    scope: Annotated[TenantScope, Depends(require_role(Role.MANAGER))],
) -> list[MemberOut]:
    # RLS already limits memberships to the current tenant; the WHERE is defense in depth.
    rows = scope.session.execute(
        text(
            """
            SELECT m.user_id, u.email, m.role, m.is_active
            FROM memberships m JOIN users u ON u.id = m.user_id
            WHERE m.tenant_id = :tenant ORDER BY u.email
            """
        ),
        {"tenant": scope.tenant_id},
    ).all()
    return [
        MemberOut(user_id=r.user_id, email=r.email, role=r.role, is_active=r.is_active)
        for r in rows
    ]


@router.patch("/members/{user_id}/role", response_model=RoleChangeResponse)
def change_role(
    user_id: uuid.UUID,
    body: RoleChangeRequest,
    scope: Annotated[TenantScope, Depends(require_role(Role.OWNER))],
) -> RoleChangeResponse:
    if user_id == scope.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot change your own role")
    updated = scope.session.execute(
        text(
            """
            UPDATE memberships SET role = :role
            WHERE user_id = :user AND tenant_id = :tenant AND is_active
            RETURNING user_id
            """
        ),
        {"role": body.role.value, "user": user_id, "tenant": scope.tenant_id},
    ).first()
    if updated is None:  # unknown, inactive, or another tenant's user (RLS hides it)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    write_audit(
        scope.session,
        action="membership.role_changed",
        outcome="success",
        tenant_id=scope.tenant_id,
        actor_user_id=scope.user_id,
        entity_type="membership",
        entity_id=str(user_id),
        request_id=current_request_id(),
        details={"new_role": body.role.value},
    )
    scope.session.commit()
    return RoleChangeResponse(user_id=user_id, role=body.role)


@router.get("/settings", response_model=TenantSettings)
def read_settings(
    scope: Annotated[TenantScope, Depends(get_tenant_scope)],
) -> TenantSettings:
    currency = scope.session.execute(
        text("SELECT currency FROM tenants WHERE id = :tenant"), {"tenant": scope.tenant_id}
    ).scalar_one()
    return TenantSettings(currency=currency)


@router.patch("/settings", response_model=TenantSettings)
def update_settings(
    body: TenantSettingsUpdate,
    scope: Annotated[TenantScope, Depends(require_role(Role.OWNER))],
) -> TenantSettings:
    previous = scope.session.execute(
        text("SELECT currency FROM tenants WHERE id = :tenant"), {"tenant": scope.tenant_id}
    ).scalar_one()
    scope.session.execute(
        text("UPDATE tenants SET currency = :currency WHERE id = :tenant"),
        {"currency": body.currency.value, "tenant": scope.tenant_id},
    )
    write_audit(
        scope.session,
        action="tenant.currency_changed",
        outcome="success",
        tenant_id=scope.tenant_id,
        actor_user_id=scope.user_id,
        entity_type="tenant",
        entity_id=str(scope.tenant_id),
        request_id=current_request_id(),
        details={"from": previous, "to": body.currency.value},
    )
    scope.session.commit()
    return TenantSettings(currency=body.currency.value)
