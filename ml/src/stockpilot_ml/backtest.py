"""Frozen candidates, scoring mask and coverage report for the hybrid backtest (decision 0006).

Everything here is a pure function of arrays. Candidates read training days only, and routing
uses the last 365 training days. Missing evidence stays NaN and is never filled with zero.
"""

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.diagnostics import series_profile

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
