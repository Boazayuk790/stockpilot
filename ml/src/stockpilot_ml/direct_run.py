"""Run the frozen direct-model experiment (decision 0008): 13 windows, d_1074 to d_1437.

Refuses any other windows, refuses a dirty git tree, and refuses to run twice. The final
holdout (d_1914 to d_1941) is never loaded: `rolling_splits` refuses it. `--dry-run` checks
only. `--measure-one-window` trains window 1 for one config, writes nothing and reports time
and peak memory against the limits of the decision. Run it in a fresh process.
"""

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.backtest import common_cells
from stockpilot_ml.baselines import REPO_ROOT, moving_average_forecast
from stockpilot_ml.compare import CALENDAR_COLUMNS
from stockpilot_ml.direct_benchmark import ma28_adjusted, segment_labels
from stockpilot_ml.direct_criteria import (
    BENCHMARK,
    BINDING_SEGMENTS,
    CANDIDATE,
    REFERENCE,
    check_criteria,
)
from stockpilot_ml.direct_model import ROUNDS, SAMPLE_SIZE, SEED, direct_forecast, direct_window
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.forecast_store import dataset_fingerprint, git_state, save_forecast_set
from stockpilot_ml.inventory_sim import (
    K_GRID,
    error_scale,
    order_difference_share,
    simulate_grid,
    stock_at_fill_rate,
)
from stockpilot_ml.metrics import bias, mae, rmsse
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.profile_windows import END_OFFSET, N_PROFILE_WINDOWS, check_profile_windows
from stockpilot_ml.rolling import rolling_splits

PLANNED = "direct_planned"
HORIZON = 28
INVENTORY_NAMES = (REFERENCE, BENCHMARK, CANDIDATE)
ORDER_INDEX = K_GRID.index(1.0)
MAX_SECONDS = 15 * 60
MAX_BYTES = 5 * 1024**3
REPORT_NAME = "direct_backtest_d1074_d1437.md"
FORECAST_DIR = REPO_ROOT / "ml" / "data" / "forecasts" / "direct"


def limit_problems(fit: dict) -> list[str]:
    """Reasons a fit breaks the 15-minute or 5 GB limit of decision 0008. Empty if none."""
    problems = []
    if fit["seconds"] > MAX_SECONDS:
        problems.append(f"{fit['seconds']:.0f} s is over {MAX_SECONDS} s")
    peak = fit.get("peak_memory_bytes")
    if peak is None:
        problems.append("peak memory could not be read")
    elif peak > MAX_BYTES:
        problems.append(f"peak memory {peak / 1024**3:.2f} GB is over 5 GB")
    return problems


