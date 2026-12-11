import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models import AlertStatus


class AlertOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    product_name: str
    status: AlertStatus
    on_hand: int  # snapshot when the alert was opened or last refreshed
    reorder_point: int  # snapshot when the alert was opened
    opened_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by_user_id: uuid.UUID | None
    resolved_at: datetime | None


class AlertPage(BaseModel):
    items: list[AlertOut]
    total: int
    limit: int
    offset: int
