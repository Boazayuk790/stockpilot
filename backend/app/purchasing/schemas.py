import uuid
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.inventory import PurchaseOrderStatus

Quantity = Annotated[int, Field(gt=0, le=1_000_000)]
Money = Annotated[int, Field(ge=0, le=100_000_000_000)]  # integer minor units
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PurchaseOrderCreate(_Strict):
    supplier_id: uuid.UUID
    expected_date: date | None = None
    note: Note | None = None


class PurchaseOrderUpdate(_Strict):
    """Only the fields that are sent change. Null clears expected_date and note."""

    supplier_id: uuid.UUID | None = None
    expected_date: date | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("no fields to update")
        if "supplier_id" in self.model_fields_set and self.supplier_id is None:
            raise ValueError("supplier_id cannot be null")
        return self


class PurchaseItemIn(_Strict):
    quantity: Quantity
    unit_cost: Money


class PurchaseItemOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    name: str
    quantity: int
    unit_cost: int
    received_quantity: int
    line_total: int


class PurchaseOrderOut(BaseModel):
    id: uuid.UUID
    status: PurchaseOrderStatus
    supplier_id: uuid.UUID
    supplier_name: str
    currency: str
    expected_date: date | None
    note: str | None
    created_by_user_id: uuid.UUID
    created_at: datetime
    ordered_at: datetime | None
    items: list[PurchaseItemOut]
    total: int


class PurchaseOrderSummary(BaseModel):
    id: uuid.UUID
    status: PurchaseOrderStatus
    supplier_id: uuid.UUID
    supplier_name: str
    currency: str
    expected_date: date | None
    created_at: datetime
    ordered_at: datetime | None
    item_count: int
    total: int


class PurchaseOrderPage(BaseModel):
    items: list[PurchaseOrderSummary]
    total: int
    limit: int
    offset: int


class ReceiveLineIn(_Strict):
    product_id: uuid.UUID
    quantity: Quantity


class ReceiveIn(_Strict):
    location_id: uuid.UUID
    lines: Annotated[list[ReceiveLineIn], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _unique_products(self) -> Self:
        ids = [line.product_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("each product may appear only once")
        return self


class ReceiptLineOut(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    quantity: int


class PurchaseReceiptOut(BaseModel):
    id: uuid.UUID
    purchase_order_id: uuid.UUID
    order_status: PurchaseOrderStatus  # the order's status now, which may be newer on a replay
    location_id: uuid.UUID
    received_by_user_id: uuid.UUID
    created_at: datetime
    lines: list[ReceiptLineOut]
