import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.db import set_db_context
from app.inventory import service as inventory
from app.models import MovementType
from app.models.inventory import SourceType
from app.orders.schemas import OrderItemOut, OrderOut, OrderPage, OrderSummary


class OrderError(Exception):
    pass


class OrderNotFound(OrderError):
    pass


class OrderItemNotFound(OrderError):
    pass


class OrderNotDraft(OrderError):
    pass


class UnknownReference(OrderError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class InactiveReference(OrderError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class OrderEmpty(OrderError):
    pass


class IdempotencyKeyConflict(OrderError):
    pass


class OrderInsufficientStock(OrderError):
    def __init__(self, product_id: uuid.UUID) -> None:
        super().__init__(str(product_id))
        self.product_id = product_id


def _lock_draft(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> None:
    """Row lock serializes edits against a concurrent confirm. Released at commit/rollback."""
    status = session.execute(
        text("SELECT status FROM sales_orders WHERE id = :id AND tenant_id = :t FOR UPDATE"),
        {"id": order_id, "t": tenant_id},
    ).scalar_one_or_none()
    if status is None:
        raise OrderNotFound
    if status != "draft":
        raise OrderNotDraft


_ACTIVE_SQL = {
    "product": "SELECT is_active FROM products WHERE id = :id AND tenant_id = :t",
    "location": "SELECT is_active FROM locations WHERE id = :id AND tenant_id = :t",
}


def _require_active(session: Session, what: str, tenant_id: uuid.UUID, ref: uuid.UUID) -> None:
    active = session.execute(
        text(_ACTIVE_SQL[what]), {"id": ref, "t": tenant_id}
    ).scalar_one_or_none()
    if active is None:
        raise UnknownReference(what)
    if not active:
        raise InactiveReference(what)


def _default_location(session: Session, tenant_id: uuid.UUID) -> uuid.UUID:
    found = session.execute(
        text(
            "SELECT id FROM locations "
            "WHERE tenant_id = :t AND is_default AND is_active ORDER BY id LIMIT 1"
        ),
        {"t": tenant_id},
    ).scalar_one_or_none()
    if found is None:
        raise UnknownReference("default location")
    return uuid.UUID(str(found))


def get_order(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> OrderOut:
    header = session.execute(
        text(
            """
            SELECT id, status, customer_name, currency, location_id, note,
                   created_by_user_id, created_at, confirmed_at, confirmed_by_user_id,
                   cancelled_at, cancelled_by_user_id
            FROM sales_orders WHERE id = :id AND tenant_id = :t
            """
        ),
        {"id": order_id, "t": tenant_id},
    ).one_or_none()
    if header is None:
        raise OrderNotFound
    rows = session.execute(
        text(
            """
            SELECT i.id, i.product_id, p.sku, p.name, i.quantity, i.unit_price, i.line_total
            FROM sales_order_items i
            JOIN products p ON p.id = i.product_id AND p.tenant_id = i.tenant_id
            WHERE i.sales_order_id = :id AND i.tenant_id = :t
            ORDER BY p.sku, i.id
            """
        ),
        {"id": order_id, "t": tenant_id},
    ).all()
    items = [OrderItemOut.model_validate(r._mapping) for r in rows]
    # Python ints are arbitrary precision: a bigint SUM could overflow on a huge order.
    return OrderOut(**header._mapping, items=items, total=sum(i.line_total for i in items))


def create_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    customer_name: str | None,
    note: str | None,
    location_id: uuid.UUID | None,
) -> OrderOut:
    if location_id is None:
        location_id = _default_location(session, tenant_id)
    else:
        _require_active(session, "location", tenant_id, location_id)
    currency = session.execute(
        text("SELECT currency FROM tenants WHERE id = :t"), {"t": tenant_id}
    ).scalar_one()
    order_id = session.execute(
        text(
            """
            INSERT INTO sales_orders
              (tenant_id, customer_name, currency, location_id, note, created_by_user_id)
            VALUES (:t, :c, :cur, :l, :n, :a) RETURNING id
            """
        ),
        {
            "t": tenant_id,
            "c": customer_name,
            "cur": currency,
            "l": location_id,
            "n": note,
            "a": actor_id,
        },
    ).scalar_one()
    return get_order(session, tenant_id, order_id)


def update_order(
    session: Session, *, tenant_id: uuid.UUID, order_id: uuid.UUID, changes: dict[str, Any]
) -> OrderOut:
    _lock_draft(session, tenant_id, order_id)
    if "location_id" in changes:
        _require_active(session, "location", tenant_id, changes["location_id"])
    if changes:
        session.execute(
            text(
                """
                UPDATE sales_orders SET
                  customer_name = CASE WHEN :set_customer THEN :customer ELSE customer_name END,
                  note = CASE WHEN :set_note THEN :note ELSE note END,
                  location_id = CASE WHEN :set_location THEN :location ELSE location_id END
                WHERE id = :id AND tenant_id = :t
                """
            ),
            {
                "set_customer": "customer_name" in changes,
                "customer": changes.get("customer_name"),
                "set_note": "note" in changes,
                "note": changes.get("note"),
                "set_location": "location_id" in changes,
                "location": changes.get("location_id"),
                "id": order_id,
                "t": tenant_id,
            },
        )
    return get_order(session, tenant_id, order_id)


def set_item(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    order_id: uuid.UUID,
    product_id: uuid.UUID,
    quantity: int,
    unit_price: int,
) -> OrderOut:
    """Add or replace a line. Items have no UPDATE grant, so replace is delete + insert."""
    _lock_draft(session, tenant_id, order_id)
    _require_active(session, "product", tenant_id, product_id)
    session.execute(
        text(
            "DELETE FROM sales_order_items "
            "WHERE tenant_id = :t AND sales_order_id = :o AND product_id = :p"
        ),
        {"t": tenant_id, "o": order_id, "p": product_id},
    )
    session.execute(
        text(
            """
            INSERT INTO sales_order_items
              (tenant_id, sales_order_id, product_id, quantity, unit_price)
            VALUES (:t, :o, :p, :q, :u)
            """
        ),
        {"t": tenant_id, "o": order_id, "p": product_id, "q": quantity, "u": unit_price},
    )
    return get_order(session, tenant_id, order_id)


def remove_item(
    session: Session, *, tenant_id: uuid.UUID, order_id: uuid.UUID, product_id: uuid.UUID
) -> OrderOut:
    _lock_draft(session, tenant_id, order_id)
    deleted = session.execute(
        text(
            "DELETE FROM sales_order_items "
            "WHERE tenant_id = :t AND sales_order_id = :o AND product_id = :p RETURNING id"
        ),
        {"t": tenant_id, "o": order_id, "p": product_id},
    ).one_or_none()
    if deleted is None:
        raise OrderItemNotFound
    return get_order(session, tenant_id, order_id)


def list_orders(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    status: str | None,
    limit: int,
    offset: int,
) -> OrderPage:
    params = {"t": tenant_id, "status": status}
    total = session.execute(
        text(
            """
            SELECT count(*) FROM sales_orders
            WHERE tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
            """
        ),
        params,
    ).scalar_one()
    rows = session.execute(
        text(
            """
            SELECT o.id, o.status, o.customer_name, o.currency, o.location_id,
                   o.created_at, o.confirmed_at,
                   count(i.id) AS item_count,
                   COALESCE(SUM(CAST(i.line_total AS numeric)), 0) AS total
            FROM sales_orders o
            LEFT JOIN sales_order_items i ON i.sales_order_id = o.id AND i.tenant_id = o.tenant_id
            WHERE o.tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR o.status = CAST(:status AS text))
            GROUP BY o.id
            ORDER BY o.created_at DESC, o.id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return OrderPage(
        items=[
            OrderSummary(**{**r._mapping, "total": int(r.total), "item_count": int(r.item_count)})
            for r in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
    )


_CONFIRM_KEY_CONSTRAINT = "uq_sales_orders_tenant_id_confirm_idempotency_key"


def _lock_for_confirm(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> Any:
    """Row lock that serializes confirmations. Item edits wait on it through the draft trigger."""
    row = session.execute(
        text(
            "SELECT status, location_id, confirm_idempotency_key FROM sales_orders "
            "WHERE id = :id AND tenant_id = :t FOR UPDATE"
        ),
        {"id": order_id, "t": tenant_id},
    ).one_or_none()
    if row is None:
        raise OrderNotFound
    return row


def confirm_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    key: str,
) -> OrderOut:
    """Confirm a draft: deduct stock for every line and mark the order confirmed, atomically.

    Replaying the same key on an already confirmed order returns it unchanged. The caller
    commits only if this returns; any exception means the whole transaction must be discarded.
    """
    order = _lock_for_confirm(session, tenant_id, order_id)
    if order.status == "confirmed" and order.confirm_idempotency_key == key:
        return get_order(session, tenant_id, order_id)
    if order.status != "draft":
        raise OrderNotDraft
    lines = session.execute(
        text(
            "SELECT product_id, quantity FROM sales_order_items "
            "WHERE tenant_id = :t AND sales_order_id = :o ORDER BY product_id"
        ),
        {"t": tenant_id, "o": order_id},
    ).all()
    if not lines:
        raise OrderEmpty
    try:
        session.execute(
            text(
                """
                UPDATE sales_orders
                SET status = 'confirmed', confirm_idempotency_key = :k,
                    confirmed_at = now(), confirmed_by_user_id = :a
                WHERE id = :id AND tenant_id = :t
                """
            ),
            {"k": key, "a": actor_id, "id": order_id, "t": tenant_id},
        )
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == _CONFIRM_KEY_CONSTRAINT:
            raise IdempotencyKeyConflict from None
        raise
    for line in lines:
        try:
            inventory.record_sourced_movement(
                session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                product_id=line.product_id,
                location_id=order.location_id,
                movement_type=MovementType.SALE,
                quantity=-line.quantity,
                reason=None,
                source_type=SourceType.SALES_ORDER,
                source_id=order_id,
            )
        except inventory.InsufficientStock:
            raise OrderInsufficientStock(line.product_id) from None
        except inventory.InactiveReference as exc:
            raise InactiveReference(exc.what) from None
        except inventory.UnknownReference as exc:
            raise UnknownReference(exc.what) from None
    return get_order(session, tenant_id, order_id)


class OrderAlreadyCancelled(OrderError):
    pass


class CancelNotPermitted(OrderError):
    pass


_CANCEL_KEY_CONSTRAINT = "uq_sales_orders_tenant_id_cancel_idempotency_key"


def _lock_for_cancel(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> Any:
    row = session.execute(
        text(
            "SELECT status, cancel_idempotency_key FROM sales_orders "
            "WHERE id = :id AND tenant_id = :t FOR UPDATE"
        ),
        {"id": order_id, "t": tenant_id},
    ).one_or_none()
    if row is None:
        raise OrderNotFound
    return row


def _compensate_sales(
    session: Session, *, tenant_id: uuid.UUID, actor_id: uuid.UUID, order_id: uuid.UUID
) -> int:
    """Post one receipt per (product, location) that the order actually deducted.

    Works from the ledger, not the order lines, so it can only reverse what really left stock.
    Inactive products and locations are allowed: a deactivated product still gets its stock back.
    """
    rows = session.execute(
        text(
            """
            SELECT product_id, location_id, -SUM(quantity) AS to_restore
            FROM stock_movements
            WHERE tenant_id = :t AND source_type = 'sales_order' AND source_id = :o
              AND movement_type = 'sale'
            GROUP BY product_id, location_id
            HAVING SUM(quantity) < 0
            ORDER BY product_id, location_id
            """
        ),
        {"t": tenant_id, "o": order_id},
    ).all()
    for row in rows:
        inventory.record_sourced_movement(
            session,
            tenant_id=tenant_id,
            actor_id=actor_id,
            product_id=row.product_id,
            location_id=row.location_id,
            movement_type=MovementType.RECEIPT,
            quantity=int(row.to_restore),
            reason="Sales order cancelled",
            source_type=SourceType.SALES_ORDER,
            source_id=order_id,
            require_active=False,
        )
    return len(rows)


def cancel_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    key: str,
    can_cancel_confirmed: bool,
    request_id: str | None = None,
) -> OrderOut:
    """Cancel a draft (no stock effect) or a confirmed order (compensating receipts).

    Same key on an already cancelled order returns it unchanged; any other key is a conflict.
    Confirmation history is kept. The caller commits only if this returns.
    """
    order = _lock_for_cancel(session, tenant_id, order_id)
    if order.status == "cancelled":
        if order.cancel_idempotency_key == key:
            return get_order(session, tenant_id, order_id)
        raise OrderAlreadyCancelled
    if order.status == "confirmed" and not can_cancel_confirmed:
        raise CancelNotPermitted
    previous = str(order.status)
    try:
        session.execute(
            text(
                """
                UPDATE sales_orders
                SET status = 'cancelled', cancelled_at = now(), cancelled_by_user_id = :a,
                    cancel_idempotency_key = :k
                WHERE id = :id AND tenant_id = :t
                """
            ),
            {"a": actor_id, "k": key, "id": order_id, "t": tenant_id},
        )
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == _CANCEL_KEY_CONSTRAINT:
            raise IdempotencyKeyConflict from None
        raise
    compensated = 0
    if previous == "confirmed":
        compensated = _compensate_sales(
            session, tenant_id=tenant_id, actor_id=actor_id, order_id=order_id
        )
    write_audit(
        session,
        action="sales_order.cancelled",
        outcome="success",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="sales_order",
        entity_id=str(order_id),
        request_id=request_id,
        details={"previous_status": previous, "compensated_lines": compensated},
    )
    return get_order(session, tenant_id, order_id)


def record_denied_cancel(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    actor_role: str,
    request_id: str | None = None,
) -> None:
    """Audit a refused cancel. Rolls back first, which releases the order row lock."""
    session.rollback()
    with session.begin():
        set_db_context(session, tenant_id=tenant_id, user_id=actor_id)
        write_audit(
            session,
            action="authz.denied",
            outcome="failure",
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            entity_type="sales_order",
            entity_id=str(order_id),
            request_id=request_id,
            details={
                "operation": "sales_order.cancel",
                "required_role": "manager",
                "actual_role": actor_role,
            },
        )