def evaluate_window(actual, valid, train, train_mask, wd_train, wd_valid, direct):
    """Score one window. `direct` holds the direct_past and direct_planned forecasts and the
    direct_past backcast of the last 28 training days (series x 28). Returns (result, forecasts).
    """
    actual = np.asarray(actual, dtype=float)
    valid = np.asarray(valid, dtype=bool)
    train = np.asarray(train, dtype=float)
    train_mask = np.asarray(train_mask, dtype=bool)
    wd_train, wd_valid = np.asarray(wd_train, dtype=int), np.asarray(wd_valid, dtype=int)
    labels = segment_labels(train, train_mask)
    ma28 = moving_average_forecast(train, train_mask, HORIZON, window=28)
    forecasts = {
        REFERENCE: ma28,
        BENCHMARK: ma28_adjusted(train, train_mask, wd_train, wd_valid, labels),
        CANDIDATE: np.asarray(direct[CANDIDATE], dtype=float),
        PLANNED: np.asarray(direct[PLANNED], dtype=float),
    }
    cells = common_cells(valid, forecasts)
    metrics, weekday, segments = {}, {}, {}
    for name, forecast in forecasts.items():
        f = np.nan_to_num(forecast, nan=0.0)  # cells outside `cells` are never read
        metrics[name] = {
            "mae": mae(actual, f, cells),
            "rmsse": rmsse(actual, f, cells, train, train_mask),
            "bias": bias(actual, f, cells),
        }
        weekday[name] = [
            bias(actual[:, wd_valid == d], f[:, wd_valid == d], cells[:, wd_valid == d])
            for d in range(1, 8)
        ]
        segments[name] = {}
        for segment in np.unique(labels):
            inside = cells & (labels == segment)[:, None]
            segments[name][str(segment)] = {
                "abs": float(np.abs(f - actual)[inside].sum()),
                "cells": int(inside.sum()),
            }

    cut = train.shape[1] - HORIZON
    early, early_mask = train[:, :cut], train_mask[:, :cut]
    backcasts = {
        REFERENCE: moving_average_forecast(early, early_mask, HORIZON, window=28),
        BENCHMARK: ma28_adjusted(
            early, early_mask, wd_train[:cut], wd_train[cut:], segment_labels(early, early_mask)
        ),
        CANDIDATE: np.asarray(direct["backcast"], dtype=float),
    }
    stock, fills, stocks, orders = {}, {}, {}, {}
    for name in INVENTORY_NAMES:
        scale = error_scale(train[:, cut:], backcasts[name], train_mask[:, cut:])
        grid = simulate_grid(actual, forecasts[name], cells, scale)
        fills[name] = [g["fill_rate"] for g in grid]
        stocks[name] = [g["average_stock"] for g in grid]
        stock[name] = stock_at_fill_rate(fills[name], stocks[name])
        orders[name] = grid[ORDER_INDEX]["orders"]
    share = {n: order_difference_share(orders[n], orders[REFERENCE]) for n in INVENTORY_NAMES[1:]}
    result = {
        "metrics": metrics,
        "weekday_bias": weekday,
        "segments": segments,
        "stock": stock,
        "fill_rates": fills,
        "average_stocks": stocks,
        "order_share": share,
        "coverage": {
            "eligible_cells": int(valid.sum()),
            "scored_cells": int(cells.sum()),
            "simulated_series": int(cells.any(axis=1).sum()),
        },
    }
    return result, forecasts


def criteria_data(results: list[dict]) -> dict:
    """The input of `check_criteria` from the 13 per-window results."""
    names = sorted({s for r in results for s in r["segments"][CANDIDATE]})
    data = {}
    for name in (CANDIDATE, REFERENCE, BENCHMARK):
        data[name] = {
            "mae": [r["metrics"][name]["mae"] for r in results],
            "rmsse": [r["metrics"][name]["rmsse"] for r in results],
            "bias": [r["metrics"][name]["bias"] for r in results],
            "weekday_bias": [r["weekday_bias"][name] for r in results],
            "stock": [r["stock"][name] for r in results],
            "segments": {
                s: {
                    key: [
                        r["segments"][name].get(s, {"abs": 0.0, "cells": 0})[key] for r in results
                    ]
                    for key in ("abs", "cells")
                }
                for s in names
            },
        }
    return data


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def _num(value, spec: str) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "n/a"
    return format(value, spec)


