import uuid
from datetime import date

from pydantic import BaseModel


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
