"""Product demand forecast: MA28, the forecaster chosen by decisions 0007 and 0009.

`ma28` is a pure function over a daily demand series. Building that series from the stock
ledger is a separate step. The ml package is research code and is not imported here.
"""

import math
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.forecasting.schemas import ForecastItem, ForecastPage

WINDOW = 28


def ma28(daily: Sequence[float | None], window: int = WINDOW) -> float | None:
    """Mean demand over the counted days among the last `window` positions of `daily`.

    `None` marks a day that does not count (before the product existed, or a day when a sale
    was impossible because there was no stock). Such a day still occupies its place in the
    window. A counted day with no sales is a real 0. Returns None when no day counts, which
    means "no forecast" and is never turned into 0.
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    counted: list[float] = []
    for value in daily[-window:]:
        if value is None:
            continue
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Daily demand must be finite and not negative, got {value!r}")
        counted.append(float(value))
    if not counted:
        return None
    return sum(counted) / len(counted)


# One statement: a grid of active products x window days. Per product and day it works out the
# units sold, the stock added and the stock at the start of the day (stock before the window
# plus the running sum of earlier days). Cancel receipts are subtracted on the day of the
# original sale. Days are UTC days. Only movements before 00:00 UTC today are read.
_DEMAND_SQL = text(
    """
    WITH days AS (
        SELECT CAST(g.d AS date) AS day
        FROM generate_series(CAST(:first AS date), CAST(:last AS date), interval '1 day')
             AS g(d)
    ),
    prods AS (
        SELECT id FROM products WHERE tenant_id = :t AND is_active
    ),
    mv AS (
        SELECT m.product_id, m.location_id, m.movement_type, m.quantity,
               m.source_type, m.source_id,
               CAST(m.created_at AT TIME ZONE 'UTC' AS date) AS day
        FROM stock_movements m
        WHERE m.tenant_id = :t AND m.created_at < :upto
          AND m.product_id IN (SELECT id FROM prods)
    ),
    first_day AS (
        SELECT product_id, MIN(day) AS day FROM mv GROUP BY product_id
    ),
    before_window AS (
        SELECT product_id, SUM(quantity) AS balance
        FROM mv WHERE day < CAST(:first AS date) GROUP BY product_id
    ),
    daily AS (
        SELECT product_id, day, SUM(quantity) AS net,
               COALESCE(SUM(quantity) FILTER (WHERE quantity > 0), 0) AS added,
               COALESCE(SUM(-quantity) FILTER (WHERE movement_type = 'sale'), 0) AS sold
        FROM mv WHERE day >= CAST(:first AS date) GROUP BY product_id, day
    ),
    sale_day AS (
        SELECT source_id, product_id, location_id, MIN(day) AS day
        FROM mv WHERE movement_type = 'sale' AND source_type = 'sales_order'
        GROUP BY source_id, product_id, location_id
    ),
    reversed AS (
        SELECT r.product_id, s.day, SUM(r.quantity) AS units
        FROM mv r
        JOIN sale_day s ON s.source_id = r.source_id AND s.product_id = r.product_id
                       AND s.location_id = r.location_id
        WHERE r.movement_type = 'receipt' AND r.source_type = 'sales_order'
          AND s.day >= CAST(:first AS date)
        GROUP BY r.product_id, s.day
    ),
    grid AS (
        SELECT p.id AS product_id, d.day,
               COALESCE(b.balance, 0)
                 + COALESCE(SUM(dl.net) OVER (
                       PARTITION BY p.id ORDER BY d.day
                       ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS opening,
               COALESCE(dl.added, 0) AS added,
               COALESCE(dl.sold, 0) AS sold,
               COALESCE(rv.units, 0) AS reversed
        FROM prods p
        CROSS JOIN days d
        LEFT JOIN before_window b ON b.product_id = p.id
        LEFT JOIN daily dl ON dl.product_id = p.id AND dl.day = d.day
        LEFT JOIN reversed rv ON rv.product_id = p.id AND rv.day = d.day
    )
    SELECT g.product_id, g.day,
           (f.day IS NOT NULL AND g.day >= f.day
            AND (g.opening > 0 OR g.added > 0 OR g.sold > 0)) AS counted,
           g.sold - g.reversed AS demand
    FROM grid g
    LEFT JOIN first_day f ON f.product_id = g.product_id
    ORDER BY g.product_id, g.day
    """
)


def daily_demand(
    session: Session, tenant_id: uuid.UUID, today: date, window: int = WINDOW
) -> dict[uuid.UUID, list[float | None]]:
    """Daily demand per active product for the `window` complete UTC days before `today`.

    Each series runs oldest first. Demand is the units sold across all locations minus the
    receipts that cancelled those sales, taken on the day of the original sale. A day is None
    (not counted) when it is before the product's first movement, or when the stock was 0 at
    the start of the day, none was added and nothing sold, so a sale was impossible. Every
    other day counts, and a counted day with no sales is a real 0. Runs under the caller's
    tenant context (RLS applies). Never commits.
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    rows = session.execute(
        _DEMAND_SQL,
        {
            "t": tenant_id,
            "first": today - timedelta(days=window),
            "last": today - timedelta(days=1),
            "upto": datetime.combine(today, time.min, tzinfo=UTC),
        },
    ).all()
    result: dict[uuid.UUID, list[float | None]] = {}
    for row in rows:
        result.setdefault(row.product_id, []).append(float(row.demand) if row.counted else None)
    return result


def forecast_page(
    session: Session, tenant_id: uuid.UUID, today: date, *, limit: int, offset: int
) -> ForecastPage:
    """One page of active products (ordered by SKU, then id) with their MA28 forecast.

    The forecast is the mean daily demand over the counted days of the last 28 complete UTC
    days before `today`. It is None when no day counts. `counted_days` is how many did.
    Runs under the caller's tenant context (RLS applies). Never commits.
    """
    params = {"t": tenant_id}
    total = session.execute(
        text("SELECT count(*) FROM products WHERE tenant_id = :t AND is_active"), params
    ).scalar_one()
    products = session.execute(
        text(
            "SELECT id, sku, name FROM products WHERE tenant_id = :t AND is_active "
            "ORDER BY sku, id LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    ).all()
    demand = daily_demand(session, tenant_id, today)
    items = []
    for product in products:
        series = demand.get(product.id, [None] * WINDOW)
        items.append(
            ForecastItem(
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                daily_forecast=ma28(series),
                counted_days=sum(1 for value in series if value is not None),
            )
        )
    return ForecastPage(
        as_of=today, window_days=WINDOW, items=items, total=int(total), limit=limit, offset=offset
    )
