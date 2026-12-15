"""Rolling-origin evaluation of the baselines. The final holdout is never loaded."""

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT, Evaluation, evaluate, make_forecasts
from stockpilot_ml.eda import DEFAULT_RAW_DIR, day_columns
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.split import M5_HORIZON, Split

N_WINDOWS = 4
# d_1914 to d_1941 are reserved for one final assessment of a chosen model.
HOLDOUT_FIRST_DAY = 1914
DEFAULT_REPORT = REPO_ROOT / "experiments" / "rolling_origin.md"


@dataclass(frozen=True)
class WindowResult:
    split: Split
    evaluation: Evaluation
    daily: pd.DataFrame


def rolling_splits(
    sales: pd.DataFrame,
    n_windows: int = N_WINDOWS,
    horizon: int = M5_HORIZON,
    end_offset: int = 0,
) -> list[Split]:
    """Consecutive non-overlapping windows, oldest first.

    The last window ends `end_offset` days before the last day (0 = the last day).
    """
    days = day_columns(sales)
    if days != [f"d_{n}" for n in range(1, len(days) + 1)]:
        raise ValueError("Sales day columns must be contiguous from d_1")
    if len(days) >= HOLDOUT_FIRST_DAY:
        raise ValueError(f"Data reaches the final holdout, which starts at d_{HOLDOUT_FIRST_DAY}")
    if (
        end_offset < 0
        or n_windows < 1
        or horizon < 1
        or n_windows * horizon + end_offset >= len(days)
    ):
        raise ValueError(f"Cannot fit each window and some training into {len(days)} days")
    splits = []
    for back in range(n_windows - 1, -1, -1):
        end = len(days) - end_offset - back * horizon
        splits.append(Split(days[: end - horizon], days[end - horizon : end]))
    return splits


def daily_errors(
    sales: pd.DataFrame, mask: pd.DataFrame, forecasts: dict[str, np.ndarray], split: Split
) -> pd.DataFrame:
    """Per baseline and day, on the same cells that `evaluate` scores."""
    actual = sales[split.valid_days].to_numpy(dtype=float)
    on_sale = mask[split.valid_days].to_numpy(dtype=bool)
    scored = on_sale & np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])
    frames = [
        pd.DataFrame(
            {
                "baseline": name,
                "d": split.valid_days,
                "horizon_day": np.arange(1, len(split.valid_days) + 1),
                "cells": scored.sum(axis=0),
                "abs_error": np.where(scored, np.abs(actual - forecast), 0.0).sum(axis=0),
                "actual": np.where(scored, actual, 0.0).sum(axis=0),
            }
        )
        for name, forecast in forecasts.items()
    ]
    return pd.concat(frames, ignore_index=True)


def evaluate_windows(
    sales: pd.DataFrame, mask: pd.DataFrame, calendar: pd.DataFrame, splits: list[Split]
) -> list[WindowResult]:
    results = []
    for split in splits:
        forecasts = make_forecasts(sales, mask, calendar, split)
        evaluation = evaluate(sales, mask, forecasts, split)
        daily = daily_errors(sales, mask, forecasts, split)
        results.append(WindowResult(split, evaluation, daily))
    return results


def summarise(results: list[WindowResult]) -> pd.DataFrame:
    """Mean, range and number of windows won, with every window weighted equally."""
    columns = {}
    for metric in ("mae", "rmsse"):
        table = pd.DataFrame(
            [{name: m[metric] for name, m in r.evaluation.metrics.items()} for r in results]
        )
        columns[f"{metric}_mean"] = table.mean()
        columns[f"{metric}_min"] = table.min()
        columns[f"{metric}_max"] = table.max()
        wins = table.idxmin(axis=1).value_counts()
        columns[f"{metric}_wins"] = wins.reindex(table.columns, fill_value=0)
    return pd.DataFrame(columns)


