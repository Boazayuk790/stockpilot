"""Error analysis of the saved forecasts. Nothing is trained here.

Series are grouped by statistics of their training days only. The extra benchmarks are fixed
in advance and are reported next to the 28-day moving average, never in place of it.
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from stockpilot_ml.baselines import REPO_ROOT, evaluate, moving_average_forecast
from stockpilot_ml.compare import CALENDAR_COLUMNS
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.features import build_features
from stockpilot_ml.model import ID_COLUMNS
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.price_features import build_price_features
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.run_model import FORECAST_DIR, REFERENCE, load_forecasts
from stockpilot_ml.split import Split

PROFILE_DAYS = 365
ADI_CUTOFF = 1.32  # Syntetos-Boylan: average days between sales at or above this is intermittent
EXTRA_WINDOWS = (7, 14, 56)
MODEL = "lgbm_planned"


def series_profile(train, train_mask, days: int = PROFILE_DAYS) -> pd.DataFrame:
    """Volume tier and demand type per series, from the last `days` training days only."""
    recent = np.asarray(train, dtype=float)[:, -days:]
    on_sale = np.asarray(train_mask, dtype=bool)[:, -days:]
    n_sale = on_sale.sum(axis=1)
    nonzero = ((recent > 0) & on_sale).sum(axis=1)
    totals = np.where(on_sale, recent, 0.0).sum(axis=1)
    nan = np.full(len(n_sale), np.nan)
    mean = np.divide(totals, n_sale, out=nan.copy(), where=n_sale > 0)
    adi = np.divide(n_sale, nonzero, out=nan.copy(), where=nonzero > 0)
    demand = np.where(
        n_sale == 0,
        "no_history",
        np.where(nonzero == 0, "no_sales", np.where(adi >= ADI_CUTOFF, "intermittent", "regular")),
    )
    volume = np.full(len(n_sale), "none", dtype=object)
    has = n_sale > 0
    if has.sum() >= 3:
        ranks = pd.Series(mean[has]).rank(method="first")
        tiers = pd.qcut(ranks, 3, labels=["low", "medium", "high"]).astype(str)
        volume[has] = tiers.to_numpy()
    elif has.any():
        volume[has] = "low"
    return pd.DataFrame({"mean_sales": mean, "adi": adi, "demand": demand, "volume": volume})


def weekday_mean_forecast(train, train_on_sale, train_weekdays, valid_weekdays, weeks: int = 4):
    """Mean of the on-sale values on the same weekday in the last `weeks` weeks. NaN if none."""
    train = np.asarray(train, dtype=float)
    on_sale = np.asarray(train_on_sale, dtype=bool)
    weekdays = np.asarray(train_weekdays)
    result = np.full((train.shape[0], len(valid_weekdays)), np.nan)
    for position, weekday in enumerate(valid_weekdays):
        columns = np.flatnonzero(weekdays == weekday)[-weeks:]
        counts = on_sale[:, columns].sum(axis=1)
        totals = np.where(on_sale[:, columns], train[:, columns], 0.0).sum(axis=1)
        np.divide(totals, counts, out=result[:, position], where=counts > 0)
    return result


def extra_benchmarks(sales, mask, calendar, split: Split) -> dict[str, np.ndarray]:
    """Benchmarks fixed before any diagnostic result was seen. Training days only."""
    train = sales[split.train_days].to_numpy(dtype=float)
    on_sale = mask[split.train_days].to_numpy(dtype=bool)
    horizon = len(split.valid_days)
    weekday = calendar.set_index("d")["wday"]
    result = {
        f"moving_average_{w}": moving_average_forecast(train, on_sale, horizon, window=w)
        for w in EXTRA_WINDOWS
    }
    result["weekday_mean_4"] = weekday_mean_forecast(
        train, on_sale, weekday[split.train_days].tolist(), weekday[split.valid_days].tolist()
    )
    return result


def breakdown(actual, forecasts: dict, cells, labels) -> pd.DataFrame:
    """Pooled MAE and bias per label group and forecast, on the given cells only."""
    rows = []
    for group in np.unique(labels[cells]):
        inside = cells & (labels == group)
        total = actual[inside].sum()
        for name, forecast in forecasts.items():
            error = (forecast - actual)[inside]
            rows.append(
                {
                    "group": group,
                    "forecast": name,
                    "cells": int(inside.sum()),
                    "mae": float(np.abs(error).mean()),
                    "bias": float(error.sum() / total) if total > 0 else float("nan"),
                }
            )
    return pd.DataFrame(rows)


def _series_error(actual, forecast, cells) -> np.ndarray:
    return np.where(cells, np.abs(actual - forecast), 0.0).sum(axis=1)


def excess_by_series(actual, model, reference, cells) -> np.ndarray:
    """Summed absolute error of the model minus the reference, per series. Positive is worse."""
    return _series_error(actual, model, cells) - _series_error(actual, reference, cells)


def error_concentration(actual, forecast, cells, top=(10, 100, 1000)) -> dict[int, float]:
    """Share of the total absolute error held by the n series with the largest error."""
    errors = np.sort(_series_error(actual, forecast, cells))[::-1]
    return {n: float(errors[:n].sum() / errors.sum()) for n in top}


def window_arrays(sales, mask, calendar, split: Split, saved: dict, number: int = 1) -> dict:
    valid = list(split.valid_days)
    train = sales[split.train_days].to_numpy(dtype=float)
    profile = series_profile(train, mask[split.train_days].to_numpy(dtype=bool))
    shape = (len(sales), len(valid))

    def per_series(values):
        return np.broadcast_to(np.asarray(values, dtype=object)[:, None], shape)

    def per_day(values):
        return np.broadcast_to(np.asarray(values)[None, :], shape)

    days = np.arange(len(valid))
    return {
        "actual": sales[valid].to_numpy(dtype=float),
        "on_sale": mask[valid].to_numpy(dtype=bool),
        "demand": per_series(profile["demand"]),
        "volume": per_series(profile["volume"]),
        "demand_volume": per_series(
            profile["demand"].astype(str) + " / " + profile["volume"].astype(str)
        ),
        "weekday": per_day(calendar.set_index("d")["wday"][valid].to_numpy()),
        "horizon_week": per_day(days // 7 + 1),
        "horizon_day": per_day(days + 1),
        "window": np.full(shape, number),
        "forecasts": dict(saved) | extra_benchmarks(sales, mask, calendar, split),
        "main_names": list(saved),
        "ids": sales["id"].to_numpy(),
    }


def pool(windows: list[dict]) -> dict:
    """Join windows along the day axis, so every table pools all windows' cells."""
    keys = (
        "actual",
        "on_sale",
        "demand",
        "volume",
        "demand_volume",
        "weekday",
        "horizon_week",
        "horizon_day",
    )
    pooled = {k: np.concatenate([w[k] for w in windows], axis=1) for k in (*keys, "window")}
    pooled["forecasts"] = {
        name: np.concatenate([w["forecasts"][name] for w in windows], axis=1)
        for name in windows[0]["forecasts"]
    }
    pooled["main_names"] = windows[0]["main_names"]
    pooled["ids"] = windows[0]["ids"]
    return pooled


