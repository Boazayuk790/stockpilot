import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.inventory import SalesOrderStatus

Quantity = Annotated[int, Field(gt=0, le=1_000_000)]
Money = Annotated[int, Field(ge=0, le=100_000_000_000)]  # integer minor units
CustomerName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderCreate(_Strict):
    customer_name: CustomerName | None = None
    note: Note | None = None
    location_id: uuid.UUID | None = None  # defaults to the tenant's default location


class OrderUpdate(_Strict):
    """Only the fields that are sent change. Null clears customer_name and note."""

    customer_name: CustomerName | None = None
    note: Note | None = None
    location_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("no fields to update")
        if "location_id" in self.model_fields_set and self.location_id is None:
            raise ValueError("location_id cannot be null")
        return self


class ItemIn(_Strict):
    quantity: Quantity
    unit_price: Money


class OrderItemOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class OrderOut(BaseModel):
    id: uuid.UUID
    status: SalesOrderStatus
    customer_name: str | None
    currency: str
    location_id: uuid.UUID
    note: str | None
    created_by_user_id: uuid.UUID
    created_at: datetime
    confirmed_at: datetime | None
    confirmed_by_user_id: uuid.UUID | None
    cancelled_at: datetime | None
    cancelled_by_user_id: uuid.UUID | None
    items: list[OrderItemOut]
    total: int


class OrderSummary(BaseModel):
    id: uuid.UUID
    status: SalesOrderStatus
    customer_name: str | None
    currency: str
    location_id: uuid.UUID
    created_at: datetime
    confirmed_at: datetime | None
    item_count: int
    total: int


class OrderPage(BaseModel):
    items: list[OrderSummary]
    total: int
    limit: int
    offset: int
