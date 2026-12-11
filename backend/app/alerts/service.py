import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.alerts.schemas import AlertOut, AlertPage
from app.core.audit import write_audit


class AlertError(Exception):
    pass


class AlertNotFound(AlertError):
    pass


class AlertNotOpen(AlertError):
    pass


def get_alert(session: Session, tenant_id: uuid.UUID, alert_id: uuid.UUID) -> AlertOut:
    row = session.execute(
        text(
            """
            SELECT a.id, a.product_id, p.sku, p.name AS product_name, a.status, a.on_hand,
                   a.reorder_point, a.opened_at, a.acknowledged_at,
                   a.acknowledged_by_user_id, a.resolved_at
            FROM alerts a
            JOIN products p ON p.id = a.product_id AND p.tenant_id = a.tenant_id
            WHERE a.id = :id AND a.tenant_id = :t
            """
        ),
        {"id": alert_id, "t": tenant_id},
    ).one_or_none()
    if row is None:
        raise AlertNotFound
    return AlertOut.model_validate(row._mapping)


def list_alerts(
    session: Session, *, tenant_id: uuid.UUID, status: str | None, limit: int, offset: int
) -> AlertPage:
    """No status filter means the active alerts: open and acknowledged."""
    params = {"t": tenant_id, "status": status}
    total = session.execute(
        text(
            """
            SELECT count(*) FROM alerts a
            WHERE a.tenant_id = :t
              AND ((CAST(:status AS text) IS NULL AND a.status IN ('open', 'acknowledged'))
                   OR a.status = CAST(:status AS text))
            """
        ),
        params,
    ).scalar_one()
    rows = session.execute(
        text(
            """
            SELECT a.id, a.product_id, p.sku, p.name AS product_name, a.status, a.on_hand,
                   a.reorder_point, a.opened_at, a.acknowledged_at,
                   a.acknowledged_by_user_id, a.resolved_at
            FROM alerts a
            JOIN products p ON p.id = a.product_id AND p.tenant_id = a.tenant_id
            WHERE a.tenant_id = :t
              AND ((CAST(:status AS text) IS NULL AND a.status IN ('open', 'acknowledged'))
                   OR a.status = CAST(:status AS text))
            ORDER BY a.opened_at DESC, a.id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return AlertPage(
        items=[AlertOut.model_validate(r._mapping) for r in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def acknowledge_alert(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    alert_id: uuid.UUID,
    request_id: str | None = None,
) -> AlertOut:
    """open -> acknowledged. The row lock gives concurrent callers exactly one winner."""
    row = session.execute(
        text("SELECT status, product_id FROM alerts WHERE id = :id AND tenant_id = :t FOR UPDATE"),
        {"id": alert_id, "t": tenant_id},
    ).one_or_none()
    if row is None:
        raise AlertNotFound
    if row.status != "open":
        raise AlertNotOpen
    session.execute(
        text(
            "UPDATE alerts SET status = 'acknowledged', acknowledged_at = now(), "
            "acknowledged_by_user_id = :a WHERE id = :id AND tenant_id = :t"
        ),
        {"a": actor_id, "id": alert_id, "t": tenant_id},
    )
    write_audit(
        session,
        action="alert.acknowledged",
        outcome="success",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="alert",
        entity_id=str(alert_id),
        request_id=request_id,
        details={"product_id": str(row.product_id)},
    )
    return get_alert(session, tenant_id, alert_id)
