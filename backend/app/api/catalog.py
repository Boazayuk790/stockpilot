import uuid
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.catalog.schemas import (
    CategoryIn,
    CategoryOut,
    LocationIn,
    LocationOut,
    LocationUpdate,
    ProductIn,
    ProductOut,
    ProductPage,
    ProductUpdate,
    SupplierIn,
    SupplierOut,
    SupplierUpdate,
)
from app.core.audit import write_audit
from app.core.logging import current_request_id
from app.models import Role

router = APIRouter(tags=["catalog"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]
Writer = Annotated[TenantScope, Depends(require_role(Role.MANAGER))]

_CONFLICT = status.HTTP_409_CONFLICT
_INVALID = 422
_CATEGORY_ERRORS = {"uq_categories_tenant_id_name": (_CONFLICT, "Category name already exists")}
_SUPPLIER_ERRORS = {"uq_suppliers_tenant_id_name": (_CONFLICT, "Supplier name already exists")}
_LOCATION_ERRORS = {"uq_locations_tenant_id_name": (_CONFLICT, "Location name already exists")}
_PRODUCT_ERRORS = {
    "uq_products_tenant_id_sku": (_CONFLICT, "SKU already exists"),
    "fk_products_category_same_tenant": (_INVALID, "Unknown category"),
    "fk_products_supplier_same_tenant": (_INVALID, "Unknown supplier"),
}


def _translate(exc: IntegrityError, mapping: dict[str, tuple[int, str]]) -> NoReturn:
    """Known constraint violations become clean errors. Anything else is a real bug."""
    diag = getattr(exc.orig, "diag", None)
    found = mapping.get(getattr(diag, "constraint_name", None) or "")
    if found is None:
        raise exc
    raise HTTPException(found[0], found[1]) from None


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _audit(scope: TenantScope, action: str, entity_id: object, **details: object) -> None:
    write_audit(
        scope.session,
        action=action,
        outcome="success",
        tenant_id=scope.tenant_id,
        actor_user_id=scope.user_id,
        entity_type=action.split(".")[0],
        entity_id=str(entity_id),
        request_id=current_request_id(),
        details=dict(details),
    )


# --- categories --------------------------------------------------------------


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(scope: Reader) -> list[CategoryOut]:
    rows = scope.session.execute(
        text("SELECT id, name FROM categories WHERE tenant_id = :t ORDER BY name"),
        {"t": scope.tenant_id},
    ).all()
    return [CategoryOut.model_validate(r._mapping) for r in rows]


@router.post("/categories", status_code=status.HTTP_201_CREATED, response_model=CategoryOut)
def create_category(body: CategoryIn, scope: Writer) -> CategoryOut:
    try:
        row = scope.session.execute(
            text("INSERT INTO categories (tenant_id, name) VALUES (:t, :name) RETURNING id, name"),
            {"t": scope.tenant_id, "name": body.name},
        ).one()
    except IntegrityError as exc:
        _translate(exc, _CATEGORY_ERRORS)
    scope.session.commit()
    return CategoryOut.model_validate(row._mapping)


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def rename_category(category_id: uuid.UUID, body: CategoryIn, scope: Writer) -> CategoryOut:
    try:
        row = scope.session.execute(
            text(
                "UPDATE categories SET name = :name WHERE id = :id AND tenant_id = :t "
                "RETURNING id, name"
            ),
            {"name": body.name, "id": category_id, "t": scope.tenant_id},
        ).one_or_none()
    except IntegrityError as exc:
        _translate(exc, _CATEGORY_ERRORS)
    if row is None:
        raise _not_found("Category")
    scope.session.commit()
    return CategoryOut.model_validate(row._mapping)


# --- suppliers ---------------------------------------------------------------


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(scope: Reader) -> list[SupplierOut]:
    rows = scope.session.execute(
        text(
            "SELECT id, name, contact_email, is_active, lead_time_days FROM suppliers "
            "WHERE tenant_id = :t ORDER BY name"
        ),
        {"t": scope.tenant_id},
    ).all()
    return [SupplierOut.model_validate(r._mapping) for r in rows]


@router.post("/suppliers", status_code=status.HTTP_201_CREATED, response_model=SupplierOut)
def create_supplier(body: SupplierIn, scope: Writer) -> SupplierOut:
    try:
        row = scope.session.execute(
            text(
                "INSERT INTO suppliers (tenant_id, name, contact_email, lead_time_days) "
                "VALUES (:t, :name, :email, :lead) "
                "RETURNING id, name, contact_email, is_active, lead_time_days"
            ),
            {
                "t": scope.tenant_id,
                "name": body.name,
                "email": body.contact_email,
                "lead": body.lead_time_days,
            },
        ).one()
    except IntegrityError as exc:
        _translate(exc, _SUPPLIER_ERRORS)
    scope.session.commit()
    return SupplierOut.model_validate(row._mapping)


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(supplier_id: uuid.UUID, body: SupplierUpdate, scope: Writer) -> SupplierOut:
    try:
        row = scope.session.execute(
            text(
                """
                UPDATE suppliers SET
                  name = COALESCE(:name, name),
                  contact_email = CASE WHEN :set_email THEN :email ELSE contact_email END,
                  lead_time_days = CASE WHEN :set_lead THEN :lead ELSE lead_time_days END,
                  is_active = COALESCE(:is_active, is_active)
                WHERE id = :id AND tenant_id = :t
                RETURNING id, name, contact_email, is_active, lead_time_days
                """
            ),
            {
                "name": body.name,
                "set_email": "contact_email" in body.model_fields_set,
                "email": body.contact_email,
                "set_lead": "lead_time_days" in body.model_fields_set,
                "lead": body.lead_time_days,
                "is_active": body.is_active,
                "id": supplier_id,
                "t": scope.tenant_id,
            },
        ).one_or_none()
    except IntegrityError as exc:
        _translate(exc, _SUPPLIER_ERRORS)
    if row is None:
        raise _not_found("Supplier")
    scope.session.commit()
    return SupplierOut.model_validate(row._mapping)


# --- locations ---------------------------------------------------------------


@router.get("/locations", response_model=list[LocationOut])
def list_locations(scope: Reader) -> list[LocationOut]:
    rows = scope.session.execute(
        text(
            "SELECT id, name, is_default, is_active FROM locations "
            "WHERE tenant_id = :t ORDER BY is_default DESC, name"
        ),
        {"t": scope.tenant_id},
    ).all()
    return [LocationOut.model_validate(r._mapping) for r in rows]


@router.post("/locations", status_code=status.HTTP_201_CREATED, response_model=LocationOut)
def create_location(body: LocationIn, scope: Writer) -> LocationOut:
    try:
        row = scope.session.execute(
            text(
                "INSERT INTO locations (tenant_id, name) VALUES (:t, :name) "
                "RETURNING id, name, is_default, is_active"
            ),
            {"t": scope.tenant_id, "name": body.name},
        ).one()
    except IntegrityError as exc:
        _translate(exc, _LOCATION_ERRORS)
    scope.session.commit()
    return LocationOut.model_validate(row._mapping)


@router.patch("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: uuid.UUID, body: LocationUpdate, scope: Writer) -> LocationOut:
    try:
        row = scope.session.execute(
            text(
                """
                UPDATE locations SET
                  name = COALESCE(:name, name),
                  is_active = COALESCE(:is_active, is_active)
                WHERE id = :id AND tenant_id = :t
                RETURNING id, name, is_default, is_active
                """
            ),
            {
                "name": body.name,
                "is_active": body.is_active,
                "id": location_id,
                "t": scope.tenant_id,
            },
        ).one_or_none()
    except IntegrityError as exc:
        _translate(exc, _LOCATION_ERRORS)
    if row is None:
        raise _not_found("Location")
    if row.is_default and not row.is_active:
        raise HTTPException(_CONFLICT, "The default location cannot be deactivated")
    scope.session.commit()
    return LocationOut.model_validate(row._mapping)


# --- products ----------------------------------------------------------------


@router.get("/products", response_model=ProductPage)
def list_products(
    scope: Reader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    include_inactive: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductPage:
    params = {
        "t": scope.tenant_id,
        "q": (q or "").strip() or None,
        "category_id": category_id,
        "supplier_id": supplier_id,
        "include_inactive": include_inactive,
    }
    total = scope.session.execute(
        text(
            """
            SELECT count(*) FROM products
            WHERE tenant_id = :t
              AND (is_active OR CAST(:include_inactive AS boolean))
              AND (CAST(:category_id AS uuid) IS NULL OR category_id = CAST(:category_id AS uuid))
              AND (CAST(:supplier_id AS uuid) IS NULL OR supplier_id = CAST(:supplier_id AS uuid))
              AND (CAST(:q AS text) IS NULL
                   OR strpos(lower(sku), lower(CAST(:q AS text))) > 0
                   OR strpos(lower(name), lower(CAST(:q AS text))) > 0)
            """
        ),
        params,
    ).scalar_one()
    rows = scope.session.execute(
        text(
            """
            SELECT id, sku, name, category_id, supplier_id, unit, reorder_point, is_active,
                   created_at
            FROM products
            WHERE tenant_id = :t
              AND (is_active OR CAST(:include_inactive AS boolean))
              AND (CAST(:category_id AS uuid) IS NULL OR category_id = CAST(:category_id AS uuid))
              AND (CAST(:supplier_id AS uuid) IS NULL OR supplier_id = CAST(:supplier_id AS uuid))
              AND (CAST(:q AS text) IS NULL
                   OR strpos(lower(sku), lower(CAST(:q AS text))) > 0
                   OR strpos(lower(name), lower(CAST(:q AS text))) > 0)
            ORDER BY sku, id
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return ProductPage(
        items=[ProductOut.model_validate(r._mapping) for r in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, scope: Reader) -> ProductOut:
    row = scope.session.execute(
        text(
            """
            SELECT id, sku, name, category_id, supplier_id, unit, reorder_point, is_active,
                   created_at
            FROM products WHERE id = :id AND tenant_id = :t
            """
        ),
        {"id": product_id, "t": scope.tenant_id},
    ).one_or_none()
    if row is None:
        raise _not_found("Product")
    return ProductOut.model_validate(row._mapping)


@router.post("/products", status_code=status.HTTP_201_CREATED, response_model=ProductOut)
def create_product(body: ProductIn, scope: Writer) -> ProductOut:
    try:
        row = scope.session.execute(
            text(
                """
                INSERT INTO products
                  (tenant_id, sku, name, category_id, supplier_id, unit, reorder_point)
                VALUES (:t, :sku, :name, :category_id, :supplier_id, :unit, :reorder_point)
                RETURNING id, sku, name, category_id, supplier_id, unit, reorder_point,
                          is_active, created_at
                """
            ),
            {"t": scope.tenant_id, **body.model_dump()},
        ).one()
    except IntegrityError as exc:
        _translate(exc, _PRODUCT_ERRORS)
    _audit(scope, "product.created", row.id, sku=body.sku)
    scope.session.commit()
    return ProductOut.model_validate(row._mapping)


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(product_id: uuid.UUID, body: ProductUpdate, scope: Writer) -> ProductOut:
    try:
        row = scope.session.execute(
            text(
                """
                UPDATE products SET
                  name = COALESCE(:name, name),
                  category_id = CASE WHEN :set_category THEN :category_id ELSE category_id END,
                  supplier_id = CASE WHEN :set_supplier THEN :supplier_id ELSE supplier_id END,
                  unit = COALESCE(:unit, unit),
                  reorder_point = COALESCE(:reorder_point, reorder_point),
                  is_active = COALESCE(:is_active, is_active)
                WHERE id = :id AND tenant_id = :t
                RETURNING id, sku, name, category_id, supplier_id, unit, reorder_point,
                          is_active, created_at
                """
            ),
            {
                "name": body.name,
                "set_category": "category_id" in body.model_fields_set,
                "category_id": body.category_id,
                "set_supplier": "supplier_id" in body.model_fields_set,
                "supplier_id": body.supplier_id,
                "unit": body.unit,
                "reorder_point": body.reorder_point,
                "is_active": body.is_active,
                "id": product_id,
                "t": scope.tenant_id,
            },
        ).one_or_none()
    except IntegrityError as exc:
        _translate(exc, _PRODUCT_ERRORS)
    if row is None:
        raise _not_found("Product")
    _audit(scope, "product.updated", row.id, fields=sorted(body.model_fields_set))
    scope.session.commit()
    return ProductOut.model_validate(row._mapping)
