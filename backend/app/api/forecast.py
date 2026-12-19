from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.deps import TenantScope, get_tenant_scope
from app.forecasting import service
from app.forecasting.schemas import ForecastPage

router = APIRouter(prefix="/forecast", tags=["forecast"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]


def get_today() -> date:
    """The current UTC date. A dependency, so tests can fix it."""
    return datetime.now(UTC).date()


@router.get("", response_model=ForecastPage)
def forecast(
    scope: Reader,
    today: Annotated[date, Depends(get_today)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ForecastPage:
    return service.forecast_page(scope.session, scope.tenant_id, today, limit=limit, offset=offset)
