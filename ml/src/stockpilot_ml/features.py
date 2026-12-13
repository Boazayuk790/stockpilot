"""Lag, rolling and calendar features for a 28-day-ahead forecast.

Every sales-based feature for target day t reads day t-28 or earlier, so all days of a
28-day window can be predicted from the same forecast origin. Calendar fields describe day t
itself, because they are published in advance. Unavailable history is NaN, never zero.
"""

import numpy as np
import pandas as pd

from stockpilot_ml.eda import day_columns

HORIZON = 28
LAGS = (28, 35, 42)
WINDOWS = (7, 28)
# The furthest a feature reaches back from its target day.
LOOKBACK = max(max(LAGS), HORIZON + max(WINDOWS) - 1)


def build_features(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    calendar: pd.DataFrame,
    target_days: list[str],
) -> pd.DataFrame:
    """One row per series and requested day, ordered by series, then by the requested days."""
    days = day_columns(sales)
    n_days = len(days)
    if days != [f"d_{n}" for n in range(1, n_days + 1)]:
        raise ValueError("Sales day columns must be contiguous from d_1")
    if list(mask.index) != list(sales["id"]) or not set(days) <= set(mask.columns):
        raise ValueError("mask must have the same series order and day columns as sales")

    by_day = calendar.set_index("d")
    unknown = [day for day in target_days if day not in by_day.index]
    if unknown:
        raise ValueError(f"Day {unknown[0]} is not in the calendar")
    targets = [int(day[2:]) for day in target_days]
    if max(targets) > n_days + HORIZON:
        raise ValueError(f"d_{max(targets)} is more than {HORIZON} days after d_{n_days}")

    states = sorted(sales["state_id"].unique())
    missing = [state for state in states if f"snap_{state}" not in by_day.columns]
    if missing:
        raise ValueError(f"Unknown state {missing[0]}: calendar has no snap_{missing[0]}")

    # Read only the days some feature can use, to keep memory down.
    first = max(1, min(targets) - LOOKBACK)
    last = max(0, min(n_days, max(targets) - HORIZON))
    used = days[first - 1 : last]
    history = np.where(mask[used].to_numpy(dtype=bool), sales[used].to_numpy(dtype=float), np.nan)

    shape = (len(sales), len(targets))
    columns: dict[str, np.ndarray] = {}
    for lag in LAGS:
        values = np.full(shape, np.nan)
        for position, target in enumerate(targets):
            source = target - lag
            if first <= source <= last:
                values[:, position] = history[:, source - first]
        columns[f"lag_{lag}"] = values

    for window in WINDOWS:
        means = np.full(shape, np.nan)
        counts = np.zeros(shape, dtype=np.int64)
        for position, target in enumerate(targets):
            end = target - HORIZON
            start = max(first, end - window + 1)
            if end < start:
                continue
            values = history[:, start - first : end - first + 1]
            available = ~np.isnan(values)
            count = available.sum(axis=1)
            total = np.where(available, values, 0.0).sum(axis=1)
            np.divide(total, count, out=means[:, position], where=count > 0)
            counts[:, position] = count
        columns[f"rolling_mean_{window}"] = means
        columns[f"rolling_count_{window}"] = counts

    wanted = by_day.loc[target_days]
    for name in ("wday", "month"):
        columns[name] = np.tile(wanted[name].to_numpy(), (len(sales), 1))
    has_event = wanted["event_name_1"].notna() | wanted["event_name_2"].notna()
    columns["has_event"] = np.tile(has_event.to_numpy(dtype=np.int64), (len(sales), 1))

    snap_by_state = wanted[[f"snap_{state}" for state in states]].to_numpy().T
    columns["snap"] = snap_by_state[pd.Index(states).get_indexer(sales["state_id"])]

    keys = {
        "id": np.repeat(sales["id"].to_numpy(), len(targets)),
        "d": np.tile(np.array(target_days, dtype=object), len(sales)),
    }
    return pd.DataFrame(keys | {name: values.ravel() for name, values in columns.items()})
