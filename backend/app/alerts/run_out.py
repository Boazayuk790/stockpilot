"""Run-out warning of decision 0012: will stock and incoming last through the lead time?"""

import uuid
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.alerts.service import ScanResult
from app.core.audit import write_audit
from app.forecasting.reorder_inputs import reorder_inputs
from app.forecasting.service import daily_demand, ma28

_PAGE = 500


def _at_risk(session: Session, tenant_id: uuid.UUID, today: date) -> list[dict[str, object]]:
    demand = daily_demand(session, tenant_id, today)
    rows: list[dict[str, object]] = []
    offset = 0
    while True:
        items, total = reorder_inputs(session, tenant_id, limit=_PAGE, offset=offset)
        for item in items:
            forecast = ma28(demand.get(item.product_id, []))
            lead = item.lead_time_days  # None also when there is no active supplier
            if not forecast or lead is None:
                continue
            if round(item.on_hand + item.incoming - forecast * lead, 9) <= 0:
                rows.append(
                    {
                        "t": tenant_id,
                        "p": item.product_id,
                        "on_hand": item.on_hand,
                        "incoming": item.incoming,
                        "forecast": forecast,
                        "lead": lead,
                    }
                )
        offset += _PAGE
        if offset >= total:
            return rows


_RESOLVE = text(
    """
    UPDATE alerts SET status = 'resolved', resolved_at = now()
    WHERE tenant_id = :t AND kind = 'run_out_risk' AND status IN ('open', 'acknowledged')
      AND product_id <> ALL(CAST(:ids AS uuid[]))
    RETURNING id
    """
)
_REFRESH = text(
    """
    UPDATE alerts SET on_hand = :on_hand, incoming = :incoming,
           daily_forecast = :forecast, lead_time_days = :lead
    WHERE tenant_id = :t AND product_id = :p AND kind = 'run_out_risk'
      AND status IN ('open', 'acknowledged')
      AND (on_hand, incoming, daily_forecast, lead_time_days)
          IS DISTINCT FROM (:on_hand, :incoming, :forecast, :lead)
    RETURNING id
    """
)
_OPEN = text(
    """
    INSERT INTO alerts
        (tenant_id, product_id, kind, on_hand, incoming, daily_forecast, lead_time_days)
    VALUES (:t, :p, 'run_out_risk', :on_hand, :incoming, :forecast, :lead)
    ON CONFLICT DO NOTHING
    RETURNING id
    """
)


def evaluate_run_out(session: Session, tenant_id: uuid.UUID, today: date) -> ScanResult:
    """Open, refresh and resolve run-out warnings for one tenant. Never commits."""
    rows = _at_risk(session, tenant_id, today)
    ids = [row["p"] for row in rows]
    resolved = len(session.execute(_RESOLVE, {"t": tenant_id, "ids": ids}).all())
    refreshed = sum(len(session.execute(_REFRESH, row).all()) for row in rows)
    opened = sum(len(session.execute(_OPEN, row).all()) for row in rows)
    if opened or resolved:
        write_audit(
            session,
            action="alerts.run_out_scanned",
            outcome="success",
            tenant_id=tenant_id,
            actor_user_id=None,
            entity_type="tenant",
            entity_id=str(tenant_id),
            request_id=None,
            details={"opened": opened, "refreshed": refreshed, "resolved": resolved},
        )
    return ScanResult(opened=opened, refreshed=refreshed, resolved=resolved)
