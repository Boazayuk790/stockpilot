"""Inventory simulation of decision 0008, identical for every forecaster.

Pure functions of arrays. Demand is the observed sales on scored cells. Orders are placed at
the start of window days 1, 8 and 15 and arrive 7 days later. The order on day 22 would
arrive on day 29, after the window, so it cannot affect any metric and is not simulated.
Unmet demand is lost (no backorders). Order-up-to level = forecast demand for the next 14
days + safety stock, and the order is that level minus on-hand stock and stock on order.
On-hand stock at day 1 is the forecaster's own 14-day forecast demand, without safety stock.
"""

import numpy as np

HORIZON = 28
LEAD_TIME = 7
COVER_DAYS = 14
REVIEW_DAYS = (0, 7, 14)  # window days 1, 8 and 15
K_GRID = tuple(0.25 * i for i in range(13))  # 0 to 3.0 in steps of 0.25
FILL_TARGET = 0.95
ORDER_TOLERANCE = 0.2


def error_scale(actual, backcast, cells) -> np.ndarray:
    """Per series, the RMSE of a backcast over the scored cells of the 28 days before the
    origin. 0.0 where there is no usable cell, which means no safety stock."""
    actual = np.asarray(actual, dtype=float)
    backcast = np.asarray(backcast, dtype=float)
    cells = np.asarray(cells, dtype=bool)
    if not (actual.shape == backcast.shape == cells.shape):
        raise ValueError("actual, backcast and cells must have the same shape")
    use = cells & ~np.isnan(backcast)
    counts = use.sum(axis=1)
    squared = np.where(use, (actual - np.nan_to_num(backcast)) ** 2, 0.0).sum(axis=1)
    mean = np.divide(squared, counts, out=np.zeros(len(counts)), where=counts > 0)
    return np.sqrt(mean)


def simulate(actual, forecast, cells, scale, k: float) -> dict:
    """One window, one safety multiplier. Series with no scored cell are left out.

    Returns fill_rate, stockout_days, average_stock (end-of-day stock summed over series,
    divided by 28), demand, series, and orders (series x review days).
    """
    actual = np.asarray(actual, dtype=float)
    forecast = np.asarray(forecast, dtype=float)
    cells = np.asarray(cells, dtype=bool)
    scale = np.asarray(scale, dtype=float)
    if not (actual.shape == forecast.shape == cells.shape) or actual.ndim != 2:
        raise ValueError("actual, forecast and cells must be series x days with one shape")
    if actual.shape[1] != HORIZON:
        raise ValueError(f"Expected {HORIZON} days, got {actual.shape[1]}")
    if scale.shape != (actual.shape[0],):
        raise ValueError("One error scale per series is required")
    if k < 0:
        raise ValueError("The safety multiplier cannot be negative")

    rows = cells.any(axis=1)
    demand = np.where(cells, actual, 0.0)[rows]
    plan = forecast[rows]
    sigma = scale[rows]
    if np.isnan(plan).any():
        raise ValueError("A simulated series has no forecast")
    if np.isnan(sigma).any() or (sigma < 0).any():
        raise ValueError("Error scales must be defined and non-negative")

    n = int(rows.sum())
    safety = k * np.sqrt(COVER_DAYS) * sigma
    on_hand = plan[:, :COVER_DAYS].sum(axis=1)
    pipeline = np.zeros((n, HORIZON + LEAD_TIME))
    orders = np.zeros((n, len(REVIEW_DAYS)))
    stock_total, served, stockout_days = 0.0, 0.0, 0
    for day in range(HORIZON):
        on_hand = on_hand + pipeline[:, day]
        if day in REVIEW_DAYS:
            position = on_hand + pipeline[:, day + 1 :].sum(axis=1)
            target = plan[:, day : day + COVER_DAYS].sum(axis=1) + safety
            order = np.maximum(target - position, 0.0)
            orders[:, REVIEW_DAYS.index(day)] = order
            pipeline[:, day + LEAD_TIME] += order
        stockout_days += int((demand[:, day] > on_hand).sum())
        sold = np.minimum(on_hand, demand[:, day])
        on_hand = on_hand - sold
        served += float(sold.sum())
        stock_total += float(on_hand.sum())
    total_demand = float(demand.sum())
    return {
        "fill_rate": served / total_demand if total_demand > 0 else float("nan"),
        "stockout_days": stockout_days,
        "average_stock": stock_total / HORIZON,
        "demand": total_demand,
        "series": n,
        "orders": orders,
    }


def simulate_grid(actual, forecast, cells, scale, grid=K_GRID) -> list[dict]:
    """The same window on the fixed grid of safety multipliers."""
    return [simulate(actual, forecast, cells, scale, k) for k in grid]


def stock_at_fill_rate(fill_rates, stocks, target: float = FILL_TARGET) -> float:
    """Average stock at the target fill rate, by linear interpolation on the grid.

    NaN if the target is never reached or a fill rate is undefined. No extrapolation: if the
    first grid point already reaches the target, its stock is returned.
    """
    fills = np.asarray(fill_rates, dtype=float)
    stocks = np.asarray(stocks, dtype=float)
    if fills.ndim != 1 or fills.shape != stocks.shape or fills.size == 0:
        raise ValueError("fill_rates and stocks must be non-empty and the same length")
    if np.isnan(fills).any():
        return float("nan")
    reached = np.flatnonzero(fills >= target)
    if reached.size == 0:
        return float("nan")
    i = int(reached[0])
    if i == 0:
        return float(stocks[0])
    weight = (target - fills[i - 1]) / (fills[i] - fills[i - 1])
    return float(stocks[i - 1] + weight * (stocks[i] - stocks[i - 1]))


def order_difference_share(orders, reference, tolerance: float = ORDER_TOLERANCE) -> float:
    """Share of orders that differ from the reference's by more than `tolerance` of it."""
    orders = np.asarray(orders, dtype=float)
    reference = np.asarray(reference, dtype=float)
    if orders.shape != reference.shape:
        raise ValueError("orders and reference must have the same shape")
    if orders.size == 0:
        return float("nan")
    return float((np.abs(orders - reference) > tolerance * reference).mean())
