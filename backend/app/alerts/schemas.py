import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.models import AlertStatus


class AlertOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    product_name: str
    status: AlertStatus
    kind: Literal["low_stock", "run_out_risk"]
    on_hand: int  # snapshot when the alert was opened or last refreshed
    reorder_point: int | None  # low_stock only
    incoming: int | None  # this and the next two: run_out_risk only
    daily_forecast: float | None
    lead_time_days: int | None
    opened_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by_user_id: uuid.UUID | None
    resolved_at: datetime | None


class AlertPage(BaseModel):
    items: list[AlertOut]
    total: int
    limit: int
    offset: int
