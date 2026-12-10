import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import MovementType
from app.models.inventory import SourceType


class InventoryError(Exception):
    pass


class UnknownReference(InventoryError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class InactiveReference(InventoryError):
    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class InsufficientStock(InventoryError):
    pass


class IdempotencyConflict(InventoryError):
    pass


@dataclass(frozen=True)
class Movement:
    id: uuid.UUID
    product_id: uuid.UUID
    location_id: uuid.UUID
    movement_type: str
    quantity: int
    reason: str | None
    transfer_id: uuid.UUID | None
    actor_user_id: uuid.UUID
    created_at: datetime
    balance: int


def _movement(row: Any, balance: int) -> Movement:
    return Movement(
        id=row.id,
        product_id=row.product_id,
        location_id=row.location_id,
        movement_type=row.movement_type,
        quantity=row.quantity,
        reason=row.reason,
        transfer_id=row.transfer_id,
        actor_user_id=row.actor_user_id,
        created_at=row.created_at,
        balance=balance,
    )


def _lock_key(session: Session, tenant_id: uuid.UUID, key: str) -> None:
    """Serializes requests that share an idempotency key. Released at commit or rollback."""
    session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "concat_ws('/', 'idem', CAST(:t AS text), CAST(:k AS text)), 0))"
        ),
        {"t": tenant_id, "k": key},
    )


def _find_by_key(session: Session, tenant_id: uuid.UUID, key: str) -> Any:
    return session.execute(
        text(
            """
            SELECT id, product_id, location_id, movement_type, quantity, reason, transfer_id,
                   actor_user_id, created_at
            FROM stock_movements WHERE tenant_id = :t AND idempotency_key = :k
            """
        ),
        {"t": tenant_id, "k": key},
    ).one_or_none()


def _balance(session: Session, tenant_id: uuid.UUID, product_id: uuid.UUID, loc: uuid.UUID) -> int:
    return int(
        session.execute(
            text(
                "SELECT COALESCE(SUM(quantity), 0) FROM stock_movements "
                "WHERE tenant_id = :t AND product_id = :p AND location_id = :l"
            ),
            {"t": tenant_id, "p": product_id, "l": loc},
        ).scalar_one()
    )


def _require_active(
    session: Session, tenant_id: uuid.UUID, product_id: uuid.UUID, locations: list[uuid.UUID]
) -> None:
    active = session.execute(
        text("SELECT is_active FROM products WHERE id = :id AND tenant_id = :t"),
        {"id": product_id, "t": tenant_id},
    ).scalar_one_or_none()
    if active is None:
        raise UnknownReference("product")
    if not active:
        raise InactiveReference("product")
    for location_id in locations:
        active = session.execute(
            text("SELECT is_active FROM locations WHERE id = :id AND tenant_id = :t"),
            {"id": location_id, "t": tenant_id},
        ).scalar_one_or_none()
        if active is None:
            raise UnknownReference("location")
        if not active:
            raise InactiveReference("location")


def _insert(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    product_id: uuid.UUID,
    location_id: uuid.UUID,
    movement_type: MovementType,
    quantity: int,
    reason: str | None,
    key: str | None,
    transfer_id: uuid.UUID | None,
    source_type: SourceType | None = None,
    source_id: uuid.UUID | None = None,
) -> Any:
    try:
        return session.execute(
            text(
                """
                INSERT INTO stock_movements
                  (id, tenant_id, product_id, location_id, movement_type, quantity, reason,
                   idempotency_key, transfer_id, actor_user_id, source_type, source_id)
                VALUES (:id, :t, :p, :l, :m, :q, :r, :k, :x, :a, :st, :si)
                RETURNING id, product_id, location_id, movement_type, quantity, reason,
                          transfer_id, actor_user_id, created_at
                """
            ),
            {
                "id": uuid.uuid4(),
                "t": tenant_id,
                "p": product_id,
                "l": location_id,
                "m": movement_type.value,
                "q": quantity,
                "r": reason,
                "k": key,
                "x": transfer_id,
                "a": actor_id,
                "st": source_type.value if source_type else None,
                "si": source_id,
            },
        ).one()
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == "stock_non_negative":
            raise InsufficientStock from None
        raise


