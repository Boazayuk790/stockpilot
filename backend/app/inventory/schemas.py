import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models import MovementType

Quantity = Annotated[int, Field(gt=0, le=1_000_000)]
SignedQuantity = Annotated[int, Field(ge=-1_000_000, le=1_000_000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MovementIn(_Strict):
    """Receipts and sales. The server applies the sign."""

    product_id: uuid.UUID
    location_id: uuid.UUID
    quantity: Quantity
    reason: Reason | None = None


class AdjustmentIn(_Strict):
    product_id: uuid.UUID
    location_id: uuid.UUID
    quantity: SignedQuantity
    reason: Reason

    @field_validator("quantity")
    @classmethod
    def _nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("quantity cannot be zero")
        return value


class TransferIn(_Strict):
    product_id: uuid.UUID
    from_location_id: uuid.UUID
    to_location_id: uuid.UUID
    quantity: Quantity
    reason: Reason | None = None

    @model_validator(mode="after")
    def _different_locations(self) -> Self:
        if self.from_location_id == self.to_location_id:
            raise ValueError("from_location_id and to_location_id must differ")
        return self


class MovementRow(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    location_id: uuid.UUID
    movement_type: MovementType
    quantity: int
    reason: str | None
    transfer_id: uuid.UUID | None
    actor_user_id: uuid.UUID
    created_at: datetime


class MovementOut(MovementRow):
    balance: int  # on hand at that location after the movement


class TransferOut(BaseModel):
    transfer_id: uuid.UUID
    outbound: MovementOut
    inbound: MovementOut


class MovementPage(BaseModel):
    items: list[MovementRow]
    total: int
    limit: int
    offset: int


class LevelOut(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    reorder_point: int
    on_hand: int
    is_low: bool


class LevelPage(BaseModel):
    items: list[LevelOut]
    total: int
    limit: int
    offset: int


class LocationLevel(BaseModel):
    location_id: uuid.UUID
    name: str
    is_default: bool
    is_active: bool
    on_hand: int


class ProductStock(LevelOut):
    locations: list[LocationLevel]