def horizon_week_mae(daily: pd.DataFrame) -> pd.DataFrame:
    """MAE per baseline (rows) and week of the forecast horizon (columns)."""
    weeks = daily.assign(week=(daily["horizon_day"] - 1) // 7 + 1)
    sums = weeks.groupby(["baseline", "week"], sort=False)[["abs_error", "cells"]].sum()
    return (sums["abs_error"] / sums["cells"]).unstack("week")


def worst_days(daily: pd.DataFrame, n: int = 3) -> pd.DataFrame:
    """The n days with the highest MAE for each baseline."""
    ranked = daily.assign(mae=daily["abs_error"] / daily["cells"])
    ranked = ranked.sort_values("mae", ascending=False)
    return ranked.groupby("baseline", sort=False).head(n)


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def _events(by_day: pd.DataFrame, day: str) -> list[str]:
    return [str(v) for v in by_day.loc[day, ["event_name_1", "event_name_2"]] if pd.notna(v)]


def render_report(results: list[WindowResult], calendar: pd.DataFrame) -> str:
    by_day = calendar.set_index("d")
    daily = pd.concat([r.daily for r in results], ignore_index=True)
    windows, scores = [], []
    for number, result in enumerate(results, start=1):
        days, found = result.split.valid_days, result.evaluation
        first, last = days[0], days[-1]
        windows.append(
            [
                str(number),
                f"{first} to {last}",
                f"{by_day.loc[first, 'date']} to {by_day.loc[last, 'date']}",
                str(found.cold_start_series),
                f"{found.scored_cells} / {found.on_sale_cells}",
                str(sum(bool(_events(by_day, day)) for day in days)),
            ]
        )
        for name, m in found.metrics.items():
            skipped = str(int(m["undefined_mase"]))
            scores.append([str(number), name, f"{m['mae']:.4f}", f"{m['rmsse']:.4f}", skipped])
    summary = [
        [
            name,
            f"{row['mae_mean']:.4f}",
            f"{row['mae_min']:.4f} to {row['mae_max']:.4f}",
            str(int(row["mae_wins"])),
            f"{row['rmsse_mean']:.4f}",
            f"{row['rmsse_min']:.4f} to {row['rmsse_max']:.4f}",
            str(int(row["rmsse_wins"])),
        ]
        for name, row in summarise(results).iterrows()
    ]
    weekly = horizon_week_mae(daily)
    weekly_rows = [[name, *[f"{v:.4f}" for v in row]] for name, row in weekly.iterrows()]
    worst = [
        [
            row.baseline,
            row.d,
            by_day.loc[row.d, "date"],
            ", ".join(_events(by_day, row.d)) or "none",
            f"{row.mae:.4f}",
            f"{row.actual / row.cells:.4f}",
            f"{row.abs_error / row.actual:.4f}" if row.actual else "n/a",
        ]
        for row in worst_days(daily).sort_values(["baseline", "mae"]).itertuples()
    ]
    lines = [
        "# Rolling-origin evaluation of the baselines",
        "",
        "Generated by `python -m stockpilot_ml.rolling`.",
        "",
        "## Method",
        "",
        "- Consecutive, non-overlapping windows. Each trains on all earlier days only.",
        "- Same rules in every window: on-sale cells where every baseline has a forecast.",
        "  MASE and RMSSE scales use that window's training days. RMSSE is unweighted.",
        "- Aggregates weight each window equally. A win is the lowest value in a window.",
        "- Final holdout: d_1914 to d_1941. Not analysed or scored; the code refuses it.",
        "  Only structural checks (shape, missing, negative) have read that file.",
        "- The last window (d_1886 to d_1913) had been examined before this evaluation.",
        "",
        "## Windows",
        "",
        *_table(
            ["window", "days", "dates", "cold-start", "scored / on-sale", "event days"], windows
        ),
        "## Scores by window",
        "",
        *_table(["window", "baseline", "MAE", "RMSSE", "series skipped"], scores),
        "## Across windows",
        "",
        *_table(
            ["baseline", "mean MAE", "MAE range", "MAE wins"]
            + ["mean RMSSE", "RMSSE range", "RMSSE wins"],
            summary,
        ),
        "## MAE by week of the horizon (all windows)",
        "",
        *_table(["baseline", *[f"week {week}" for week in weekly.columns]], weekly_rows),
        "## Three worst days per baseline",
        "",
        "A high-volume day raises MAE by itself, so mean sales and WAPE are shown too.",
        "",
        *_table(["baseline", "day", "date", "event", "MAE", "mean sales", "WAPE"], worst),
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(
        raw_dir / "calendar.csv",
        usecols=["d", "date", "wm_yr_wk", "wday", "event_name_1", "event_name_2"],
    )
    prices = pd.read_csv(raw_dir / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)
    results = evaluate_windows(sales, mask, calendar, rolling_splits(sales))
    report = render_report(results, calendar)
    DEFAULT_REPORT.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
