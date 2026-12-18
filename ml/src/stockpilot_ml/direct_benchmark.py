"""The `ma28_adjusted` benchmark of decision 0008: MA28 x weekday factor x bias factor.

Pure functions of arrays. Only training days are passed in, so nothing after the forecast
origin can be read. Segments come from the caller (see `segment_labels`). Undefined factors
are neutral (1.0). Missing forecasts stay NaN and are never filled with zero.
"""

import numpy as np

from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.diagnostics import series_profile

WEEKDAY_DAYS = 56
BIAS_DAYS = 28
BIAS_CLIP = (0.5, 2.0)
MA_DAYS = 28
PROFILE_DAYS = 365


def segment_labels(train, train_mask) -> np.ndarray:
    """Demand type / volume tier per series, from the last 365 training days only."""
    profile = series_profile(train, train_mask, days=PROFILE_DAYS)
    return (profile["demand"].astype(str) + " / " + profile["volume"].astype(str)).to_numpy()


def _weekday_index(weekdays) -> np.ndarray:
    index = np.asarray(weekdays, dtype=int) - 1
    if index.size and (index.min() < 0 or index.max() > 6):
        raise ValueError("Weekdays must be numbered 1 to 7")
    return index


def _check(train, train_mask, weekdays, labels) -> None:
    if train.shape != train_mask.shape:
        raise ValueError("train and train mask must have the same shape")
    if len(labels) != train.shape[0]:
        raise ValueError("One segment label per series is required")
    if len(weekdays) != train.shape[1]:
        raise ValueError("One weekday per training day is required")


def weekday_factors(
    train, train_mask, weekdays, labels, days: int = WEEKDAY_DAYS
) -> dict[str, np.ndarray]:
    """Per segment, seven factors (weekday 1 first) averaging 1, from on-sale cells of the
    last `days` training days. Neutral if the segment has no sales or a weekday has no cells.
    """
    train = np.asarray(train, dtype=float)
    mask = np.asarray(train_mask, dtype=bool)
    labels = np.asarray(labels).astype(str)
    weekdays = np.asarray(weekdays)
    _check(train, mask, weekdays, labels)
    recent, on_sale = train[:, -days:], mask[:, -days:]
    index = _weekday_index(weekdays)[-days:]
    factors = {}
    for segment in np.unique(labels):
        rows = labels == segment
        values = np.where(on_sale[rows], recent[rows], 0.0)
        counts = on_sale[rows].sum(axis=0)
        factor = np.ones(7)
        if counts.sum() > 0 and values.sum() > 0:
            overall = values.sum() / counts.sum()
            means = np.full(7, np.nan)
            for weekday in range(7):
                chosen = index == weekday
                if counts[chosen].sum() > 0:
                    means[weekday] = values[:, chosen].sum() / counts[chosen].sum()
            if not np.isnan(means).any():
                raw = means / overall
                factor = raw / raw.mean()
        factors[str(segment)] = factor
    return factors


def _weekday_adjusted_ma28(train, mask, train_weekdays, target_weekdays, labels) -> np.ndarray:
    base = moving_average_forecast(train, mask, len(target_weekdays), window=MA_DAYS)
    result = np.array(base, dtype=float)
    target = _weekday_index(target_weekdays)
    for segment, factor in weekday_factors(train, mask, train_weekdays, labels).items():
        rows = labels == segment
        result[rows] = base[rows] * factor[target][None, :]
    return result


def backcast_ma28(train, train_mask, weekdays, labels) -> np.ndarray:
    """MA28 with weekday factors fitted at origin-28, forecasting the last 28 training days.

    Nothing from those 28 days is read.
    """
    train = np.asarray(train, dtype=float)
    mask = np.asarray(train_mask, dtype=bool)
    labels = np.asarray(labels).astype(str)
    weekdays = np.asarray(weekdays)
    _check(train, mask, weekdays, labels)
    if train.shape[1] <= BIAS_DAYS:
        raise ValueError(f"Need more than {BIAS_DAYS} training days")
    return _weekday_adjusted_ma28(
        train[:, :-BIAS_DAYS],
        mask[:, :-BIAS_DAYS],
        weekdays[:-BIAS_DAYS],
        weekdays[-BIAS_DAYS:],
        labels,
    )


def segment_bias(actual, forecast, cells, labels) -> dict[str, float]:
    """Per segment, sum of actual over sum of forecast on `cells`, clipped to BIAS_CLIP.
    Neutral (1.0) when the forecast sum is zero."""
    labels = np.asarray(labels).astype(str)
    result = {}
    for segment in np.unique(labels):
        used = np.asarray(cells, dtype=bool)[labels == segment]
        predicted = np.where(used, forecast[labels == segment], 0.0).sum()
        observed = np.where(used, actual[labels == segment], 0.0).sum()
        factor = observed / predicted if predicted > 0 else 1.0
        result[str(segment)] = float(np.clip(factor, *BIAS_CLIP))
    return result


def ma28_adjusted(train, train_mask, train_weekdays, valid_weekdays, labels) -> np.ndarray:
    """Forecast = MA28 x weekday factor x bias factor, series x validation days."""
    train = np.asarray(train, dtype=float)
    mask = np.asarray(train_mask, dtype=bool)
    labels = np.asarray(labels).astype(str)
    train_weekdays = np.asarray(train_weekdays)
    backcast = backcast_ma28(train, mask, train_weekdays, labels)
    cells = mask[:, -BIAS_DAYS:] & ~np.isnan(backcast)
    bias = segment_bias(train[:, -BIAS_DAYS:], backcast, cells, labels)
    forecast = _weekday_adjusted_ma28(train, mask, train_weekdays, valid_weekdays, labels)
    for segment, factor in bias.items():
        forecast[labels == segment] *= factor
    return forecast
