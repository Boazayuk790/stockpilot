import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import text

from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.inventory import service
from app.inventory.schemas import (
    AdjustmentIn,
    LevelOut,
    LevelPage,
    LocationLevel,
    MovementIn,
    MovementOut,
    MovementPage,
    MovementRow,
    ProductStock,
    TransferIn,
    TransferOut,
)
from app.models import MovementType, Role

router = APIRouter(prefix="/stock", tags=["stock"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]
StaffWriter = Annotated[TenantScope, Depends(require_role(Role.STAFF))]
ManagerWriter = Annotated[TenantScope, Depends(require_role(Role.MANAGER))]
IdempotencyKey = Annotated[str, Header(min_length=1, max_length=128)]


def _http(exc: service.InventoryError) -> HTTPException:
    if isinstance(exc, service.UnknownReference):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown {exc.what}")
    if isinstance(exc, service.InactiveReference):
        return HTTPException(status.HTTP_409_CONFLICT, f"The {exc.what} is inactive")
    if isinstance(exc, service.InsufficientStock):
        return HTTPException(status.HTTP_409_CONFLICT, "Insufficient stock")
    return HTTPException(
        status.HTTP_409_CONFLICT, "Idempotency-Key was already used with a different request"
    )


def _record(
    scope: TenantScope,
    response: Response,
    key: str,
    *,
    kind: MovementType,
    quantity: int,
    product_id: uuid.UUID,
    location_id: uuid.UUID,
    reason: str | None,
) -> MovementOut:
    try:
        movement, replayed = service.record_movement(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            product_id=product_id,
            location_id=location_id,
            movement_type=kind,
            quantity=quantity,
            reason=reason,
            key=key,
        )
    except service.InventoryError as exc:
        raise _http(exc) from None
    scope.session.commit()
    if replayed:
        response.status_code = status.HTTP_200_OK
    return MovementOut(**asdict(movement))


@router.post("/receipts", status_code=status.HTTP_201_CREATED, response_model=MovementOut)
def receive(
    body: MovementIn, scope: StaffWriter, response: Response, idempotency_key: IdempotencyKey
) -> MovementOut:
    return _record(
        scope,
        response,
        idempotency_key,
        kind=MovementType.RECEIPT,
        quantity=body.quantity,
        product_id=body.product_id,
        location_id=body.location_id,
        reason=body.reason,
    )


@router.post("/sales", status_code=status.HTTP_201_CREATED, response_model=MovementOut)
def sell(
    body: MovementIn, scope: StaffWriter, response: Response, idempotency_key: IdempotencyKey
) -> MovementOut:
    return _record(
        scope,
        response,
        idempotency_key,
        kind=MovementType.SALE,
        quantity=-body.quantity,
        product_id=body.product_id,
        location_id=body.location_id,
        reason=body.reason,
    )


@router.post("/adjustments", status_code=status.HTTP_201_CREATED, response_model=MovementOut)
def adjust(
    body: AdjustmentIn, scope: ManagerWriter, response: Response, idempotency_key: IdempotencyKey
) -> MovementOut:
    return _record(
        scope,
        response,
        idempotency_key,
        kind=MovementType.ADJUSTMENT,
        quantity=body.quantity,
        product_id=body.product_id,
        location_id=body.location_id,
        reason=body.reason,
    )


@router.post("/transfers", status_code=status.HTTP_201_CREATED, response_model=TransferOut)
def transfer(
    body: TransferIn, scope: StaffWriter, response: Response, idempotency_key: IdempotencyKey
) -> TransferOut:
    try:
        out, inbound, replayed = service.record_transfer(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            product_id=body.product_id,
            from_location_id=body.from_location_id,
            to_location_id=body.to_location_id,
            quantity=body.quantity,
            reason=body.reason,
            key=idempotency_key,
        )
    except service.InventoryError as exc:
        raise _http(exc) from None
    scope.session.commit()
    if replayed:
        response.status_code = status.HTTP_200_OK
    if out.transfer_id is None:
        raise RuntimeError("transfer movement is missing its transfer_id")
    return TransferOut(
        transfer_id=out.transfer_id,
        outbound=MovementOut(**asdict(out)),
        inbound=MovementOut(**asdict(inbound)),
    )


# --- reads -------------------------------------------------------------------


@router.get("/levels", response_model=LevelPage)
def levels(
    scope: Reader,
    low_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LevelPage:
    params = {"t": scope.tenant_id, "low_only": low_only}
    total = scope.session.execute(
        text(
            """
            SELECT count(*) FROM (
              SELECT p.id FROM products p
              LEFT JOIN stock_movements m ON m.product_id = p.id AND m.tenant_id = p.tenant_id
              WHERE p.tenant_id = :t AND p.is_active
              GROUP BY p.id
              HAVING (NOT CAST(:low_only AS boolean))
                 OR (p.reorder_point > 0 AND COALESCE(SUM(m.quantity), 0) <= p.reorder_point)
            ) AS filtered
            """
        ),
        params,
    ).scalar_one()
    rows = scope.session.execute(
        text(
            """
            SELECT p.id AS product_id, p.sku, p.name, p.reorder_point,
                   COALESCE(SUM(m.quantity), 0) AS on_hand,
                   (p.reorder_point > 0
                    AND COALESCE(SUM(m.quantity), 0) <= p.reorder_point) AS is_low
            FROM products p
            LEFT JOIN stock_movements m ON m.product_id = p.id AND m.tenant_id = p.tenant_id
            WHERE p.tenant_id = :t AND p.is_active
            GROUP BY p.id
            HAVING (NOT CAST(:low_only AS boolean))
               OR (p.reorder_point > 0 AND COALESCE(SUM(m.quantity), 0) <= p.reorder_point)
            ORDER BY p.sku, p.id
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return LevelPage(
        items=[LevelOut.model_validate(r._mapping) for r in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/levels/{product_id}", response_model=ProductStock)
def product_levels(product_id: uuid.UUID, scope: Reader) -> ProductStock:
    product = scope.session.execute(
        text("SELECT id, sku, name, reorder_point FROM products WHERE id = :id AND tenant_id = :t"),
        {"id": product_id, "t": scope.tenant_id},
    ).one_or_none()
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    locations = scope.session.execute(
        text(
            """
            SELECT l.id AS location_id, l.name, l.is_default, l.is_active,
                   COALESCE(SUM(m.quantity), 0) AS on_hand
            FROM locations l
            LEFT JOIN stock_movements m
              ON m.location_id = l.id AND m.product_id = :p AND m.tenant_id = l.tenant_id
            WHERE l.tenant_id = :t
            GROUP BY l.id
            ORDER BY l.is_default DESC, l.name
            """
        ),
        {"p": product_id, "t": scope.tenant_id},
    ).all()
    on_hand = scope.session.execute(
        text(
            "SELECT COALESCE(SUM(quantity), 0) FROM stock_movements "
            "WHERE tenant_id = :t AND product_id = :p"
        ),
        {"t": scope.tenant_id, "p": product_id},
    ).scalar_one()
    return ProductStock(
        product_id=product.id,
        sku=product.sku,
        name=product.name,
        reorder_point=product.reorder_point,
        on_hand=int(on_hand),
        is_low=product.reorder_point > 0 and int(on_hand) <= product.reorder_point,
        locations=[LocationLevel.model_validate(r._mapping) for r in locations],
    )


@router.get("/movements", response_model=MovementPage)
def movements(
    scope: Reader,
    product_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MovementPage:
    params = {"t": scope.tenant_id, "product_id": product_id, "location_id": location_id}
    total = scope.session.execute(
        text(
            """
            SELECT count(*) FROM stock_movements
            WHERE tenant_id = :t
              AND (CAST(:product_id AS uuid) IS NULL OR product_id = CAST(:product_id AS uuid))
              AND (CAST(:location_id AS uuid) IS NULL OR location_id = CAST(:location_id AS uuid))
            """
        ),
        params,
    ).scalar_one()
    rows = scope.session.execute(
        text(
            """
            SELECT id, product_id, location_id, movement_type, quantity, reason, transfer_id,
                   actor_user_id, created_at
            FROM stock_movements
            WHERE tenant_id = :t
              AND (CAST(:product_id AS uuid) IS NULL OR product_id = CAST(:product_id AS uuid))
              AND (CAST(:location_id AS uuid) IS NULL OR location_id = CAST(:location_id AS uuid))
            ORDER BY created_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return MovementPage(
        items=[MovementRow.model_validate(r._mapping) for r in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )
