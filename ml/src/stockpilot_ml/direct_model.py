"""Train and run the direct model of decision 0008 for one window.

Two fits per window: the main fit (context up to the last training day L, forecast at origin
L) and the origin-28 fit (context up to L-28, forecast of the last 28 training days). The
second one is used only for the error scale. Series with no on-sale day in the last 365
training days get NaN, never zero.
"""

import sys
import time

import lightgbm as lgb
import numpy as np

from stockpilot_ml.direct_benchmark import segment_labels
from stockpilot_ml.direct_rows import (
    ALL_COLUMNS,
    CATEGORICAL,
    CONFIGS,
    HORIZON,
    build_rows,
    eligible_series,
    make_context,
    stratified_sample,
    training_origins,
)
from stockpilot_ml.model import PARAMS

SAMPLE_SIZE = 5000
SEED = 42
ROUNDS = 300


def peak_memory_bytes() -> int | None:
    """Peak memory of this process so far, or None if it cannot be read."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("page_faults", wintypes.DWORD),
                ("peak_working_set", ctypes.c_size_t),
                ("working_set", ctypes.c_size_t),
                ("quota_peak_paged", ctypes.c_size_t),
                ("quota_paged", ctypes.c_size_t),
                ("quota_peak_non_paged", ctypes.c_size_t),
                ("quota_non_paged", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t),
                ("peak_pagefile", ctypes.c_size_t),
            ]

        kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        ]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        ok = psapi.GetProcessMemoryInfo(
            kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return int(counters.peak_working_set) if ok else None
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _columns(config: str) -> tuple[list[int], list[int]]:
    if config not in CONFIGS:
        raise ValueError(f"Unknown config {config}: expected one of {list(CONFIGS)}")
    names = CONFIGS[config]
    return [ALL_COLUMNS.index(n) for n in names], [names.index(n) for n in CATEGORICAL]


def direct_forecast(
    sales, mask, prices, calendar, last_day, config, sample_size=SAMPLE_SIZE, seed=SEED,
    rounds=ROUNDS,
) -> tuple[np.ndarray, dict]:  # fmt: skip
    """Fit on days up to `last_day`, forecast the 28 days after it for every eligible series.

    Returns (series x 28 with NaN for ineligible series, info with rows, seconds, memory).
    Nothing after `last_day` is loaded into the context.
    """
    keep, categorical = _columns(config)
    days = [f"d_{n}" for n in range(1, last_day + 1)]
    ctx = make_context(sales, mask, prices, calendar, days)
    train = sales[days].to_numpy(dtype=float)
    train_mask = mask[days].to_numpy(dtype=bool)
    eligible = eligible_series(train_mask)
    sample = stratified_sample(segment_labels(train, train_mask), eligible, sample_size, seed)
    started = time.perf_counter()
    rows = build_rows(ctx, sample, training_origins(last_day), on_sale_only=True)
    n_rows = len(rows.labels)
    dataset = lgb.Dataset(
        rows.features[:, keep], label=rows.labels, categorical_feature=categorical, params=PARAMS
    )
    del rows
    booster = lgb.train(PARAMS, dataset, num_boost_round=rounds)
    future = build_rows(ctx, eligible, [last_day], on_sale_only=False)
    predicted = np.maximum(booster.predict(future.features[:, keep]), 0.0)
    forecast = np.full((len(sales), HORIZON), np.nan)
    forecast[eligible] = predicted.reshape(len(eligible), HORIZON)
    info = {
        "config": config,
        "last_day": last_day,
        "eligible_series": int(len(eligible)),
        "sampled_series": int(len(sample)),
        "rows": int(n_rows),
        "rounds": rounds,
        "seconds": time.perf_counter() - started,
        "peak_memory_bytes": peak_memory_bytes(),
    }
    return forecast, info


def direct_window(
    sales, mask, prices, calendar, split, config, sample_size=SAMPLE_SIZE, seed=SEED,
    rounds=ROUNDS,
) -> dict:  # fmt: skip
    """Main forecast of the validation days and the origin-28 backcast of the last 28 training
    days, both series x 28."""
    last = int(split.train_days[-1][2:])
    if len(split.train_days) != last or last <= HORIZON:
        raise ValueError("Training days must run from d_1 and be longer than 28 days")
    args = (sales, mask, prices, calendar)
    forecast, main = direct_forecast(*args, last, config, sample_size, seed, rounds)
    backcast, back = direct_forecast(*args, last - HORIZON, config, sample_size, seed, rounds)
    return {"forecast": forecast, "backcast": backcast, "fits": {"main": main, "backcast": back}}