def _md(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def group_table(p: dict, cells, key: str, names: list[str], only=None):
    long = breakdown(p["actual"], {n: p["forecasts"][n] for n in names}, cells, p[key])
    rows = []
    for group, part in long.groupby("group", sort=True):
        if only is not None and group not in only:
            continue
        by = part.set_index("forecast")
        reference = by.loc[REFERENCE, "mae"]
        gap = f"{by.loc[MODEL, 'mae'] / reference - 1:+.1%}" if reference > 0 else "n/a"
        rows.append(
            [str(group), str(int(by["cells"].iloc[0]))]
            + [f"{by.loc[n, 'mae']:.4f}" for n in names]
            + [gap, f"{by.loc[REFERENCE, 'bias']:+.3f}", f"{by.loc[MODEL, 'bias']:+.3f}"]
        )
    header = ["group", "cells", *[f"MAE {n}" for n in names]]
    return header + [f"{MODEL} vs MA", "bias MA", "bias model"], rows


def _pooled(actual, forecast, cells) -> tuple[float, float]:
    error = (forecast - actual)[cells]
    return float(np.abs(error).mean()), float(error.sum() / actual[cells].sum())


def render_diagnostics(p: dict, history: int, notes: list[str]) -> str:
    f, actual = p["forecasts"], p["actual"]
    names = [REFERENCE, "seasonal_naive", "lgbm_no_price", MODEL]
    cells = p["on_sale"] & np.logical_and.reduce([~np.isnan(f[n]) for n in p["main_names"]])
    lines = [
        f"# Error analysis of the {history}-day models",
        "",
        "Generated by `python -m stockpilot_ml.diagnostics`. "
        "Reads saved forecasts, trains nothing.",
        f"Pooled over four windows. Scored cells: {int(cells.sum())}. Groups come from the last",
        f"{PROFILE_DAYS} training days of each window. Intermittent means ADI >= {ADI_CUTOFF}.",
        "",
        "## Reproduction check",
        "",
        *notes,
        "",
    ]
    sections = [
        ("By window", "window", None),
        ("By demand type", "demand", None),
        ("By volume tier", "volume", None),
        ("Demand type x volume tier", "demand_volume", None),
        ("By week of the horizon", "horizon_week", None),
        ("By selected horizon days", "horizon_day", [1, 7, 14, 21, 28]),
        ("By weekday (M5 wday, 1 = Saturday)", "weekday", None),
    ]
    for title, key, only in sections:
        header, rows = group_table(p, cells, key, names, only)
        lines += [f"## {title}", "", *_md(header, rows)]

    lines += ["## Where the errors sit", ""]
    shares = {n: error_concentration(actual, f[n], cells) for n in (REFERENCE, MODEL)}
    top = list(shares[REFERENCE])
    rows = [[n, *[f"{shares[n][k]:.1%}" for k in top]] for n in shares]
    lines += _md(["forecast", *[f"top {k} series" for k in top]], rows)
    excess = excess_by_series(actual, f[MODEL], f[REFERENCE], cells)
    active = cells.any(axis=1)
    reference_total = _series_error(actual, f[REFERENCE], cells).sum()
    losing = excess[excess > 0]
    lines += [
        f"- Net extra absolute error of {MODEL} over {REFERENCE}: "
        f"{excess.sum() / reference_total:+.2%} of the moving average's total error.",
        f"- Series where {MODEL} is worse than the moving average: "
        f"{(excess[active] > 0).mean():.1%} of {int(active.sum())}.",
    ]
    if losing.size:
        held = np.sort(losing)[::-1][:100].sum() / losing.sum()
        lines.append(
            f"- The 100 worst series hold {held:.1%} of the extra error over losing series."
        )
    lines += ["", "### Ten series with the largest extra error", ""]
    worst = np.argsort(-excess)[:10]
    counts = cells.sum(axis=1)
    rows = [
        [
            str(p["ids"][i]),
            f"{excess[i]:.1f}",
            f"{_series_error(actual, f[MODEL], cells)[i] / counts[i]:.3f}",
            f"{_series_error(actual, f[REFERENCE], cells)[i] / counts[i]:.3f}",
        ]
        for i in worst
        if counts[i]
    ]
    lines += _md(["series", "extra abs error", "MAE model", "MAE moving average"], rows)

    ext = [
        "moving_average_7",
        "moving_average_14",
        REFERENCE,
        "moving_average_56",
        "weekday_mean_4",
        "seasonal_naive",
        MODEL,
    ]
    ext_cells = cells & np.logical_and.reduce([~np.isnan(f[n]) for n in ext])
    rows = []
    for n in ext:
        mae_value, bias_value = _pooled(actual, f[n], ext_cells)
        rows.append([n, f"{mae_value:.4f}", f"{bias_value:+.4f}"])
    lines += [
        "## Extra benchmarks",
        "",
        f"All rows are scored on the same {int(ext_cells.sum())} cells (the cells where every",
        "row has a forecast). MAE and bias only. None of these replaces the moving average.",
        "",
        *_md(["forecast", "MAE", "bias"], rows),
    ]
    return "\n".join(lines)


def reproduction_notes(number, sales, mask, split, saved, report: str) -> list[str]:
    evaluation = evaluate(sales, mask, saved, split)
    actual = sales[split.valid_days].to_numpy(dtype=float)
    defined = np.logical_and.reduce([~np.isnan(v) for v in saved.values()])
    cells = mask[split.valid_days].to_numpy(dtype=bool) & defined
    first, last = split.valid_days[0], split.valid_days[-1]
    rows = [
        f"| {number} | {first} to {last} | {evaluation.scored_cells} / {evaluation.on_sale_cells} |"
    ]
    for name, metrics in evaluation.metrics.items():
        bias_value = (saved[name] - actual)[cells].sum() / actual[cells].sum()
        parts = [str(number), name, f"{metrics['mae']:.4f}", f"{metrics['rmsse']:.4f}"]
        rows.append("| " + " | ".join([*parts, f"{bias_value:+.4f}"]) + " |")
    missing = [row for row in rows if row not in report]
    status = "all rows match the committed report" if not missing else f"MISMATCH {missing}"
    return [f"- Window {number}: {evaluation.scored_cells} scored cells, {status}."]


def _same(first: pd.DataFrame, second: pd.DataFrame) -> str:
    try:
        assert_frame_equal(first, second)
    except AssertionError:
        return "DIFFERENT"
    return "identical"


def render_checks(sales, mask, prices, calendar, splits) -> str:
    week_of_day = calendar.set_index("d")["wm_yr_wk"]
    rows = []
    for number, split in enumerate(splits, start=1):
        valid, train = list(split.valid_days), list(split.train_days)
        cut_sales = sales[[*ID_COLUMNS, *train]]
        features = _same(
            build_features(sales, mask, calendar, valid),
            build_features(cut_sales, mask[train], calendar, valid),
        )
        origin_week = week_of_day[train[-1]]
        cut_prices = prices[prices["wm_yr_wk"] <= origin_week]
        past = _same(
            build_price_features(cut_sales, prices, calendar, valid, "past_only"),
            build_price_features(cut_sales, cut_prices, calendar, valid, "past_only"),
        )
        rows.append([str(number), features, past])
    lines = [
        "# Evaluation checks on the real data",
        "",
        "Generated by `python -m stockpilot_ml.diagnostics --checks`.",
        "",
        "- Features: built from all sales, and from sales cut at the forecast origin.",
        "- Past-only prices: built from all prices, and from prices up to the origin's week.",
        "- Both must be identical. The planned price features read later weeks by design.",
        "",
        *_md(["window", "features: full vs cut at origin", "past_only prices"], rows),
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Error analysis of saved forecasts.")
    parser.add_argument("--history", type=int, default=365)
    parser.add_argument("--checks", action="store_true", help="leakage checks on the real data")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    args = parser.parse_args(argv)

    sales = pd.read_csv(args.raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(args.raw_dir / "calendar.csv", usecols=CALENDAR_COLUMNS)
    prices = pd.read_csv(args.raw_dir / "sell_prices.csv")
    mask = on_sale_mask(sales, prices, calendar)
    splits = rolling_splits(sales)
    experiments = REPO_ROOT / "experiments"
    if args.checks:
        text = render_checks(sales, mask, prices, calendar, splits)
        path = experiments / "evaluation_checks.md"
    else:
        report = (experiments / f"model_{args.history}d.md").read_text(encoding="utf-8")
        windows, notes = [], []
        for number, split in enumerate(splits, start=1):
            name = f"model_{args.history}d_{split.valid_days[0]}.npz"
            saved = load_forecasts(FORECAST_DIR / name)
            notes += reproduction_notes(number, sales, mask, split, saved, report)
            windows.append(window_arrays(sales, mask, calendar, split, saved, number))
        text = render_diagnostics(pool(windows), args.history, notes)
        path = experiments / f"diagnostics_{args.history}d.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
