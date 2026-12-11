import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.alerts.service import evaluate_alerts
from app.core.db import get_sessionmaker, set_db_context
from app.worker.celery_app import celery_app

log = structlog.get_logger()


def run_scan(factory: sessionmaker[Session]) -> dict[str, int]:
    """Scan every active tenant, one transaction per tenant.

    A failing tenant is rolled back and logged; the others still complete.
    """
    with factory() as session:
        tenant_ids = [row[0] for row in session.execute(text("SELECT app_active_tenant_ids()"))]
    summary = {"tenants": len(tenant_ids), "opened": 0, "refreshed": 0, "resolved": 0, "failed": 0}
    for tenant_id in tenant_ids:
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


@celery_app.task(name="alerts.scan_low_stock")
def scan_low_stock() -> dict[str, int]:
    return run_scan(get_sessionmaker())
