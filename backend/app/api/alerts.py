import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.alerts import service
from app.alerts.schemas import AlertOut, AlertPage
from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.core.logging import current_request_id
from app.models import AlertStatus, Role

router = APIRouter(prefix="/alerts", tags=["alerts"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]
StaffWriter = Annotated[TenantScope, Depends(require_role(Role.STAFF))]


def _http(exc: service.AlertError) -> HTTPException:
    if isinstance(exc, service.AlertNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    if isinstance(exc, service.AlertNotOpen):
        return HTTPException(status.HTTP_409_CONFLICT, "Alert is not open")
    return HTTPException(status.HTTP_409_CONFLICT, "Request conflicts with current state")


@router.get("", response_model=AlertPage)
def list_all(
    scope: Reader,
    alert_status: Annotated[AlertStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AlertPage:
    return service.list_alerts(
        scope.session,
        tenant_id=scope.tenant_id,
        status=alert_status.value if alert_status else None,
        limit=limit,
        offset=offset,
    )


@router.get("/{alert_id}", response_model=AlertOut)
def read(alert_id: uuid.UUID, scope: Reader) -> AlertOut:
    try:
        return service.get_alert(scope.session, scope.tenant_id, alert_id)
    except service.AlertError as exc:
        raise _http(exc) from None


@router.post("/{alert_id}/acknowledge", response_model=AlertOut)
def acknowledge(alert_id: uuid.UUID, scope: StaffWriter) -> AlertOut:
    try:
        alert = service.acknowledge_alert(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            alert_id=alert_id,
            request_id=current_request_id(),
        )
    except service.AlertError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return alert
