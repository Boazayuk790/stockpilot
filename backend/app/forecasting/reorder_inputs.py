"""Inputs of the reorder suggestion (decision 0011), one page of active products at a time."""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ReorderInput:
    product_id: uuid.UUID
    sku: str
    name: str
    on_hand: int
    incoming: int
    has_supplier: bool
    lead_time_days: int | None


# Stock and order lines are each summed on their own before joining. Joining the two raw tables
# would repeat rows and inflate both sums. An inactive supplier does not join, so it counts as
# no supplier and its lead time is not reported.
_INPUTS_SQL = text(
    """
    WITH page AS (
        SELECT id, sku, name, supplier_id FROM products
        WHERE tenant_id = :t AND is_active
        ORDER BY sku, id LIMIT :limit OFFSET :offset
    ),
    stock AS (
        SELECT product_id, SUM(quantity) AS units FROM stock_movements
        WHERE tenant_id = :t AND product_id IN (SELECT id FROM page)
        GROUP BY product_id
    ),
    incoming AS (
        SELECT i.product_id, SUM(i.quantity - i.received_quantity) AS units
        FROM purchase_order_items i
        JOIN purchase_orders o ON o.tenant_id = i.tenant_id AND o.id = i.purchase_order_id
        WHERE i.tenant_id = :t AND o.status IN ('ordered', 'partially_received')
          AND i.product_id IN (SELECT id FROM page)
        GROUP BY i.product_id
    )
    SELECT p.id, p.sku, p.name,
           COALESCE(s.units, 0) AS on_hand,
           COALESCE(n.units, 0) AS incoming,
           sup.id IS NOT NULL AS has_supplier,
           sup.lead_time_days
    FROM page p
    LEFT JOIN stock s ON s.product_id = p.id
    LEFT JOIN incoming n ON n.product_id = p.id
    LEFT JOIN suppliers sup
           ON sup.tenant_id = :t AND sup.id = p.supplier_id AND sup.is_active
    ORDER BY p.sku, p.id
    """
)


def reorder_inputs(
    session: Session, tenant_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[ReorderInput], int]:
    """The page (ordered by SKU, then id) and the total number of active products.

    Runs under the caller's tenant context (RLS applies). Never commits.
    """
    total = session.execute(
        text("SELECT count(*) FROM products WHERE tenant_id = :t AND is_active"), {"t": tenant_id}
    ).scalar_one()
    rows = session.execute(_INPUTS_SQL, {"t": tenant_id, "limit": limit, "offset": offset}).all()
    items = [
        ReorderInput(
            product_id=row.id,
            sku=row.sku,
            name=row.name,
            on_hand=int(row.on_hand),
            incoming=int(row.incoming),
            has_supplier=row.has_supplier,
            lead_time_days=row.lead_time_days,
        )
        for row in rows
    ]
    return items, int(total)
