"""First-look statistics for the M5 sales frames."""

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"
_DAY_COLUMN = re.compile(r"d_(\d+)")


def day_columns(sales: pd.DataFrame) -> list[str]:
    """The d_N columns, ordered by day number (not alphabetically)."""
    found = [
        (int(match.group(1)), str(column))
        for column in sales.columns
        if (match := _DAY_COLUMN.fullmatch(str(column)))
    ]
    return [column for _, column in sorted(found)]


def zero_share(sales: pd.DataFrame) -> float:
    """Share of all series-day cells that are exactly zero."""
    return float((sales[day_columns(sales)] == 0).to_numpy().mean())


def zero_share_by(sales: pd.DataFrame, column: str) -> pd.Series:
    """Zero share per group of the given column (every row has the same number of days)."""
    per_row = (sales[day_columns(sales)] == 0).mean(axis=1)
    return per_row.groupby(sales[column]).mean()


def first_sale_day(sales: pd.DataFrame) -> pd.Series:
    """1-based day number of the first sale per series, indexed by id. NaN if never sold."""
    positive = (sales[day_columns(sales)] > 0).to_numpy()
    numbers = np.array([int(column[2:]) for column in day_columns(sales)])
    first = numbers[positive.argmax(axis=1)]
    return pd.Series(np.where(positive.any(axis=1), first, np.nan), index=sales["id"])


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    days = len(day_columns(sales))
    print(f"series: {len(sales)}, days: {days}")
    print(f"overall zero share: {zero_share(sales):.3f}")
    for column in ("cat_id", "state_id"):
        print(f"zero share by {column}:")
        print(zero_share_by(sales, column).round(3).to_string())
    first = first_sale_day(sales)
    print(f"series never sold: {int(first.isna().sum())}")
    print(f"series with first sale after day 1: {int((first > 1).sum())}")
    print(f"series with first sale after day 365: {int((first > 365).sum())}")
    print("first sale day, percentiles of series that sold at least once:")
    print(first.dropna().quantile([0.5, 0.9, 0.99, 1.0]).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
