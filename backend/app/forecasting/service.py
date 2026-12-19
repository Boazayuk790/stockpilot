"""Product demand forecast: MA28, the forecaster chosen by decisions 0007 and 0009.

`ma28` is a pure function over a daily demand series. Building that series from the stock
ledger is a separate step. The ml package is research code and is not imported here.
"""

import math
from collections.abc import Sequence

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
