"""Profile-only step for decision 0008: segment sizes on d_1074 to d_1437.

Reads training-day sales and the price-based on-sale mask only. It reads no sales values
from the validation days, no forecasts and no model. Its output fixes which segments can
bind the experiment, before anything is trained or scored.
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT, moving_average_forecast
from stockpilot_ml.compare import CALENDAR_COLUMNS
from stockpilot_ml.diagnostics import series_profile
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.forecast_store import dataset_fingerprint, git_state
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.split import Split

FIRST_DAY, LAST_DAY, HORIZON, N_PROFILE_WINDOWS, END_OFFSET = 1074, 1437, 28, 13, 476
PROFILE_DAYS = 365
MIN_CELLS, MIN_SERIES = 10_000, 100
REPORT_NAME = "profile_d1074_d1437.md"


def check_profile_windows(splits: list[Split]) -> None:
    """Accept only the frozen windows: 13 consecutive 28-day windows, d_1074 to d_1437."""
    problem = len(splits) != N_PROFILE_WINDOWS
    expected = FIRST_DAY
    for split in splits:
        first = int(split.valid_days[0][2:])
        last = int(split.valid_days[-1][2:])
        problem |= first != expected or last != first + HORIZON - 1
        problem |= len(split.valid_days) != HORIZON
        problem |= int(split.train_days[-1][2:]) != first - 1
        expected = last + 1
    if problem or expected - 1 != LAST_DAY:
        raise ValueError(
            f"Windows differ from the frozen range (d_{FIRST_DAY} to d_{LAST_DAY}, "
            f"{N_PROFILE_WINDOWS} windows of {HORIZON} days)"
        )


def profile_window(train, train_mask, valid_on_sale) -> pd.DataFrame:
    """Series and scored cells per segment for one window.

    A cell is scored if the series is on sale that day and has an `ma28` forecast, which
    needs at least one on-sale day in the last 28 training days.
    """
    train = np.asarray(train, dtype=float)
    train_mask = np.asarray(train_mask, dtype=bool)
    valid_on_sale = np.asarray(valid_on_sale, dtype=bool)
    if train.shape != train_mask.shape or valid_on_sale.shape[0] != train.shape[0]:
        raise ValueError("train, train mask and validation mask must share the series axis")
    profile = series_profile(train, train_mask, days=PROFILE_DAYS)
    has_ma28 = ~np.isnan(moving_average_forecast(train, train_mask, 1, window=28))[:, 0]
    cells = valid_on_sale & has_ma28[:, None]
    labels = (profile["demand"].astype(str) + " / " + profile["volume"].astype(str)).to_numpy()
    rows = []
    for segment in np.unique(labels):
        inside = labels == segment
        per_series = cells[inside].sum(axis=1)
        rows.append(
            {
                "segment": str(segment),
                "series": int(inside.sum()),
                "scored_series": int((per_series > 0).sum()),
                "scored_cells": int(per_series.sum()),
            }
        )
    return pd.DataFrame(rows)


def profile_windows(sales: pd.DataFrame, mask: pd.DataFrame, splits: list[Split]) -> pd.DataFrame:
    """One long frame over all windows. Only training-day sales values are read."""
    frames = []
    for number, split in enumerate(splits, start=1):
        train = sales[split.train_days].to_numpy(dtype=float)
        train_mask = mask[split.train_days].to_numpy(dtype=bool)
        valid_on_sale = mask[split.valid_days].to_numpy(dtype=bool)
        frame = profile_window(train, train_mask, valid_on_sale)
        frame.insert(0, "window", number)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def _pivots(profile: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    def pivot(column: str) -> pd.DataFrame:
        return profile.pivot_table(
            index="segment", columns="window", values=column, aggfunc="sum", fill_value=0
        )

    return pivot("scored_cells"), pivot("scored_series")


def binding_segments(
    profile: pd.DataFrame,
    n_windows: int = N_PROFILE_WINDOWS,
    min_cells: int = MIN_CELLS,
    min_series: int = MIN_SERIES,
) -> list[str]:
    """Segments with enough scored cells and scored series in every window."""
    if profile["window"].nunique() != n_windows:
        raise ValueError(f"Expected {n_windows} windows, got {profile['window'].nunique()}")
    cells, series = _pivots(profile)
    ok = (cells >= min_cells).all(axis=1) & (series.reindex(cells.index) >= min_series).all(axis=1)
    return sorted(str(name) for name in ok.index[ok])


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def render_profile_report(profile: pd.DataFrame, binding: list[str], provenance: dict) -> str:
    cells, series = _pivots(profile)
    lines = [
        "# Segment profile for d_1074 to d_1437 (decision 0008, profile-only step)",
        "",
        "Generated by `python -m stockpilot_ml.profile_windows`.",
        "",
        "## Setup",
        "",
        f"- Commit: {provenance['git_sha']} (working tree clean: {provenance['git_clean']}).",
        f"- Dataset fingerprint (SHA-256 of the three raw files): {provenance['dataset_sha256']}.",
        "- It reads no sales values from the validation days, no forecasts and no model.",
        f"- Segments: demand type x volume tier from the last {PROFILE_DAYS} training days.",
        "- A cell is scored if the series is on sale that day (price mask) and has an `ma28`",
        "  forecast. A scored series has at least one scored cell in the segment.",
        f"- Binding: at least {MIN_CELLS:,} scored cells and {MIN_SERIES} scored series in",
        f"  every one of the {N_PROFILE_WINDOWS} windows.",
        "  A segment missing from a window counts as 0.",
        "",
        "## Binding set",
        "",
    ]
    rows = [
        [
            str(name),
            f"{int(cells.loc[name].min()):,}",
            str(int(series.loc[name].min())),
            "yes" if name in binding else "no",
        ]
        for name in cells.index
    ]
    lines += _table(["segment", "min scored cells", "min scored series", "binding"], rows)
    lines += ["## Scored cells by window", ""]
    header = ["segment"] + [f"w{w}" for w in cells.columns]
    lines += _table(header, [[str(n)] + [f"{int(v):,}" for v in cells.loc[n]] for n in cells.index])
    lines += ["## Scored series by window", ""]
    lines += _table(header, [[str(n)] + [str(int(v)) for v in series.loc[n]] for n in cells.index])
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Profile-only step (decision 0008).")
    parser.add_argument("--dry-run", action="store_true", help="checks only, writes nothing")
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
    if not clean:
        raise SystemExit("The git working tree is not clean: commit or stash first")
    if report_path.exists():
        raise SystemExit(f"{REPORT_NAME} exists: the profile runs once")

    calendar = pd.read_csv(args.raw_dir / "calendar.csv", usecols=CALENDAR_COLUMNS)
    prices = pd.read_csv(args.raw_dir / "sell_prices.csv")
    mask = on_sale_mask(sales, prices, calendar)
    profile = profile_windows(sales, mask, splits)
    provenance = {"git_sha": sha, "git_clean": clean, "dataset_sha256": fingerprint}
    report = render_profile_report(profile, binding_segments(profile), provenance)
    report_path.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
