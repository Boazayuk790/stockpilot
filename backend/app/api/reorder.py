from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.forecast import Reader, get_today
from app.forecasting import reorder_page
from app.forecasting.schemas import ReorderPage

router = APIRouter(prefix="/reorder-suggestions", tags=["reorder"])


@router.get("", response_model=ReorderPage)
def reorder_suggestions(
    scope: Reader,
    today: Annotated[date, Depends(get_today)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReorderPage:
    return reorder_page.reorder_page(
        scope.session, scope.tenant_id, today, limit=limit, offset=offset
    )