def render_direct_report(results: list[dict], verdict: dict, provenance: dict) -> str:
    names = list(results[0]["metrics"])
    status = "PASSED" if verdict["passed"] else "FAILED"
    lines = [
        "# Direct model on 13 earlier windows (d_1074 to d_1437)",
        "",
        "Generated by `python -m stockpilot_ml.direct_run`. Protocol: decision 0008.",
        "",
        "## Setup",
        "",
        f"- Commit: {provenance['git_sha']} (working tree clean: {provenance['git_clean']}).",
        f"- Dataset fingerprint (SHA-256 of the three raw files): {provenance['dataset_sha256']}.",
        "- This is an earlier historical backtest, not a prospective test. One pass, no iteration.",
        "- Only direct_past is judged. direct_planned is reference only. The hybrid was not run.",
        "- Every stock figure below is simulated, under assumptions that are not StockPilot's.",
        "- Final holdout d_1914 to d_1941 remains untouched.",
        "",
        f"## Verdict: {status}",
        "",
        "A pass means worth a holdout run and a check on StockPilot's own data, not ship it.",
        "",
    ]
    rows = [
        [gate, "PASSED" if g["passed"] else "FAILED", g["detail"]]
        for gate, g in verdict["gates"].items()
    ]
    lines += _table(["criterion", "result", "detail"], rows)

    lines += ["## Scores by window", ""]
    rows = []
    for r in results:
        for name in names:
            m = r["metrics"][name]
            rows += [
                [str(r["window"]), r["days"], name]
                + [_num(m["mae"], ".4f"), _num(m["rmsse"], ".4f"), _num(m["bias"], "+.4f")]
            ]
    lines += _table(["window", "days", "forecast", "MAE", "RMSSE", "bias"], rows)

    lines += ["## Pooled MAE by segment (binding segments marked)", ""]
    segments = sorted({s for r in results for s in r["segments"][CANDIDATE]})
    rows = []
    for s in segments:
        row = [s, "yes" if s in BINDING_SEGMENTS else "no"]
        for name in names:
            total = sum(r["segments"][name].get(s, {"abs": 0.0})["abs"] for r in results)
            cells = sum(r["segments"][name].get(s, {"cells": 0})["cells"] for r in results)
            row.append(_num(total / cells, ".4f") if cells else "n/a")
        rows.append(row)
    lines += _table(["segment", "binding", *names], rows)

    lines += ["## Absolute bias by weekday, mean across windows (weekday 1 first)", ""]
    rows = [
        [name]
        + [_num(v, ".4f") for v in np.abs([r["weekday_bias"][name] for r in results]).mean(0)]
        for name in names
    ]
    lines += _table(["forecast", *[f"day {d}" for d in range(1, 8)]], rows)

    lines += ["## Simulated average stock at a 95% fill rate", ""]
    rows = []
    for r in results:
        cov = r["coverage"]
        rows.append(
            [str(r["window"]), r["days"]]
            + [_num(r["stock"][n], ".1f") for n in INVENTORY_NAMES]
            + [_num(r["order_share"][n], ".3f") for n in INVENTORY_NAMES[1:]]
            + [f"{cov['scored_cells']:,} / {cov['eligible_cells']:,}"]
        )
    header = ["window", "days", *[f"{n} (simulated)" for n in INVENTORY_NAMES]]
    header += [f"{n} order share, k=1" for n in INVENTORY_NAMES[1:]] + ["scored / on-sale"]
    lines += _table(header, rows)

    lines += ["## Training cost per fit", ""]
    rows = []
    for r in results:
        for label, fit in r.get("fits", {}).items():
            peak = fit.get("peak_memory_bytes")
            rows.append(
                [str(r["window"]), label, f"{fit['rows']:,}", str(fit["sampled_series"])]
                + [f"{fit['seconds']:.0f}", _num(peak / 1024**3 if peak else None, ".2f")]
            )
    lines += _table(["window", "fit", "rows", "sampled series", "seconds", "peak GB"], rows)
    return "\n".join(lines)


