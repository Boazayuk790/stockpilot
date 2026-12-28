"""The reorder suggestion page of decision 0011: inputs, MA28 forecast and the pure rule."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.forecasting.reorder import BUFFER_DAYS, REVIEW_DAYS, suggest
from app.forecasting.reorder_inputs import reorder_inputs
from app.forecasting.schemas import ReorderItem, ReorderPage
from app.forecasting.service import WINDOW, daily_demand, ma28


def reorder_page(
    session: Session, tenant_id: uuid.UUID, today: date, *, limit: int, offset: int
) -> ReorderPage:
    """Read-only. Runs under the caller's tenant context (RLS applies). Never commits."""
    inputs, total = reorder_inputs(session, tenant_id, limit=limit, offset=offset)
    demand = daily_demand(session, tenant_id, today)
    items = []
    for product in inputs:
        series = demand.get(product.product_id, [None] * WINDOW)
        forecast = ma28(series)
        result = suggest(
            has_supplier=product.has_supplier,
            lead_time_days=product.lead_time_days,
            daily_forecast=forecast,
            on_hand=product.on_hand,
            incoming=product.incoming,
        )
        items.append(
            ReorderItem(
                product_id=product.product_id,
                sku=product.sku,
                name=product.name,
                on_hand=product.on_hand,
                incoming=product.incoming,
                daily_forecast=forecast,
                counted_days=sum(1 for value in series if value is not None),
                lead_time_days=product.lead_time_days,
                days_of_cover=result.days_of_cover,
                status=result.status,
                reason=result.reason,
                suggested_quantity=result.quantity,
                target_stock=result.target_stock,
            )
        )
    return ReorderPage(
        as_of=today,
        window_days=WINDOW,
        review_days=REVIEW_DAYS,
        buffer_days=BUFFER_DAYS,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )
