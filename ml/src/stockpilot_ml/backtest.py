"""Frozen candidates, scoring mask and coverage report for the hybrid backtest (decision 0006).

Everything here is a pure function of arrays. Candidates read training days only, and routing
uses the last 365 training days. Missing evidence stays NaN and is never filled with zero.
"""

import numpy as np
import pandas as pd

from stockpilot_ml.backtest_gates import N_WINDOWS, check_gates, paired_bootstrap_ci
from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.diagnostics import series_profile
from stockpilot_ml.metrics import bias, mae, rmsse

PROFILE_DAYS = 365
MODEL = "lgbm_past_only"
CANDIDATE_NAMES = (
    "moving_average_14",
    "moving_average_28",
    MODEL,
    "hybrid_a",
    "hybrid_b",
)


def routing_mask(train, train_mask) -> np.ndarray:
    """Series sent to the model: regular demand (ADI < 1.32, at least one sale) in the last
    365 training days. Series with no sales or no history are never routed."""
    profile = series_profile(train, train_mask, days=PROFILE_DAYS)
    return profile["demand"].to_numpy() == "regular"


def build_candidates(train, train_mask, model_forecast) -> dict[str, np.ndarray]:
    """The frozen set. A: model where routed, else MA28. B: model where routed, else MA14."""
    model_forecast = np.asarray(model_forecast, dtype=float)
    horizon = model_forecast.shape[1]
    ma14 = moving_average_forecast(train, train_mask, horizon, window=14)
    ma28 = moving_average_forecast(train, train_mask, horizon, window=28)
    route = routing_mask(train, train_mask)[:, None]
    return {
        "moving_average_14": ma14,
        "moving_average_28": ma28,
        MODEL: model_forecast,
        "hybrid_a": np.where(route, model_forecast, ma28),
        "hybrid_b": np.where(route, model_forecast, ma14),
    }


def common_cells(valid_on_sale, forecasts: dict[str, np.ndarray]) -> np.ndarray:
    """On-sale cells where every forecast exists."""
    defined = np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])
    return np.asarray(valid_on_sale, dtype=bool) & defined


def coverage(valid_on_sale, cells, profile: pd.DataFrame) -> dict:
    """What the common mask kept and what it dropped, against all eligible on-sale cells."""
    eligible = np.asarray(valid_on_sale, dtype=bool)
    cells = np.asarray(cells, dtype=bool)
    dropped = eligible & ~cells
    groups = (profile["demand"].astype(str) + " / " + profile["volume"].astype(str)).to_numpy()
    lost_series = dropped.any(axis=1)
    by_group = {}
    for group in np.unique(groups[lost_series]):
        inside = lost_series & (groups == group)
        by_group[str(group)] = {
            "series": int(inside.sum()),
            "cells": int(dropped[inside].sum()),
        }
    return {
        "eligible_cells": int(eligible.sum()),
        "common_cells": int(cells.sum()),
        "coverage": float(cells.sum() / eligible.sum()) if eligible.any() else float("nan"),
        "excluded_series": int(lost_series.sum()),
        "excluded_cells": int(dropped.sum()),
        "excluded_by_group": by_group,
    }


def _group_sums(actual, forecast, cells) -> dict:
    """Sums over the given cells, so windows can be pooled exactly."""
    error = np.where(cells, forecast - actual, 0.0)
    return {
        "abs": float(np.abs(error).sum()),
        "err": float(error.sum()),
        "actual": float(np.where(cells, actual, 0.0).sum()),
        "cells": int(cells.sum()),
    }


