import uuid
from typing import Any, cast

from sqlalchemy import Table, insert
from sqlalchemy.orm import Session

from app.models import AuditLog

_AUDIT_TABLE = cast("Table", AuditLog.__table__)


def write_audit(
    session: Session,
    *,
    action: str,
    outcome: str,
    tenant_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append one audit row. Never put passwords, tokens or emails in `details`.

    Tenant-scoped rows need the tenant context set first (RLS checks it). There is no
    RETURNING on purpose: the SELECT policy would reject tenant-less rows.
    """
    session.execute(
        insert(_AUDIT_TABLE).values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            request_id=request_id,
            details=details or {},
        )
    )