def run_windows(sales, mask, prices, calendar, splits, out_dir, provenance) -> list[dict]:
    """Per window: direct_past (main and origin-28 fits), direct_planned (main fit), scoring."""
    wday = calendar.set_index("d")["wday"]
    results = []
    for number, split in enumerate(splits, start=1):
        started = time.perf_counter()
        last = int(split.train_days[-1][2:])
        past = direct_window(
            sales, mask, prices, calendar, split, CANDIDATE, SAMPLE_SIZE, SEED, ROUNDS
        )
        planned, planned_fit = direct_forecast(
            sales, mask, prices, calendar, last, PLANNED, SAMPLE_SIZE, SEED, ROUNDS
        )
        direct = {CANDIDATE: past["forecast"], PLANNED: planned, "backcast": past["backcast"]}
        result, forecasts = evaluate_window(
            sales[split.valid_days].to_numpy(dtype=float),
            mask[split.valid_days].to_numpy(dtype=bool),
            sales[split.train_days].to_numpy(dtype=float),
            mask[split.train_days].to_numpy(dtype=bool),
            wday.loc[split.train_days].to_numpy(),
            wday.loc[split.valid_days].to_numpy(),
            direct,
        )
        days = f"{split.valid_days[0]} to {split.valid_days[-1]}"
        fits = {
            f"{CANDIDATE} main": past["fits"]["main"],
            f"{CANDIDATE} origin-28": past["fits"]["backcast"],
            f"{PLANNED} main": planned_fit,
        }
        result |= {"window": number, "days": days, "fits": fits}
        info = {"window": number, "days": days, "sample_size": SAMPLE_SIZE, "rounds": ROUNDS}
        save_forecast_set(
            Path(out_dir) / f"direct_{split.valid_days[0]}.npz",
            forecasts | {"direct_past_backcast": past["backcast"]},
            sales["id"],
            split.valid_days,
            info,
            provenance,
        )
        results.append(result)
        print(f"window {number} | {days} | {time.perf_counter() - started:.0f} s", flush=True)
    return results


def _load(raw_dir: Path):
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=CALENDAR_COLUMNS)
    prices = pd.read_csv(raw_dir / "sell_prices.csv")
    return sales, calendar, prices, on_sale_mask(sales, prices, calendar)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Frozen direct-model experiment (decision 0008).")
    parser.add_argument("--dry-run", action="store_true", help="checks only, trains nothing")
    parser.add_argument("--measure-one-window", action="store_true")
    parser.add_argument("--config", default=CANDIDATE, choices=[CANDIDATE, PLANNED])
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    args = parser.parse_args(argv)

    sales = pd.read_csv(args.raw_dir / "sales_train_validation.csv")
    splits = rolling_splits(sales, n_windows=N_PROFILE_WINDOWS, end_offset=END_OFFSET)
    check_profile_windows(splits)
    sha, clean = git_state(REPO_ROOT)
    fingerprint = dataset_fingerprint(args.raw_dir)
    report_path = REPO_ROOT / "experiments" / REPORT_NAME
    print(f"windows: {splits[0].valid_days[0]} to {splits[-1].valid_days[-1]} ({len(splits)})")
    print(f"commit: {sha}, clean: {clean}")
    print(f"dataset sha256: {fingerprint}")
    print(f"report exists already: {report_path.exists()}")
    if args.dry_run:
        return 0

    if args.measure_one_window:
        sales, calendar, prices, mask = _load(args.raw_dir)
        out = direct_window(sales, mask, prices, calendar, splits[0], args.config)
        for label, fit in out["fits"].items():
            peak = fit["peak_memory_bytes"]
            gb = f"{peak / 1024**3:.2f} GB" if peak else "unreadable"
            print(f"{args.config} {label}: {fit['rows']:,} rows, {fit['seconds']:.0f} s, peak {gb}")
            print("  limits:", "; ".join(limit_problems(fit)) or "within 15 min and 5 GB")
        return 0

    if not clean:
        raise SystemExit("The git working tree is not clean: commit or stash first")
    if report_path.exists():
        raise SystemExit(f"{REPORT_NAME} exists: the experiment runs once")
    sales, calendar, prices, mask = _load(args.raw_dir)
    provenance = {"git_sha": sha, "git_clean": clean, "dataset_sha256": fingerprint}
    results = run_windows(sales, mask, prices, calendar, splits, FORECAST_DIR, provenance)
    verdict = check_criteria(criteria_data(results))
    report = render_direct_report(results, verdict, provenance)
    report_path.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