def record_movement(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    product_id: uuid.UUID,
    location_id: uuid.UUID,
    movement_type: MovementType,
    quantity: int,
    reason: str | None,
    key: str,
) -> tuple[Movement, bool]:
    """quantity is signed. Returns (movement, replayed). The caller commits."""
    _lock_key(session, tenant_id, key)
    existing = _find_by_key(session, tenant_id, key)
    if existing is not None:
        same = (
            existing.product_id == product_id
            and existing.location_id == location_id
            and existing.movement_type == movement_type.value
            and existing.quantity == quantity
            and existing.transfer_id is None
        )
        if not same:
            raise IdempotencyConflict
        return _movement(existing, _balance(session, tenant_id, product_id, location_id)), True

    _require_active(session, tenant_id, product_id, [location_id])
    row = _insert(
        session,
        tenant_id=tenant_id,
        actor_id=actor_id,
        product_id=product_id,
        location_id=location_id,
        movement_type=movement_type,
        quantity=quantity,
        reason=reason,
        key=key,
        transfer_id=None,
    )
    return _movement(row, _balance(session, tenant_id, product_id, location_id)), False


def record_transfer(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    product_id: uuid.UUID,
    from_location_id: uuid.UUID,
    to_location_id: uuid.UUID,
    quantity: int,
    reason: str | None,
    key: str,
) -> tuple[Movement, Movement, bool]:
    """Two ledger rows in one transaction. Only the outbound row carries the key."""
    _lock_key(session, tenant_id, key)
    existing = _find_by_key(session, tenant_id, key)
    if existing is not None:
        partner = None
        if existing.transfer_id is not None:
            partner = session.execute(
                text(
                    """
                    SELECT id, product_id, location_id, movement_type, quantity, reason,
                           transfer_id, actor_user_id, created_at
                    FROM stock_movements
                    WHERE tenant_id = :t AND transfer_id = :x AND movement_type = 'transfer_in'
                    """
                ),
                {"t": tenant_id, "x": existing.transfer_id},
            ).one_or_none()
        same = (
            partner is not None
            and existing.movement_type == MovementType.TRANSFER_OUT.value
            and existing.product_id == product_id
            and existing.location_id == from_location_id
            and partner.location_id == to_location_id
            and existing.quantity == -quantity
        )
        if not same or partner is None:
            raise IdempotencyConflict
        out = _movement(existing, _balance(session, tenant_id, product_id, from_location_id))
        inbound = _movement(partner, _balance(session, tenant_id, product_id, to_location_id))
        return out, inbound, True

    _require_active(session, tenant_id, product_id, [from_location_id, to_location_id])
    transfer_id = uuid.uuid4()
    common: dict[str, Any] = {
        "tenant_id": tenant_id,
        "actor_id": actor_id,
        "product_id": product_id,
        "reason": reason,
        "transfer_id": transfer_id,
    }
    out_row = _insert(
        session,
        **common,
        location_id=from_location_id,
        movement_type=MovementType.TRANSFER_OUT,
        quantity=-quantity,
        key=key,
    )
    in_row = _insert(
        session,
        **common,
        location_id=to_location_id,
        movement_type=MovementType.TRANSFER_IN,
        quantity=quantity,
        key=None,
    )
    return (
        _movement(out_row, _balance(session, tenant_id, product_id, from_location_id)),
        _movement(in_row, _balance(session, tenant_id, product_id, to_location_id)),
        False,
    )


def record_sourced_movement(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    product_id: uuid.UUID,
    location_id: uuid.UUID,
    movement_type: MovementType,
    quantity: int,
    reason: str | None,
    source_type: SourceType,
    source_id: uuid.UUID,
    require_active: bool = True,
) -> Movement:
    """One ledger row linked to a business document (a sales order, a purchase receipt).

    quantity is signed. There is no idempotency key: the document owns idempotency, and the
    ledger rows it produces carry none. The caller commits, so a failure on any later line
    rolls back every earlier one. Raises InsufficientStock, UnknownReference or
    InactiveReference.
    Pass require_active=False only for compensating entries, which must reverse a sale even
    if the product or location has been deactivated since.
    """
    if require_active:
        _require_active(session, tenant_id, product_id, [location_id])
    row = _insert(
        session,
        tenant_id=tenant_id,
        actor_id=actor_id,
        product_id=product_id,
        location_id=location_id,
        movement_type=movement_type,
        quantity=quantity,
        reason=reason,
        key=None,
        transfer_id=None,
        source_type=source_type,
        source_id=source_id,
    )
    return _movement(row, _balance(session, tenant_id, product_id, location_id))
