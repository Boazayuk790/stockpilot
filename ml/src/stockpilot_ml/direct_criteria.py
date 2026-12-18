"""The six pass criteria of decision 0008, applied to `direct_past`.

Pure functions of per-window numbers. Only `direct_past` is judged, against `ma28` and
`ma28_adjusted`. Other entries (the hybrid, `direct_planned`) are ignored: they cannot pass
or fail. All means are equal-weight across the 13 windows. The binding segments are fixed by
the profile-only step (decision 0008, amendment) and never change.

Each side holds: mae, rmsse, bias, stock (one value per window), weekday_bias (13 x 7) and
segments ({segment: {"abs": per window, "cells": per window}}).
"""

import numpy as np

N_WINDOWS = 13
EPSILON = 1e-9
CANDIDATE, REFERENCE, BENCHMARK = "direct_past", "ma28", "ma28_adjusted"
MAE_GAIN = 0.01
MIN_MAE_WINS = 9
SEGMENT_TOLERANCE = 0.02
BIAS_TOLERANCE = 0.01
STOCK_SAVING = 0.02
MIN_STOCK_WINS = 9
BINDING_SEGMENTS = (
    "intermittent / high",
    "intermittent / low",
    "intermittent / medium",
    "regular / high",
)


def _vector(side: dict, key: str, label: str, allow_nan: bool = False) -> np.ndarray:
    values = np.asarray(side[key], dtype=float)
    if values.shape != (N_WINDOWS,):
        raise ValueError(f"{label} {key}: expected {N_WINDOWS} windows, got {values.shape}")
    if not allow_nan and np.isnan(values).any():
        raise ValueError(f"{label} {key} has a missing window")
    return values


def _weekdays(side: dict, label: str) -> np.ndarray:
    values = np.asarray(side["weekday_bias"], dtype=float)
    if values.shape != (N_WINDOWS, 7):
        raise ValueError(f"{label} weekday_bias: expected ({N_WINDOWS}, 7), got {values.shape}")
    if np.isnan(values).any():
        raise ValueError(f"{label} weekday_bias has a missing value")
    return values


def _pooled(side: dict, segment: str, label: str) -> float:
    if segment not in side["segments"]:
        raise ValueError(f"{label} has no data for binding segment {segment}")
    part = side["segments"][segment]
    errors = _vector(part, "abs", f"{label} {segment}")
    cells = _vector(part, "cells", f"{label} {segment}")
    if cells.sum() <= 0:
        raise ValueError(f"{label} {segment} has no scored cells")
    return float(errors.sum() / cells.sum())


def _mean_positive(values: np.ndarray, label: str) -> float:
    mean = float(values.mean())
    if mean <= 0:
        raise ValueError(f"{label} mean must be positive")
    return mean


def check_criteria(data: dict, binding=BINDING_SEGMENTS) -> dict:
    """Apply the six criteria. Returns {"passed": bool, "gates": {name: {passed, detail}}}."""
    for name in (CANDIDATE, REFERENCE, BENCHMARK):
        if name not in data:
            raise ValueError(f"Missing forecaster: {name}")
    cand, ref, adj = data[CANDIDATE], data[REFERENCE], data[BENCHMARK]
    gates = {}

    # 1. MAE
    mae_c = _vector(cand, "mae", CANDIDATE)
    mae_r = _vector(ref, "mae", REFERENCE)
    mae_a = _vector(adj, "mae", BENCHMARK)
    gain_r = 1 - mae_c.mean() / _mean_positive(mae_r, REFERENCE)
    gain_a = 1 - mae_c.mean() / _mean_positive(mae_a, BENCHMARK)
    wins = int((mae_c < mae_r).sum())
    gates["mae"] = {
        "passed": bool(
            gain_r >= MAE_GAIN - EPSILON and gain_a >= MAE_GAIN - EPSILON and wins >= MIN_MAE_WINS
        ),
        "detail": f"gain {gain_r:+.2%} vs ma28, {gain_a:+.2%} vs ma28_adjusted, "
        f"wins {wins}/{N_WINDOWS} vs ma28",
    }

    # 2. RMSSE
    rms_c = _vector(cand, "rmsse", CANDIDATE).mean()
    rms_r = _vector(ref, "rmsse", REFERENCE).mean()
    rms_a = _vector(adj, "rmsse", BENCHMARK).mean()
    gates["rmsse"] = {
        "passed": bool(rms_c <= rms_r + EPSILON and rms_c <= rms_a + EPSILON),
        "detail": f"mean {rms_c:.4f} vs ma28 {rms_r:.4f}, ma28_adjusted {rms_a:.4f}",
    }

    # 3. Binding segments, pooled MAE over all windows
    worst, worst_segment = -np.inf, ""
    for segment in binding:
        worse = _pooled(cand, segment, CANDIDATE) / _pooled(ref, segment, REFERENCE) - 1
        if worse > worst:
            worst, worst_segment = worse, segment
    gates["segments"] = {
        "passed": bool(worst <= SEGMENT_TOLERANCE + EPSILON),
        "detail": f"worst binding segment {worst_segment}: {worst:+.2%} vs ma28 (pooled MAE)",
    }

    # 4. Mean absolute bias, against ma28
    bias_c = np.abs(_vector(cand, "bias", CANDIDATE)).mean()
    bias_r = np.abs(_vector(ref, "bias", REFERENCE)).mean()
    gates["bias"] = {
        "passed": bool(bias_c <= bias_r + BIAS_TOLERANCE + EPSILON),
        "detail": f"mean |bias| {bias_c:.4f} vs ma28 {bias_r:.4f} (+{BIAS_TOLERANCE})",
    }

    # 5. Each weekday, mean across windows of the absolute bias, against ma28
    day_c = np.abs(_weekdays(cand, CANDIDATE)).mean(axis=0)
    day_r = np.abs(_weekdays(ref, REFERENCE)).mean(axis=0)
    over = day_c - day_r - BIAS_TOLERANCE
    gates["weekday_bias"] = {
        "passed": bool((over <= EPSILON).all()),
        "detail": f"worst weekday {int(over.argmax()) + 1}: {day_c[over.argmax()]:.4f} vs "
        f"ma28 {day_r[over.argmax()]:.4f} (+{BIAS_TOLERANCE})",
    }

    # 6. Simulated stock at the 95% fill rate, against both references
    stock_c = _vector(cand, "stock", CANDIDATE, allow_nan=True)
    details, ok = [], True
    for name, side in ((REFERENCE, ref), (BENCHMARK, adj)):
        other = _vector(side, "stock", name, allow_nan=True)
        with np.errstate(divide="ignore", invalid="ignore"):
            saving = 1 - stock_c / other
        won = np.isfinite(stock_c) & np.isfinite(other) & (other > 0)
        won &= np.where(won, saving, -np.inf) >= STOCK_SAVING - EPSILON
        ok &= int(won.sum()) >= MIN_STOCK_WINS
        details.append(f"{int(won.sum())}/{N_WINDOWS} windows vs {name}")
    gates["inventory"] = {
        "passed": bool(ok),
        "detail": "simulated saving >= 2% in " + ", ".join(details),
    }

    return {"passed": all(g["passed"] for g in gates.values()), "gates": gates}
