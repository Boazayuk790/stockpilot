"""Price features in two configurations. A missing price is NaN, never zero or filled.

past_only reads only price weeks that had finished 28 days before the target day.
planned also reads the target week's price, assuming it was set in advance.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.eda import DEFAULT_RAW_DIR, day_columns
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.split import M5_HORIZON

KEY = ["item_id", "store_id"]
PAST_COLUMNS = ("price_asof_28", "price_change_past")
CONFIGS = {
    "past_only": PAST_COLUMNS,
    "planned": (*PAST_COLUMNS, "price_target", "price_change_planned"),
}


def _weeks(calendar: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Week of each day number, and the last day of each week."""
    days = pd.DataFrame({"day": calendar["d"].str[2:].astype(int), "week": calendar["wm_yr_wk"]})
    return days.set_index("day")["week"], days.groupby("week")["day"].max()


def build_price_features(
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: pd.DataFrame,
    target_days: list[str],
    config: str,
) -> pd.DataFrame:
    """One row per series and requested day, ordered by series, then by the requested days."""
    if config not in CONFIGS:
        raise ValueError(f"Unknown config {config}: expected one of {list(CONFIGS)}")
    if not (prices["sell_price"] > 0).all():
        raise ValueError("Prices must be positive; express a missing price as a missing row")
    if prices.duplicated([*KEY, "wm_yr_wk"]).any():
        raise ValueError("Duplicate price rows")
    week_of_day, week_end = _weeks(calendar)
    targets = np.array([int(day[2:]) for day in target_days])
    n_days = len(day_columns(sales))
    if targets.max() > n_days + M5_HORIZON:
        raise ValueError(f"d_{targets.max()} is more than {M5_HORIZON} days after d_{n_days}")
    if not set(targets) <= set(week_of_day.index):
        raise ValueError("A target day is not in the calendar")

    weeks = week_end.index
    series = pd.MultiIndex.from_frame(sales[KEY])
    rows = series.get_indexer(pd.MultiIndex.from_frame(prices[KEY]))
    columns = weeks.get_indexer(prices["wm_yr_wk"])
    keep = (rows >= 0) & (columns >= 0)
    matrix = np.full((len(sales), len(weeks)), np.nan)
    matrix[rows[keep], columns[keep]] = prices["sell_price"].to_numpy(dtype=float)[keep]

    def take(positions: np.ndarray) -> np.ndarray:
        values = np.full((len(sales), len(positions)), np.nan)
        found = positions >= 0
        values[:, found] = matrix[:, positions[found]]
        return values

    def finished_by(days: np.ndarray) -> np.ndarray:
        return take(np.searchsorted(week_end.to_numpy(), days, side="right") - 1)

    def week_containing(days: np.ndarray) -> np.ndarray:
        return take(weeks.get_indexer(week_of_day.reindex(days)))

    recent = finished_by(targets - M5_HORIZON)
    values = {
        "price_asof_28": recent,
        "price_change_past": recent / finished_by(targets - 2 * M5_HORIZON) - 1,
    }
    if config == "planned":
        target = week_containing(targets)
        values["price_target"] = target
        values["price_change_planned"] = target / week_containing(targets - M5_HORIZON) - 1

    keys = {
        "id": np.repeat(sales["id"].to_numpy(), len(targets)),
        "d": np.tile(np.array(target_days, dtype=object), len(sales)),
    }
    return pd.DataFrame(keys | {name: values[name].ravel() for name in CONFIGS[config]})


def series_launching_in_origin_week(
    sales: pd.DataFrame, prices: pd.DataFrame, calendar: pd.DataFrame, origin: int
) -> int:
    """Series whose first price is in a week still running at the origin day."""
    week_of_day, week_end = _weeks(calendar)
    week = week_of_day[origin]
    if week_end[week] <= origin:
        return 0
    first = prices.groupby(KEY)["wm_yr_wk"].min()
    return int((first.reindex(pd.MultiIndex.from_frame(sales[KEY])) == week).sum())


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw_dir / "sell_prices.csv")
    mask = on_sale_mask(sales, prices, calendar)
    for number, split in enumerate(rolling_splits(sales), start=1):
        origin = int(split.train_days[-1][2:])
        launching = series_launching_in_origin_week(sales, prices, calendar, origin)
        print(f"window {number}: series launching in the origin week: {launching}")
        on_sale = mask[split.valid_days].to_numpy().ravel()
        for config, names in CONFIGS.items():
            features = build_price_features(sales, prices, calendar, split.valid_days, config)
            missing = features.loc[on_sale, list(names)].isna().sum()
            print(f"  {config}, missing on on-sale cells: {missing.to_dict()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
