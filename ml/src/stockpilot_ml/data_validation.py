"""Structural checks for the raw M5 files, run before any modelling.

Each validator returns a list of readable problems. An empty list means the frame passed.
Validators report every problem they find instead of stopping at the first one.
"""

import re

import pandas as pd

SALES_ID_COLUMNS = ["id", "item_id", "dept_id", "cat_id", "store_id", "state_id"]
CALENDAR_COLUMNS = [
    "date", "wm_yr_wk", "weekday", "wday", "month", "year", "d",
    "event_name_1", "event_type_1", "event_name_2", "event_type_2",
    "snap_CA", "snap_TX", "snap_WI",
]  # fmt: skip
_DAY_COLUMN = re.compile(r"d_(\d+)")


def validate_sales(sales: pd.DataFrame) -> list[str]:
    """Check a sales_train_* frame: id columns, unique ids, d_1..d_N, no missing or negative."""
    issues = [
        f"Missing required column: {column}"
        for column in SALES_ID_COLUMNS
        if column not in sales.columns
    ]
    if "id" in sales.columns:
        duplicates = int(sales["id"].duplicated().sum())
        if duplicates:
            issues.append(f"Duplicate id values: {duplicates}")

    day_numbers: dict[str, int] = {}
    for column in sales.columns:
        match = _DAY_COLUMN.fullmatch(str(column))
        if match:
            day_numbers[str(column)] = int(match.group(1))
    if not day_numbers:
        issues.append("No day columns (d_1, d_2, ...) found")
        return issues
    if sorted(day_numbers.values()) != list(range(1, len(day_numbers) + 1)):
        issues.append("Day columns are not contiguous from d_1")

    values = sales[list(day_numbers)].apply(pd.to_numeric, errors="coerce")
    missing = int(values.isna().sum().sum())
    if missing:
        issues.append(f"Missing or non-numeric sales values: {missing}")
    negative = int((values < 0).sum().sum())
    if negative:
        issues.append(f"Negative sales values: {negative}")
    return issues


def validate_calendar(calendar: pd.DataFrame) -> list[str]:
    """Check a calendar frame: required columns, daily dates without gaps, d_1.. labels."""
    issues = [
        f"Missing required column: {column}"
        for column in CALENDAR_COLUMNS
        if column not in calendar.columns
    ]
    if "date" in calendar.columns:
        dates = pd.to_datetime(calendar["date"], format="%Y-%m-%d", errors="coerce")
        unparseable = int(dates.isna().sum())
        if unparseable:
            issues.append(f"Unparseable dates: {unparseable}")
        valid = dates.dropna()
        duplicates = int(valid.duplicated().sum())
        if duplicates:
            issues.append(f"Duplicate dates: {duplicates}")
        steps = valid.drop_duplicates().sort_values().diff().dropna()
        gaps = int((steps != pd.Timedelta(days=1)).sum())
        if gaps:
            issues.append(f"Gap in dates: {gaps} place(s) where days are not consecutive")
    if "d" in calendar.columns:
        expected = [f"d_{n}" for n in range(1, len(calendar) + 1)]
        if calendar["d"].tolist() != expected:
            issues.append("Day labels in 'd' must run d_1, d_2, ... in row order")
    return issues
