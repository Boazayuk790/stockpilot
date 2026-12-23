"""Reorder suggestion arithmetic of decision 0011. A pure function: no database, no clock.

The caller supplies the forecast, the stock, the stock on order and the supplier's lead time.
Float noise (0.57 * 100 is 56.99999999999999) must not flip a boundary or add a unit, so the
differences are rounded to 9 decimals before they are compared or rounded up.
"""

import math
from dataclasses import dataclass
from typing import Literal

REVIEW_DAYS = 7
_DECIMALS = 9

Status = Literal["reorder", "ok", "no_suggestion"]
Reason = Literal["no_supplier", "no_lead_time", "no_forecast", "no_demand"]


@dataclass(frozen=True)
class Suggestion:
    status: Status
    reason: Reason | None
    days_of_cover: float | None
    quantity: int | None


def _require_valid(name: str, value: float | None) -> None:
    if value is not None and (not math.isfinite(value) or value < 0):
        raise ValueError(f"{name} must be finite and not negative, got {value!r}")


def suggest(
    *,
    has_supplier: bool,
    lead_time_days: int | None,
    daily_forecast: float | None,
    on_hand: int,
    incoming: int,
    review_days: int = REVIEW_DAYS,
) -> Suggestion:
    """Cover is (on_hand + incoming) / forecast. Reorder when cover <= lead time, and suggest
    ceil(forecast * (lead time + review days) - position), at least 1.

    A missing input gives no suggestion and says which one, in this order: no_supplier,
    no_lead_time, no_forecast, no_demand. Cover is reported whenever the forecast is positive.
    """
    if review_days < 1:
        raise ValueError("review_days must be at least 1")
    _require_valid("on_hand", on_hand)
    _require_valid("incoming", incoming)
    _require_valid("daily_forecast", daily_forecast)
    _require_valid("lead_time_days", lead_time_days)

    position = on_hand + incoming
    cover = position / daily_forecast if daily_forecast else None

    def none(reason: Reason) -> Suggestion:
        return Suggestion("no_suggestion", reason, cover, None)

    if not has_supplier:
        return none("no_supplier")
    if lead_time_days is None:
        return none("no_lead_time")
    if daily_forecast is None:
        return none("no_forecast")
    if daily_forecast == 0:
        return none("no_demand")

    if round(daily_forecast * lead_time_days - position, _DECIMALS) < 0:
        return Suggestion("ok", None, cover, None)
    needed = round(daily_forecast * (lead_time_days + review_days) - position, _DECIMALS)
    return Suggestion("reorder", None, cover, max(1, math.ceil(needed)))
