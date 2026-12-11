import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.core.logging import current_request_id
from app.models import Role
from app.models.inventory import PurchaseOrderStatus
from app.purchasing import service
from app.purchasing.schemas import (
    PurchaseItemIn,
    PurchaseOrderCreate,
    PurchaseOrderOut,
    PurchaseOrderPage,
    PurchaseOrderUpdate,
    PurchaseReceiptOut,
    ReceiveIn,
)

router = APIRouter(prefix="/purchase-orders", tags=["purchase-orders"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]
StaffWriter = Annotated[TenantScope, Depends(require_role(Role.STAFF))]
ManagerWriter = Annotated[TenantScope, Depends(require_role(Role.MANAGER))]
IdempotencyKey = Annotated[str, Header(min_length=1, max_length=128)]


def _http(exc: service.PurchaseError) -> HTTPException:
    if isinstance(exc, service.PurchaseOrderNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Purchase order not found")
    if isinstance(exc, service.PurchaseItemNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Item not found on this order")
    if isinstance(exc, service.PurchaseOrderNotDraft):
        return HTTPException(status.HTTP_409_CONFLICT, "Purchase order is not a draft")
    if isinstance(exc, service.UnknownReference):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown {exc.what}")
    if isinstance(exc, service.InactiveReference):
        return HTTPException(status.HTTP_409_CONFLICT, f"The {exc.what} is inactive")
    if isinstance(exc, service.PurchaseOrderEmpty):
        return HTTPException(status.HTTP_409_CONFLICT, "Purchase order has no items")
    if isinstance(exc, service.PurchaseOrderAlreadyCancelled):
        return HTTPException(status.HTTP_409_CONFLICT, "Purchase order is already cancelled")
    if isinstance(exc, service.PurchaseOrderHasReceipts):
        return HTTPException(
            status.HTTP_409_CONFLICT, "Purchase order has received goods and cannot be cancelled"
        )
    if isinstance(exc, service.PurchaseOrderNotReceivable):
        return HTTPException(status.HTTP_409_CONFLICT, "Purchase order is not open for receiving")
    if isinstance(exc, service.IdempotencyKeyConflict):
        return HTTPException(
            status.HTTP_409_CONFLICT, "Idempotency-Key was already used with a different request"
        )
    if isinstance(exc, service.ProductNotOnOrder):
        return HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Product {exc.product_id} is not on this purchase order",
        )
    if isinstance(exc, service.OverReceived):
        return HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot receive more than ordered for product {exc.product_id}",
        )
    return HTTPException(status.HTTP_409_CONFLICT, "Request conflicts with current state")


@router.post("", status_code=status.HTTP_201_CREATED, response_model=PurchaseOrderOut)
def create(body: PurchaseOrderCreate, scope: StaffWriter) -> PurchaseOrderOut:
    try:
        order = service.create_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            supplier_id=body.supplier_id,
            expected_date=body.expected_date,
            note=body.note,
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.get("", response_model=PurchaseOrderPage)
def list_all(
    scope: Reader,
    order_status: Annotated[PurchaseOrderStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PurchaseOrderPage:
    return service.list_orders(
        scope.session,
        tenant_id=scope.tenant_id,
        status=order_status.value if order_status else None,
        limit=limit,
        offset=offset,
    )


@router.get("/{order_id}", response_model=PurchaseOrderOut)
def read(order_id: uuid.UUID, scope: Reader) -> PurchaseOrderOut:
    try:
        return service.get_order(scope.session, scope.tenant_id, order_id)
    except service.PurchaseError as exc:
        raise _http(exc) from None


@router.patch("/{order_id}", response_model=PurchaseOrderOut)
def update(order_id: uuid.UUID, body: PurchaseOrderUpdate, scope: StaffWriter) -> PurchaseOrderOut:
    try:
        order = service.update_order(
            scope.session,
            tenant_id=scope.tenant_id,
            order_id=order_id,
            changes=body.model_dump(exclude_unset=True),
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.put("/{order_id}/items/{product_id}", response_model=PurchaseOrderOut)
def put_item(
    order_id: uuid.UUID, product_id: uuid.UUID, body: PurchaseItemIn, scope: StaffWriter
) -> PurchaseOrderOut:
    try:
        order = service.set_item(
            scope.session,
            tenant_id=scope.tenant_id,
            order_id=order_id,
            product_id=product_id,
            quantity=body.quantity,
            unit_cost=body.unit_cost,
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.delete("/{order_id}/items/{product_id}", response_model=PurchaseOrderOut)
def delete_item(order_id: uuid.UUID, product_id: uuid.UUID, scope: StaffWriter) -> PurchaseOrderOut:
    try:
        order = service.remove_item(
            scope.session, tenant_id=scope.tenant_id, order_id=order_id, product_id=product_id
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.post("/{order_id}/place", response_model=PurchaseOrderOut)
def place(order_id: uuid.UUID, scope: ManagerWriter) -> PurchaseOrderOut:
    try:
        order = service.place_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            request_id=current_request_id(),
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.post("/{order_id}/cancel", response_model=PurchaseOrderOut)
def cancel(order_id: uuid.UUID, scope: StaffWriter) -> PurchaseOrderOut:
    request_id = current_request_id()
    try:
        order = service.cancel_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            can_cancel_ordered=scope.role in (Role.MANAGER, Role.OWNER),
            request_id=request_id,
        )
    except service.CancelNotPermitted:
        service.record_denied_cancel(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            actor_role=scope.role.value,
            request_id=request_id,
        )
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Cancelling a placed order needs the manager role"
        ) from None
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.post(
    "/{order_id}/receive", status_code=status.HTTP_201_CREATED, response_model=PurchaseReceiptOut
)
def receive(
    order_id: uuid.UUID,
    body: ReceiveIn,
    scope: StaffWriter,
    response: Response,
    idempotency_key: IdempotencyKey,
) -> PurchaseReceiptOut:
    try:
        receipt, replayed = service.receive_goods(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            location_id=body.location_id,
            lines=[(line.product_id, line.quantity) for line in body.lines],
            key=idempotency_key,
            request_id=current_request_id(),
        )
    except service.PurchaseError as exc:
        raise _http(exc) from None
    scope.session.commit()
    if replayed:
        response.status_code = status.HTTP_200_OK
    return receipt
