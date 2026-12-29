import uuid
from datetime import UTC, date, datetime

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.alerts.run_out import evaluate_run_out
from app.alerts.service import evaluate_alerts
from app.core.db import get_sessionmaker, set_db_context
from app.worker.celery_app import celery_app

log = structlog.get_logger()


def run_scan(factory: sessionmaker[Session], today: date | None = None) -> dict[str, int]:
    """Scan every active tenant, one transaction per tenant.

    A failing tenant is rolled back and logged; the others still complete.
    """
    with factory() as session:
        tenant_ids = [row[0] for row in session.execute(text("SELECT app_active_tenant_ids()"))]
    summary = {"tenants": len(tenant_ids), "opened": 0, "refreshed": 0, "resolved": 0, "failed": 0}
    summary |= {"run_out_opened": 0, "run_out_resolved": 0, "run_out_failed": 0}
    today = today or datetime.now(UTC).date()
    for tenant_id in tenant_ids:
        _scan_run_out(factory, tenant_id, today, summary)
        try:
            with factory() as session:
                set_db_context(session, tenant_id=tenant_id)
                result = evaluate_alerts(session, tenant_id)
                session.commit()
        except Exception:
            summary["failed"] += 1
            log.exception("alert_scan_tenant_failed", tenant_id=str(tenant_id))
            continue
        summary["opened"] += result.opened
        summary["refreshed"] += result.refreshed
        summary["resolved"] += result.resolved
    log.info("alert_scan_finished", **summary)
    return summary


def _scan_run_out(
    factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    today: date,
    summary: dict[str, int],
) -> None:
    """Its own transaction, so a failure here cannot block low-stock alerts."""
    try:
        with factory() as session:
            set_db_context(session, tenant_id=tenant_id)
            result = evaluate_run_out(session, tenant_id, today)
            session.commit()
    except Exception:
        summary["run_out_failed"] += 1
        log.exception("run_out_scan_tenant_failed", tenant_id=str(tenant_id))
        return
    summary["run_out_opened"] += result.opened
    summary["run_out_resolved"] += result.resolved


@celery_app.task(name="alerts.scan_low_stock")
def scan_low_stock() -> dict[str, int]:
    return run_scan(get_sessionmaker())
