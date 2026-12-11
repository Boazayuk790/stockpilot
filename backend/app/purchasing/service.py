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
from app.purchasing.schemas import (
    PurchaseItemOut,
    PurchaseOrderOut,
    PurchaseOrderPage,
    PurchaseOrderSummary,
    PurchaseReceiptOut,
    ReceiptLineOut,
)


class PurchaseError(Exception):
    pass


class PurchaseOrderNotFound(PurchaseError):
    pass


class PurchaseItemNotFound(PurchaseError):
    pass


class PurchaseOrderNotDraft(PurchaseError):
    pass


class UnknownReference(PurchaseError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class InactiveReference(PurchaseError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


_ACTIVE_SQL = {
    "product": "SELECT is_active FROM products WHERE id = :id AND tenant_id = :t",
    "supplier": "SELECT is_active FROM suppliers WHERE id = :id AND tenant_id = :t",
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


def _lock_draft(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> None:
    """Row lock serializes edits against placing, receiving and cancelling."""
    status = session.execute(
        text("SELECT status FROM purchase_orders WHERE id = :id AND tenant_id = :t FOR UPDATE"),
        {"id": order_id, "t": tenant_id},
    ).scalar_one_or_none()
    if status is None:
        raise PurchaseOrderNotFound
    if status != "draft":
        raise PurchaseOrderNotDraft


def get_order(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> PurchaseOrderOut:
    header = session.execute(
        text(
            """
            SELECT o.id, o.status, o.supplier_id, s.name AS supplier_name, o.currency,
                   o.expected_date, o.note, o.created_by_user_id, o.created_at, o.ordered_at
            FROM purchase_orders o
            JOIN suppliers s ON s.id = o.supplier_id AND s.tenant_id = o.tenant_id
            WHERE o.id = :id AND o.tenant_id = :t
            """
        ),
        {"id": order_id, "t": tenant_id},
    ).one_or_none()
    if header is None:
        raise PurchaseOrderNotFound
    rows = session.execute(
        text(
            """
            SELECT i.id, i.product_id, p.sku, p.name, i.quantity, i.unit_cost,
                   i.received_quantity, i.line_total
            FROM purchase_order_items i
            JOIN products p ON p.id = i.product_id AND p.tenant_id = i.tenant_id
            WHERE i.purchase_order_id = :id AND i.tenant_id = :t
            ORDER BY p.sku, i.id
            """
        ),
        {"id": order_id, "t": tenant_id},
    ).all()
    items = [PurchaseItemOut.model_validate(r._mapping) for r in rows]
    # Python ints are arbitrary precision: a bigint SUM could overflow on a huge order.
    return PurchaseOrderOut(**header._mapping, items=items, total=sum(i.line_total for i in items))


def create_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    supplier_id: uuid.UUID,
    expected_date: Any,
    note: str | None,
) -> PurchaseOrderOut:
    _require_active(session, "supplier", tenant_id, supplier_id)
    currency = session.execute(
        text("SELECT currency FROM tenants WHERE id = :t"), {"t": tenant_id}
    ).scalar_one()
    order_id = session.execute(
        text(
            """
            INSERT INTO purchase_orders
              (tenant_id, supplier_id, currency, expected_date, note, created_by_user_id)
            VALUES (:t, :s, :cur, :d, :n, :a) RETURNING id
            """
        ),
        {
            "t": tenant_id,
            "s": supplier_id,
            "cur": currency,
            "d": expected_date,
            "n": note,
            "a": actor_id,
        },
    ).scalar_one()
    return get_order(session, tenant_id, order_id)


def update_order(
    session: Session, *, tenant_id: uuid.UUID, order_id: uuid.UUID, changes: dict[str, Any]
) -> PurchaseOrderOut:
    _lock_draft(session, tenant_id, order_id)
    if "supplier_id" in changes:
        _require_active(session, "supplier", tenant_id, changes["supplier_id"])
    if changes:
        session.execute(
            text(
                """
                UPDATE purchase_orders SET
                  supplier_id = CASE WHEN :set_supplier
                                     THEN CAST(:supplier AS uuid) ELSE supplier_id END,
                  expected_date = CASE WHEN :set_date
                                       THEN CAST(:expected AS date) ELSE expected_date END,
                  note = CASE WHEN :set_note THEN CAST(:note AS text) ELSE note END
                WHERE id = :id AND tenant_id = :t
                """
            ),
            {
                "set_supplier": "supplier_id" in changes,
                "supplier": changes.get("supplier_id"),
                "set_date": "expected_date" in changes,
                "expected": changes.get("expected_date"),
                "set_note": "note" in changes,
                "note": changes.get("note"),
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
    unit_cost: int,
) -> PurchaseOrderOut:
    """Add or replace a line. Items have no UPDATE grant, so replace is delete + insert."""
    _lock_draft(session, tenant_id, order_id)
    _require_active(session, "product", tenant_id, product_id)
    session.execute(
        text(
            "DELETE FROM purchase_order_items "
            "WHERE tenant_id = :t AND purchase_order_id = :o AND product_id = :p"
        ),
        {"t": tenant_id, "o": order_id, "p": product_id},
    )
    session.execute(
        text(
            """
            INSERT INTO purchase_order_items
              (tenant_id, purchase_order_id, product_id, quantity, unit_cost)
            VALUES (:t, :o, :p, :q, :c)
            """
        ),
        {"t": tenant_id, "o": order_id, "p": product_id, "q": quantity, "c": unit_cost},
    )
    return get_order(session, tenant_id, order_id)


def remove_item(
    session: Session, *, tenant_id: uuid.UUID, order_id: uuid.UUID, product_id: uuid.UUID
) -> PurchaseOrderOut:
    _lock_draft(session, tenant_id, order_id)
    deleted = session.execute(
        text(
            "DELETE FROM purchase_order_items "
            "WHERE tenant_id = :t AND purchase_order_id = :o AND product_id = :p RETURNING id"
        ),
        {"t": tenant_id, "o": order_id, "p": product_id},
    ).one_or_none()
    if deleted is None:
        raise PurchaseItemNotFound
    return get_order(session, tenant_id, order_id)


def list_orders(
    session: Session, *, tenant_id: uuid.UUID, status: str | None, limit: int, offset: int
) -> PurchaseOrderPage:
    params = {"t": tenant_id, "status": status}
    total = session.execute(
        text(
            """
            SELECT count(*) FROM purchase_orders
            WHERE tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
            """
        ),
        params,
    ).scalar_one()
    rows = session.execute(
        text(
            """
            SELECT o.id, o.status, o.supplier_id, s.name AS supplier_name, o.currency,
                   o.expected_date, o.created_at, o.ordered_at,
                   count(i.id) AS item_count,
                   COALESCE(SUM(CAST(i.line_total AS numeric)), 0) AS total
            FROM purchase_orders o
            JOIN suppliers s ON s.id = o.supplier_id AND s.tenant_id = o.tenant_id
            LEFT JOIN purchase_order_items i
              ON i.purchase_order_id = o.id AND i.tenant_id = o.tenant_id
            WHERE o.tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR o.status = CAST(:status AS text))
            GROUP BY o.id, s.name
            ORDER BY o.created_at DESC, o.id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    return PurchaseOrderPage(
        items=[
            PurchaseOrderSummary(
                **{**r._mapping, "total": int(r.total), "item_count": int(r.item_count)}
            )
            for r in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
    )


class PurchaseOrderEmpty(PurchaseError):
    pass


class PurchaseOrderAlreadyCancelled(PurchaseError):
    pass


class PurchaseOrderHasReceipts(PurchaseError):
    pass


class PurchaseOrderNotOrderable(PurchaseError):
    pass


class CancelNotPermitted(PurchaseError):
    pass


def _lock_status(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> str:
    """Row lock that serializes place, cancel, edits and (later) receiving."""
    status = session.execute(
        text("SELECT status FROM purchase_orders WHERE id = :id AND tenant_id = :t FOR UPDATE"),
        {"id": order_id, "t": tenant_id},
    ).scalar_one_or_none()
    if status is None:
        raise PurchaseOrderNotFound
    return str(status)


def place_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    request_id: str | None = None,
) -> PurchaseOrderOut:
    """draft -> ordered. The order needs at least one item and an active supplier."""
    if _lock_status(session, tenant_id, order_id) != "draft":
        raise PurchaseOrderNotDraft
    supplier_id = session.execute(
        text("SELECT supplier_id FROM purchase_orders WHERE id = :id AND tenant_id = :t"),
        {"id": order_id, "t": tenant_id},
    ).scalar_one()
    _require_active(session, "supplier", tenant_id, supplier_id)
    items = session.execute(
        text(
            "SELECT count(*) FROM purchase_order_items "
            "WHERE tenant_id = :t AND purchase_order_id = :o"
        ),
        {"t": tenant_id, "o": order_id},
    ).scalar_one()
    if int(items) == 0:
        raise PurchaseOrderEmpty
    session.execute(
        text(
            "UPDATE purchase_orders SET status = 'ordered', ordered_at = now() "
            "WHERE id = :id AND tenant_id = :t"
        ),
        {"id": order_id, "t": tenant_id},
    )
    write_audit(
        session,
        action="purchase_order.placed",
        outcome="success",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="purchase_order",
        entity_id=str(order_id),
        request_id=request_id,
        details={"item_count": int(items)},
    )
    return get_order(session, tenant_id, order_id)


def cancel_order(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    can_cancel_ordered: bool,
    request_id: str | None = None,
) -> PurchaseOrderOut:
    """Cancel a draft, or an ordered order with nothing received. Never reverses stock."""
    status = _lock_status(session, tenant_id, order_id)
    if status == "cancelled":
        raise PurchaseOrderAlreadyCancelled
    if status in ("partially_received", "received"):
        raise PurchaseOrderHasReceipts
    received = session.execute(
        text(
            "SELECT COALESCE(SUM(received_quantity), 0) FROM purchase_order_items "
            "WHERE tenant_id = :t AND purchase_order_id = :o"
        ),
        {"t": tenant_id, "o": order_id},
    ).scalar_one()
    if int(received) > 0:
        raise PurchaseOrderHasReceipts
    if status == "ordered" and not can_cancel_ordered:
        raise CancelNotPermitted
    session.execute(
        text("UPDATE purchase_orders SET status = 'cancelled' WHERE id = :id AND tenant_id = :t"),
        {"id": order_id, "t": tenant_id},
    )
    write_audit(
        session,
        action="purchase_order.cancelled",
        outcome="success",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="purchase_order",
        entity_id=str(order_id),
        request_id=request_id,
        details={"previous_status": status},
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
            entity_type="purchase_order",
            entity_id=str(order_id),
            request_id=request_id,
            details={
                "operation": "purchase_order.cancel",
                "required_role": "manager",
                "actual_role": actor_role,
            },
        )


class PurchaseOrderNotReceivable(PurchaseError):
    pass


class IdempotencyKeyConflict(PurchaseError):
    pass


class ProductNotOnOrder(PurchaseError):
    def __init__(self, product_id: uuid.UUID) -> None:
        super().__init__(str(product_id))
        self.product_id = product_id


class OverReceived(PurchaseError):
    def __init__(self, product_id: uuid.UUID) -> None:
        super().__init__(str(product_id))
        self.product_id = product_id


_RECEIPT_KEY_CONSTRAINT = "uq_purchase_receipts_tenant_id_idempotency_key"
_RECEIVED_CHECK = "ck_purchase_order_items_received_within_ordered"


def _constraint(exc: IntegrityError) -> str:
    diag = getattr(exc.orig, "diag", None)
    return str(getattr(diag, "constraint_name", "") or "")


def get_receipt(
    session: Session, tenant_id: uuid.UUID, receipt_id: uuid.UUID
) -> PurchaseReceiptOut:
    header = session.execute(
        text(
            """
            SELECT r.id, r.purchase_order_id, o.status AS order_status, r.location_id,
                   r.received_by_user_id, r.created_at
            FROM purchase_receipts r
            JOIN purchase_orders o ON o.id = r.purchase_order_id AND o.tenant_id = r.tenant_id
            WHERE r.id = :id AND r.tenant_id = :t
            """
        ),
        {"id": receipt_id, "t": tenant_id},
    ).one()
    rows = session.execute(
        text(
            """
            SELECT i.product_id, p.sku, p.name, l.quantity
            FROM purchase_receipt_lines l
            JOIN purchase_order_items i
              ON i.id = l.purchase_order_item_id AND i.tenant_id = l.tenant_id
            JOIN products p ON p.id = i.product_id AND p.tenant_id = i.tenant_id
            WHERE l.receipt_id = :id AND l.tenant_id = :t
            ORDER BY p.sku, i.product_id
            """
        ),
        {"id": receipt_id, "t": tenant_id},
    ).all()
    return PurchaseReceiptOut(
        **header._mapping, lines=[ReceiptLineOut.model_validate(r._mapping) for r in rows]
    )


def receive_goods(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    order_id: uuid.UUID,
    location_id: uuid.UUID,
    lines: list[tuple[uuid.UUID, int]],
    key: str,
    request_id: str | None = None,
) -> tuple[PurchaseReceiptOut, bool]:
    """Receive goods against an order in one transaction. Returns (receipt, replayed).

    Every line is validated before the first write, and the caller commits only if this
    returns. Same key and same request returns the original receipt; any other use of the key
    is a conflict. Replays are answered before the status check, so they survive the order
    becoming fully received.
    """
    status = _lock_status(session, tenant_id, order_id)
    requested = dict(lines)
    existing = session.execute(
        text(
            "SELECT id, purchase_order_id, location_id FROM purchase_receipts "
            "WHERE tenant_id = :t AND idempotency_key = :k"
        ),
        {"t": tenant_id, "k": key},
    ).one_or_none()
    if existing is not None:
        if existing.purchase_order_id != order_id or existing.location_id != location_id:
            raise IdempotencyKeyConflict
        previous = get_receipt(session, tenant_id, existing.id)
        if {line.product_id: line.quantity for line in previous.lines} != requested:
            raise IdempotencyKeyConflict
        return previous, True

    if status not in ("ordered", "partially_received"):
        raise PurchaseOrderNotReceivable
    _require_active(session, "location", tenant_id, location_id)
    items = {
        row.product_id: row
        for row in session.execute(
            text(
                """
                SELECT id, product_id, quantity, received_quantity
                FROM purchase_order_items
                WHERE tenant_id = :t AND purchase_order_id = :o
                ORDER BY product_id FOR UPDATE
                """
            ),
            {"t": tenant_id, "o": order_id},
        ).all()
    }
    ordered_lines = sorted(requested.items())
    for product_id, quantity in ordered_lines:
        item = items.get(product_id)
        if item is None:
            raise ProductNotOnOrder(product_id)
        if quantity > item.quantity - item.received_quantity:
            raise OverReceived(product_id)

    receipt_id = uuid.uuid4()
    try:
        session.execute(
            text(
                """
                INSERT INTO purchase_receipts
                  (id, tenant_id, purchase_order_id, location_id, idempotency_key,
                   received_by_user_id)
                VALUES (:id, :t, :o, :l, :k, :a)
                """
            ),
            {
                "id": receipt_id,
                "t": tenant_id,
                "o": order_id,
                "l": location_id,
                "k": key,
                "a": actor_id,
            },
        )
    except IntegrityError as exc:
        if _constraint(exc) == _RECEIPT_KEY_CONSTRAINT:
            raise IdempotencyKeyConflict from None
        raise
    for product_id, quantity in ordered_lines:
        item = items[product_id]
        session.execute(
            text(
                """
                INSERT INTO purchase_receipt_lines
                  (tenant_id, receipt_id, purchase_order_item_id, quantity)
                VALUES (:t, :r, :i, :q)
                """
            ),
            {"t": tenant_id, "r": receipt_id, "i": item.id, "q": quantity},
        )
        # Goods that arrived are received even if the product was deactivated since.
        inventory.record_sourced_movement(
            session,
            tenant_id=tenant_id,
            actor_id=actor_id,
            product_id=product_id,
            location_id=location_id,
            movement_type=MovementType.RECEIPT,
            quantity=quantity,
            reason=None,
            source_type=SourceType.PURCHASE_RECEIPT,
            source_id=receipt_id,
            require_active=False,
        )
        try:
            session.execute(
                text(
                    "UPDATE purchase_order_items "
                    "SET received_quantity = received_quantity + :q "
                    "WHERE id = :i AND tenant_id = :t"
                ),
                {"q": quantity, "i": item.id, "t": tenant_id},
            )
        except IntegrityError as exc:
            if _constraint(exc) == _RECEIVED_CHECK:
                raise OverReceived(product_id) from None
            raise

    complete = session.execute(
        text(
            "SELECT bool_and(received_quantity >= quantity) FROM purchase_order_items "
            "WHERE tenant_id = :t AND purchase_order_id = :o"
        ),
        {"t": tenant_id, "o": order_id},
    ).scalar_one()
    new_status = "received" if complete else "partially_received"
    session.execute(
        text("UPDATE purchase_orders SET status = :s WHERE id = :id AND tenant_id = :t"),
        {"s": new_status, "id": order_id, "t": tenant_id},
    )
    write_audit(
        session,
        action="purchase_order.received",
        outcome="success",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="purchase_order",
        entity_id=str(order_id),
        request_id=request_id,
        details={
            "receipt_id": str(receipt_id),
            "line_count": len(ordered_lines),
            "status_after": new_status,
        },
    )
    return get_receipt(session, tenant_id, receipt_id), False
