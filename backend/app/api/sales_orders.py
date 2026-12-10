import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from app.auth.deps import TenantScope, get_tenant_scope, require_role
from app.core.logging import current_request_id
from app.models import Role
from app.models.inventory import SalesOrderStatus
from app.orders import service
from app.orders.schemas import ItemIn, OrderCreate, OrderOut, OrderPage, OrderUpdate

router = APIRouter(prefix="/sales-orders", tags=["sales-orders"])

Reader = Annotated[TenantScope, Depends(get_tenant_scope)]
StaffWriter = Annotated[TenantScope, Depends(require_role(Role.STAFF))]
IdempotencyKey = Annotated[str, Header(min_length=1, max_length=128)]


def _http(exc: service.OrderError) -> HTTPException:
    if isinstance(exc, service.OrderNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if isinstance(exc, service.OrderItemNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Item not found on this order")
    if isinstance(exc, service.OrderNotDraft):
        return HTTPException(status.HTTP_409_CONFLICT, "Order is not a draft")
    if isinstance(exc, service.UnknownReference):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown {exc.what}")
    if isinstance(exc, service.InactiveReference):
        return HTTPException(status.HTTP_409_CONFLICT, f"The {exc.what} is inactive")
    if isinstance(exc, service.OrderEmpty):
        return HTTPException(status.HTTP_409_CONFLICT, "Order has no items")
    if isinstance(exc, service.IdempotencyKeyConflict):
        return HTTPException(
            status.HTTP_409_CONFLICT, "Idempotency-Key was already used with a different request"
        )
    if isinstance(exc, service.OrderInsufficientStock):
        return HTTPException(
            status.HTTP_409_CONFLICT, f"Insufficient stock for product {exc.product_id}"
        )
    if isinstance(exc, service.OrderAlreadyCancelled):
        return HTTPException(status.HTTP_409_CONFLICT, "Order is already cancelled")
    return HTTPException(status.HTTP_409_CONFLICT, "Order request conflicts with current state")


@router.post("", status_code=status.HTTP_201_CREATED, response_model=OrderOut)
def create(body: OrderCreate, scope: StaffWriter) -> OrderOut:
    try:
        order = service.create_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            customer_name=body.customer_name,
            note=body.note,
            location_id=body.location_id,
        )
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.get("", response_model=OrderPage)
def list_all(
    scope: Reader,
    order_status: Annotated[SalesOrderStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    return service.list_orders(
        scope.session,
        tenant_id=scope.tenant_id,
        status=order_status.value if order_status else None,
        limit=limit,
        offset=offset,
    )


@router.get("/{order_id}", response_model=OrderOut)
def read(order_id: uuid.UUID, scope: Reader) -> OrderOut:
    try:
        return service.get_order(scope.session, scope.tenant_id, order_id)
    except service.OrderError as exc:
        raise _http(exc) from None


@router.patch("/{order_id}", response_model=OrderOut)
def update(order_id: uuid.UUID, body: OrderUpdate, scope: StaffWriter) -> OrderOut:
    try:
        order = service.update_order(
            scope.session,
            tenant_id=scope.tenant_id,
            order_id=order_id,
            changes=body.model_dump(exclude_unset=True),
        )
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.put("/{order_id}/items/{product_id}", response_model=OrderOut)
def put_item(
    order_id: uuid.UUID, product_id: uuid.UUID, body: ItemIn, scope: StaffWriter
) -> OrderOut:
    try:
        order = service.set_item(
            scope.session,
            tenant_id=scope.tenant_id,
            order_id=order_id,
            product_id=product_id,
            quantity=body.quantity,
            unit_price=body.unit_price,
        )
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.delete("/{order_id}/items/{product_id}", response_model=OrderOut)
def delete_item(order_id: uuid.UUID, product_id: uuid.UUID, scope: StaffWriter) -> OrderOut:
    try:
        order = service.remove_item(
            scope.session, tenant_id=scope.tenant_id, order_id=order_id, product_id=product_id
        )
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.post("/{order_id}/confirm", response_model=OrderOut)
def confirm(order_id: uuid.UUID, scope: StaffWriter, idempotency_key: IdempotencyKey) -> OrderOut:
    try:
        order = service.confirm_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            key=idempotency_key,
        )
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel(order_id: uuid.UUID, scope: StaffWriter, idempotency_key: IdempotencyKey) -> OrderOut:
    request_id = current_request_id()
    try:
        order = service.cancel_order(
            scope.session,
            tenant_id=scope.tenant_id,
            actor_id=scope.user_id,
            order_id=order_id,
            key=idempotency_key,
            can_cancel_confirmed=scope.role in (Role.MANAGER, Role.OWNER),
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
            status.HTTP_403_FORBIDDEN, "Cancelling a confirmed order needs the manager role"
        ) from None
    except service.OrderError as exc:
        raise _http(exc) from None
    scope.session.commit()
    return order