def score_window(actual, valid_on_sale, train, train_mask, forecasts) -> dict:
    """Score every forecast on the common cells of one window.

    Returns scores (MAE, RMSSE, bias), the coverage report, and `parts`: per forecast, each
    series' absolute error and sums for the groups all, routed, intermittent and low_volume.
    Groups come from training days only.
    """
    actual = np.asarray(actual, dtype=float)
    valid_on_sale = np.asarray(valid_on_sale, dtype=bool)
    train = np.asarray(train, dtype=float)
    train_mask = np.asarray(train_mask, dtype=bool)
    shapes = {actual.shape, valid_on_sale.shape, *(np.shape(f) for f in forecasts.values())}
    if len(shapes) != 1 or train.shape[0] != actual.shape[0]:
        raise ValueError(f"actual, mask and forecasts must share one shape, got {shapes}")

    cells = common_cells(valid_on_sale, forecasts)
    profile = series_profile(train, train_mask, days=PROFILE_DAYS)
    rows = {
        "all": np.ones(len(actual), dtype=bool),
        "routed": routing_mask(train, train_mask),
        "intermittent": (profile["demand"] == "intermittent").to_numpy(),
        "low_volume": (profile["volume"] == "low").to_numpy(),
    }
    scores, parts = {}, {}
    for name, forecast in forecasts.items():
        filled = np.nan_to_num(forecast, nan=0.0)  # cells outside `cells` are never read
        scores[name] = {
            "mae": mae(actual, filled, cells),
            "rmsse": rmsse(actual, filled, cells, train, train_mask),
            "bias": bias(actual, filled, cells),
        }
        parts[name] = {
            "series_abs_error": np.where(cells, np.abs(filled - actual), 0.0).sum(axis=1),
            "groups": {
                group: _group_sums(actual, filled, cells & select[:, None])
                for group, select in rows.items()
            },
        }
    return {
        "scores": scores,
        "coverage": coverage(valid_on_sale, cells, profile),
        "parts": parts,
    }


REFERENCE = "moving_average_28"
SEGMENTS = ("intermittent", "low_volume")


def _pooled_group(results, name, group) -> dict:
    """Sums of one group over all windows, so pooled rates are exact."""
    total = {"abs": 0.0, "err": 0.0, "actual": 0.0, "cells": 0}
    for result in results:
        part = result["parts"][name]["groups"][group]
        for key in total:
            total[key] += part[key]
    return total


def _rate(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator > 0 else float("nan")


def gate_inputs(results, name) -> dict:
    """One forecast's side of `check_gates`: per-window scores, plus routed-series bias and
    segment MAE and bias pooled from sums. A segment with no cells is left out."""
    routed = _pooled_group(results, name, "routed")
    segments = {}
    for group in SEGMENTS:
        pooled = _pooled_group(results, name, group)
        if pooled["cells"] > 0:
            segments[group] = {
                "mae": pooled["abs"] / pooled["cells"],
                "bias": _rate(pooled["err"], pooled["actual"]),
            }
    return {
        "mae": [r["scores"][name]["mae"] for r in results],
        "rmsse": [r["scores"][name]["rmsse"] for r in results],
        "bias": [r["scores"][name]["bias"] for r in results],
        "routed_bias": _rate(routed["err"], routed["actual"]),
        "segments": segments,
    }


def pooled_series_errors(results, name) -> np.ndarray:
    """Each series' absolute error summed over all windows, on the common cells."""
    errors = [np.asarray(r["parts"][name]["series_abs_error"], dtype=float) for r in results]
    if len({e.shape for e in errors}) != 1:
        raise ValueError("The series count differs between windows")
    return np.sum(errors, axis=0)


def evaluate_candidate(results, name, reference=REFERENCE) -> dict:
    """Bootstrap plus the six frozen gates for one candidate against the reference."""
    if len(results) != N_WINDOWS:
        raise ValueError(f"Expected {N_WINDOWS} windows, got {len(results)}")
    estimate, low, high = paired_bootstrap_ci(
        pooled_series_errors(results, name), pooled_series_errors(results, reference)
    )
    candidate, base = gate_inputs(results, name), gate_inputs(results, reference)
    verdict = check_gates(candidate, base, low)
    return verdict | {
        "estimate": estimate,
        "ci_low": low,
        "ci_high": high,
        "candidate": candidate,
        "reference": base,
    }
