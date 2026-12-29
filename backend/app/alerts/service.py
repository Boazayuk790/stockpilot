import uuid
from dataclasses import dataclass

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
                   a.acknowledged_by_user_id, a.resolved_at,
                   a.kind, a.incoming, a.daily_forecast, a.lead_time_days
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
                   a.acknowledged_by_user_id, a.resolved_at,
                   a.kind, a.incoming, a.daily_forecast, a.lead_time_days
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


@dataclass(frozen=True)
class ScanResult:
    opened: int
    refreshed: int
    resolved: int


# The three statements below each inline the same low-stock CTE (the /stock/levels rule:
# tracked, active, on hand <= reorder point). Keep them identical; the scan tests catch drift.
def evaluate_alerts(session: Session, tenant_id: uuid.UUID) -> ScanResult:
    """Open, refresh and resolve low-stock alerts for one tenant.

    Runs under the caller's tenant context (RLS applies). Never commits.
    Safe to run concurrently: the partial unique index plus ON CONFLICT DO NOTHING
    prevent duplicate active alerts, and row locks give each change one owner.
    """
    params = {"t": tenant_id}
    resolved = session.execute(
        text(
            """
            WITH low AS (
                SELECT p.id AS product_id, p.reorder_point,
                       CAST(COALESCE(SUM(m.quantity), 0) AS integer) AS on_hand
                FROM products p
                LEFT JOIN stock_movements m
                  ON m.product_id = p.id AND m.tenant_id = p.tenant_id
                WHERE p.tenant_id = :t AND p.is_active AND p.reorder_point > 0
                GROUP BY p.id, p.reorder_point
                HAVING COALESCE(SUM(m.quantity), 0) <= p.reorder_point
            )            UPDATE alerts a SET status = 'resolved', resolved_at = now()
            WHERE a.tenant_id = :t AND a.status IN ('open', 'acknowledged')
              AND a.kind = 'low_stock'
              AND NOT EXISTS (SELECT 1 FROM low l WHERE l.product_id = a.product_id)
            RETURNING a.id
            """
        ),
        params,
    ).all()
    refreshed = session.execute(
        text(
            """
            WITH low AS (
                SELECT p.id AS product_id, p.reorder_point,
                       CAST(COALESCE(SUM(m.quantity), 0) AS integer) AS on_hand
                FROM products p
                LEFT JOIN stock_movements m
                  ON m.product_id = p.id AND m.tenant_id = p.tenant_id
                WHERE p.tenant_id = :t AND p.is_active AND p.reorder_point > 0
                GROUP BY p.id, p.reorder_point
                HAVING COALESCE(SUM(m.quantity), 0) <= p.reorder_point
            )            UPDATE alerts a SET on_hand = l.on_hand
            FROM low l
            WHERE a.tenant_id = :t AND a.product_id = l.product_id
              AND a.status IN ('open', 'acknowledged') AND a.on_hand <> l.on_hand
              AND a.kind = 'low_stock'
            RETURNING a.id
            """
        ),
        params,
    ).all()
    opened = session.execute(
        text(
            """
            WITH low AS (
                SELECT p.id AS product_id, p.reorder_point,
                       CAST(COALESCE(SUM(m.quantity), 0) AS integer) AS on_hand
                FROM products p
                LEFT JOIN stock_movements m
                  ON m.product_id = p.id AND m.tenant_id = p.tenant_id
                WHERE p.tenant_id = :t AND p.is_active AND p.reorder_point > 0
                GROUP BY p.id, p.reorder_point
                HAVING COALESCE(SUM(m.quantity), 0) <= p.reorder_point
            )            INSERT INTO alerts (tenant_id, product_id, status, on_hand, reorder_point)
            SELECT :t, l.product_id, 'open', l.on_hand, l.reorder_point FROM low l
            ON CONFLICT DO NOTHING
            RETURNING id
            """
        ),
        params,
    ).all()
    result = ScanResult(opened=len(opened), refreshed=len(refreshed), resolved=len(resolved))
    if result.opened or result.resolved:
        write_audit(
            session,
            action="alerts.scanned",
            outcome="success",
            tenant_id=tenant_id,
            actor_user_id=None,
            entity_type="tenant",
            entity_id=str(tenant_id),
            request_id=None,
            details={
                "opened": result.opened,
                "refreshed": result.refreshed,
                "resolved": result.resolved,
            },
        )
    return result
