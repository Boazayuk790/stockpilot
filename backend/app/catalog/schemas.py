import uuid
from datetime import datetime
from typing import Annotated, ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.auth.schemas import Email

Name120 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Name200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Sku = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
ReorderPoint = Annotated[int, Field(ge=0, le=1_000_000)]
LeadTimeDays = Annotated[int, Field(ge=0, le=365)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Patch(_Strict):
    """Partial update. Sending null for a non-nullable field is an error, not a no-op."""

    not_null: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _no_explicit_nulls(self) -> Self:
        for field in self.model_fields_set & self.not_null:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class CategoryIn(_Strict):
    name: Name120


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str


class SupplierIn(_Strict):
    name: Name200
    contact_email: Email | None = None
    lead_time_days: LeadTimeDays | None = None


class SupplierUpdate(_Patch):
    not_null = frozenset({"name", "is_active"})
    name: Name200 | None = None
    contact_email: Email | None = None
    lead_time_days: LeadTimeDays | None = None
    is_active: bool | None = None


class SupplierOut(BaseModel):
    id: uuid.UUID
    name: str
    contact_email: str | None
    lead_time_days: int | None
    is_active: bool


class LocationIn(_Strict):
    name: Name120


class LocationUpdate(_Patch):
    not_null = frozenset({"name", "is_active"})
    name: Name120 | None = None
    is_active: bool | None = None


class LocationOut(BaseModel):
    id: uuid.UUID
    name: str
    is_default: bool
    is_active: bool


class ProductIn(_Strict):
    sku: Sku
    name: Name200
    category_id: uuid.UUID | None = None
    supplier_id: uuid.UUID | None = None
    unit: Unit = "each"
    reorder_point: ReorderPoint = 0


class ProductUpdate(_Patch):
    """No sku on purpose: it is the product's identity and the DB forbids changing it."""

    not_null = frozenset({"name", "unit", "reorder_point", "is_active"})
    name: Name200 | None = None
    category_id: uuid.UUID | None = None
    supplier_id: uuid.UUID | None = None
    unit: Unit | None = None
    reorder_point: ReorderPoint | None = None
    is_active: bool | None = None


class ProductOut(BaseModel):
    id: uuid.UUID
    sku: str
    name: str
    category_id: uuid.UUID | None
    supplier_id: uuid.UUID | None
    unit: str
    reorder_point: int
    is_active: bool
    created_at: datetime


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int
