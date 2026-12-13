"""Forecast accuracy metrics. All of them look only at on-sale cells.

Arrays are series x days. `mask` is True where the series was on sale (see onsale.py).
Undefined results are NaN, never infinity or zero. Training days alone define the naive scale.
"""

import numpy as np


def _cells(actual, forecast, mask) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    actual = np.asarray(actual, dtype=float)
    forecast = np.asarray(forecast, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    if not (actual.shape == forecast.shape == mask.shape):
        raise ValueError(
            f"actual, forecast and mask must have the same shape, "
            f"got {actual.shape}, {forecast.shape}, {mask.shape}"
        )
    return actual, forecast, mask


def mae(actual, forecast, mask) -> float:
    """Mean absolute error over all on-sale cells."""
    actual, forecast, mask = _cells(actual, forecast, mask)
    if not mask.any():
        return float("nan")
    return float(np.abs(actual - forecast)[mask].mean())


def rmse(actual, forecast, mask) -> float:
    """Root mean squared error over all on-sale cells."""
    actual, forecast, mask = _cells(actual, forecast, mask)
    if not mask.any():
        return float("nan")
    return float(np.sqrt(((actual - forecast) ** 2)[mask].mean()))


def wape(actual, forecast, mask) -> float:
    """Sum of absolute errors divided by the sum of actuals, on-sale cells. NaN if no sales."""
    actual, forecast, mask = _cells(actual, forecast, mask)
    total = actual[mask].sum()
    if total == 0:
        return float("nan")
    return float(np.abs(actual - forecast)[mask].sum() / total)


def _per_series_mean(errors: np.ndarray, mask: np.ndarray) -> np.ndarray:
    counts = mask.sum(axis=1)
    totals = np.where(mask, errors, 0.0).sum(axis=1)
    return np.divide(totals, counts, out=np.full(len(counts), np.nan), where=counts > 0)


def naive_scale(train, train_mask, squared: bool = False) -> np.ndarray:
    """Per-series mean one-step naive error on training days (absolute, or squared).

    A day-to-day pair counts only if both days were on sale. NaN when no pair is usable
    or when the scale is zero (a constant series), because the metric is undefined there.
    """
    train = np.asarray(train, dtype=float)
    train_mask = np.asarray(train_mask, dtype=bool)
    if train.shape != train_mask.shape:
        raise ValueError(f"train and train_mask must have the same shape, got {train.shape}")
    step = train[:, 1:] - train[:, :-1]
    errors = step**2 if squared else np.abs(step)
    pairs = train_mask[:, 1:] & train_mask[:, :-1]
    scale = _per_series_mean(errors, pairs)
    scale[scale == 0] = np.nan
    return scale


def _check_series(actual: np.ndarray, train: np.ndarray) -> None:
    if actual.shape[0] != np.asarray(train).shape[0]:
        raise ValueError("actual and train must have the same number of series")


def mase_per_series(actual, forecast, mask, train, train_mask) -> np.ndarray:
    """Validation MAE per series divided by that series' training naive MAE."""
    actual, forecast, mask = _cells(actual, forecast, mask)
    _check_series(actual, train)
    errors = _per_series_mean(np.abs(actual - forecast), mask)
    return errors / naive_scale(train, train_mask)


def rmsse_per_series(actual, forecast, mask, train, train_mask) -> np.ndarray:
    """Square root of validation MSE over training naive MSE, per series (unweighted)."""
    actual, forecast, mask = _cells(actual, forecast, mask)
    _check_series(actual, train)
    errors = _per_series_mean((actual - forecast) ** 2, mask)
    return np.sqrt(errors / naive_scale(train, train_mask, squared=True))


def _mean_defined(values: np.ndarray) -> float:
    defined = values[~np.isnan(values)]
    return float(defined.mean()) if defined.size else float("nan")


def count_undefined(values: np.ndarray) -> int:
    """How many per-series results are NaN (and so skipped by mase and rmsse)."""
    return int(np.isnan(values).sum())


def mase(actual, forecast, mask, train, train_mask) -> float:
    """Mean of per-series MASE over series where it is defined."""
    return _mean_defined(mase_per_series(actual, forecast, mask, train, train_mask))


def rmsse(actual, forecast, mask, train, train_mask) -> float:
    """Mean of per-series RMSSE over series where it is defined (unweighted)."""
    return _mean_defined(rmsse_per_series(actual, forecast, mask, train, train_mask))


def bias(actual, forecast, mask) -> float:
    """Sum of (forecast - actual) over the sum of actuals, on-sale cells.

    Positive means over-forecasting in total, negative means under-forecasting.
    NaN when nothing was sold. Errors of opposite sign can cancel out.
    """
    actual, forecast, mask = _cells(actual, forecast, mask)
    total = actual[mask].sum()
    if total == 0:
        return float("nan")
    return float((forecast - actual)[mask].sum() / total)
