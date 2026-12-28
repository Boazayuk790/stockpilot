import uuid
from datetime import date

from pydantic import BaseModel

from app.forecasting.reorder import Reason, Status


class ForecastItem(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    daily_forecast: float | None  # None means no forecast (no day counts), never 0
    counted_days: int  # how many of the window's days count: the evidence behind the number


class ForecastPage(BaseModel):
    as_of: date  # the UTC date the window ends before
    window_days: int
    items: list[ForecastItem]
    total: int
    limit: int
    offset: int


class ReorderItem(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    on_hand: int
    incoming: int  # unreceived units on ordered or partially received purchase orders
    daily_forecast: float | None
    counted_days: int
    lead_time_days: int | None  # None also when there is no active supplier
    days_of_cover: float | None
    status: Status
    reason: Reason | None  # set only when status is no_suggestion
    suggested_quantity: int | None
    target_stock: int | None


class ReorderPage(BaseModel):
    as_of: date
    window_days: int
    review_days: int
    buffer_days: int
    items: list[ReorderItem]
    total: int
    limit: int
    offset: int
