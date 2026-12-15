"""Exploratory RMSSE by segment. Read-only: it scores saved forecasts and trains nothing.

Results from here must never change the frozen candidates, routing rule or thresholds
(decision 0006, Step 1).
"""

import numpy as np

from stockpilot_ml.metrics import rmsse_per_series


def segment_rmsse(actual, forecasts, cells, train, train_mask, groups) -> dict:
    """Mean per-series RMSSE of each forecast within each group, on the given cells.

    `groups` maps a name to a boolean vector over series. Series with an undefined scale or
    no scored cell are skipped, and `series` counts the ones that were used.
    """
    actual = np.asarray(actual, dtype=float)
    cells = np.asarray(cells, dtype=bool)
    n_series = actual.shape[0]
    for name, select in groups.items():
        if np.asarray(select).shape != (n_series,):
            raise ValueError(f"group {name} must have one flag per series ({n_series})")
    per_series = {
        name: rmsse_per_series(actual, np.nan_to_num(f, nan=0.0), cells, train, train_mask)
        for name, f in forecasts.items()
    }
    result = {}
    for group, select in groups.items():
        select = np.asarray(select, dtype=bool)
        result[group] = {}
        for name, values in per_series.items():
            defined = values[select][~np.isnan(values[select])]
            result[group][name] = {
                "rmsse": float(defined.mean()) if defined.size else float("nan"),
                "series": int(defined.size),
            }
    return result


def mean_over_windows(per_window: list[dict]) -> dict:
    """Equal-weight mean over windows of each group's RMSSE, ignoring NaN windows."""
    result = {}
    for group in per_window[0]:
        result[group] = {}
        for name in per_window[0][group]:
            values = np.array([w[group][name]["rmsse"] for w in per_window], dtype=float)
            values = values[~np.isnan(values)]
            result[group][name] = float(values.mean()) if values.size else float("nan")
    return result
