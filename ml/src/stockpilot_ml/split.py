"""Chronological train/validation split. Validation is always the last days, never a sample."""

import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from stockpilot_ml.eda import DEFAULT_RAW_DIR, day_columns

M5_HORIZON = 28


@dataclass(frozen=True)
class Split:
    train_days: list[str]
    valid_days: list[str]


def chronological_split(sales: pd.DataFrame, horizon: int = M5_HORIZON) -> Split:
    """Last `horizon` days (by day number) are validation, all earlier days are training."""
    days = day_columns(sales)
    if horizon < 1 or horizon >= len(days):
        raise ValueError(
            f"horizon must be between 1 and {len(days) - 1} for {len(days)} days, got {horizon}"
        )
    return Split(train_days=days[:-horizon], valid_days=days[-horizon:])


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=["d", "date"]).set_index("d")["date"]
    split = chronological_split(sales)
    for name, days in (("train", split.train_days), ("valid", split.valid_days)):
        print(
            f"{name}: {days[0]} to {days[-1]} ({len(days)} days), "
            f"{calendar[days[0]]} to {calendar[days[-1]]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
