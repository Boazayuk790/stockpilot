"""Day-by-day simulation of the reorder rules of decision 0013. Arrays are series x days.

The first 28 columns are history and give the first forecast. Stock is in whole units and
unmet demand is lost. The forecast is MA28 of the SIMULATED sales over counted days.
"""

from dataclasses import dataclass

import numpy as np

HISTORY = 28
REVIEW = 7
BUFFER = 3
WARMUP = 28
RULES = ("A", "B", "C", "D", "E")


@dataclass(frozen=True)
class Result:
    demand: np.ndarray  # every array is per series, over the measured days
    lost: np.ndarray
    stock: np.ndarray  # sum of end-of-day stock
    orders: np.ndarray
    lost_days: np.ndarray
    days: int


def _up(values) -> np.ndarray:
    return np.ceil(np.round(values, 9)).astype(np.int64)


def simulate(
    demand,
    on_sale,
    rule: str,
    lead: int = 7,
    warmup: int = WARMUP,
    see_demand: bool = False,
    buffer: float = BUFFER,
    k: float | None = None,
    checks: tuple[int, ...] = (0,),
) -> Result:
    on_sale = np.asarray(on_sale, dtype=bool)
    demand = np.asarray(demand)
    if rule not in RULES or lead < 1:
        raise ValueError("Unknown rule or lead time")
    if checks != (0,) and rule != "B":
        raise ValueError("Other check days are only defined for rule B")
    # the longest gap between check days within the week
    following = checks[1:] + checks[:1]
    review = max((b - a) % REVIEW or REVIEW for a, b in zip(checks, following, strict=True))
    if k is not None and rule != "B":
        raise ValueError("The variable buffer is only defined for rule B")
    if demand.shape != on_sale.shape or demand.ndim != 2 or (demand < 0).any():
        raise ValueError("demand and on_sale must be series x days, demand not negative")
    if demand.shape[1] <= HISTORY + warmup:
        raise ValueError("Not enough days")
    demand = np.where(on_sale, demand, 0).astype(np.int64)
    n, total = demand.shape
    days = total - HISTORY

    counted = np.zeros((n, total), dtype=bool)
    sales = np.zeros((n, total), dtype=np.int64)
    counted[:, :HISTORY] = on_sale[:, :HISTORY]
    sales[:, :HISTORY] = demand[:, :HISTORY]
    window_sum = sales[:, :HISTORY].sum(axis=1)
    window_n = counted[:, :HISTORY].sum(axis=1)
    if (window_n == 0).any():
        raise ValueError("Every series needs a first forecast")
    first = window_sum / window_n
    window_sq = (sales[:, :HISTORY] ** 2).sum(axis=1)

    on_hand = _up(first * (lead + REVIEW + BUFFER))
    on_order = np.zeros(n, dtype=np.int64)
    pipeline = np.zeros((n, days + lead), dtype=np.int64)
    totals = {k: np.zeros(n, dtype=np.int64) for k in ("demand", "lost", "stock", "orders", "days")}

    for day in range(days):
        t = HISTORY + day
        opening = on_hand
        arrived = pipeline[:, day]
        on_hand = on_hand + arrived
        on_order = on_order - arrived
        f = np.divide(window_sum, window_n, out=np.zeros(n), where=window_n > 0)
        position = on_hand + on_order
        check = day % REVIEW in checks
        order = np.zeros(n, dtype=np.int64)
        if rule == "D":
            if check:
                low = position <= _up(first * lead)
                order = np.where(low, _up(first * (lead + REVIEW)), 0)
        elif rule == "A":
            if check:
                low = (f > 0) & (np.round(position - f * lead, 9) <= 0)
                need = np.maximum(_up(f * (lead + REVIEW) - position), 1)
                order = np.where(low, need, 0)
        else:
            cover = lead + (1 if rule == "E" else review) + buffer
            target = _up(f * cover)
            if k is not None:  # exploration only: a buffer that follows how much sales swing
                mean_sq = np.divide(window_sq, window_n, out=np.zeros(n), where=window_n > 0)
                sigma = np.sqrt(np.maximum(mean_sq - f * f, 0.0))
                span = lead + review
                target = _up(f * span + k * sigma * np.sqrt(span))
            due = np.full(n, check or rule == "E")
            if rule == "C":
                due |= np.round(position - f * lead, 9) <= 0
            order = np.where(due & (f > 0) & (position < target), target - position, 0)
        pipeline[:, day + lead] += order
        on_order = on_order + order

        sold = np.minimum(on_hand, demand[:, t])
        on_hand = on_hand - sold
        if see_demand:  # diagnosis only: a real shop cannot see lost sales
            sales[:, t] = demand[:, t]
            counted[:, t] = on_sale[:, t]
        else:
            sales[:, t] = sold
            counted[:, t] = on_sale[:, t] & ((opening > 0) | (arrived > 0) | (sold > 0))
        old = t - HISTORY
        window_sum = window_sum + np.where(counted[:, t], sales[:, t], 0)
        window_sum = window_sum - np.where(counted[:, old], sales[:, old], 0)
        window_sq = window_sq + np.where(counted[:, t], sales[:, t] ** 2, 0)
        window_sq = window_sq - np.where(counted[:, old], sales[:, old] ** 2, 0)
        window_n = window_n + counted[:, t] - counted[:, old]

        if day >= warmup:
            lost = demand[:, t] - sold
            totals["demand"] += demand[:, t]
            totals["lost"] += lost
            totals["stock"] += on_hand
            totals["orders"] += order > 0
            totals["days"] += lost > 0

    return Result(
        demand=totals["demand"],
        lost=totals["lost"],
        stock=totals["stock"],
        orders=totals["orders"],
        lost_days=totals["days"],
        days=days - warmup,
    )


def summarize(result: Result, rows=slice(None)) -> dict[str, float]:
    demand = int(result.demand[rows].sum())
    lost = int(result.lost[rows].sum())
    return {
        "demand": demand,
        "lost": lost,
        "lost_share": lost / demand if demand else float("nan"),
        "average_stock": float(result.stock[rows].sum()) / result.days,
        "orders": int(result.orders[rows].sum()),
        "lost_days": int(result.lost_days[rows].sum()),
    }


def verdicts(m: dict[str, dict[str, float]]) -> dict[str, bool]:
    """The pass marks of decision 0013, for lead time 7."""
    a, b, c, d = (m[k] for k in "ABCD")
    return {
        "B loses at least 25% less than A": b["lost_share"] <= 0.75 * a["lost_share"],
        "B holds at most 35% more stock than A": b["average_stock"] <= 1.35 * a["average_stock"],
        "B loses at most 5% of demand": b["lost_share"] <= 0.05,
        "B loses less than D": b["lost_share"] < d["lost_share"],
        "Warning: C loses at least 10% less than B": c["lost_share"] <= 0.90 * b["lost_share"],
        "Warning: C holds at most 5% more stock than B": (
            c["average_stock"] <= 1.05 * b["average_stock"]
        ),
    }
