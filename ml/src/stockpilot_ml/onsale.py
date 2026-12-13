"""On-sale mask: whether each series had a price in the week of each day.

M5 has no price rows for weeks when an item was not sold in a store. Zeros on those days
are "not on sale", not "zero demand", so targets and metrics should use this mask.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.eda import DEFAULT_RAW_DIR, day_columns


def on_sale_mask(sales: pd.DataFrame, prices: pd.DataFrame, calendar: pd.DataFrame) -> pd.DataFrame:
    """Boolean frame, one row per sales id and one column per day, True when a price exists."""
    columns = day_columns(sales)
    week_of_day = calendar.set_index("d")["wm_yr_wk"].reindex(columns)
    if week_of_day.isna().any():
        missing = week_of_day.index[week_of_day.isna()][0]
        raise ValueError(f"Day {missing} is not in the calendar")

    weeks = pd.Index(np.sort(calendar["wm_yr_wk"].unique()))
    series = pd.MultiIndex.from_frame(sales[["item_id", "store_id"]])
    rows = series.get_indexer(pd.MultiIndex.from_frame(prices[["item_id", "store_id"]]))
    week_positions = weeks.get_indexer(prices["wm_yr_wk"])
    keep = (rows >= 0) & (week_positions >= 0)

    priced = np.zeros((len(sales), len(weeks)), dtype=bool)
    priced[rows[keep], week_positions[keep]] = True
    day_weeks = weeks.get_indexer(week_of_day)
    return pd.DataFrame(priced[:, day_weeks], index=sales["id"].to_numpy(), columns=columns)


def mid_history_gaps(mask: pd.DataFrame) -> pd.Series:
    """Per series: days without a price that come after the series' first priced day."""
    values = mask.to_numpy()
    seen_price = np.logical_or.accumulate(values, axis=1)
    return pd.Series((seen_price & ~values).sum(axis=1), index=mask.index)


def sales_on_unpriced_days(sales: pd.DataFrame, mask: pd.DataFrame) -> int:
    """Number of cells with a sale on a day the series has no price."""
    quantities = sales[list(mask.columns)].to_numpy()
    return int(((quantities > 0) & ~mask.to_numpy()).sum())


def zero_share_on_sale(sales: pd.DataFrame, mask: pd.DataFrame) -> float:
    """Share of on-sale cells where nothing was sold."""
    quantities = sales[list(mask.columns)].to_numpy()
    on_sale = mask.to_numpy()
    return float(((quantities == 0) & on_sale).sum() / on_sale.sum())


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw_dir / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)
    gaps = mid_history_gaps(mask)
    cells = mask.size
    print(f"series: {len(mask)}, days: {mask.shape[1]}, cells: {cells}")
    print(f"on-sale share of all cells: {mask.to_numpy().mean():.4f}")
    print(f"series with mid-history gaps: {int((gaps > 0).sum())}")
    print(f"mid-history gap cells: {int(gaps.sum())}")
    print(f"sales on unpriced days: {sales_on_unpriced_days(sales, mask)}")
    print(f"zero share, all cells: {float((sales[list(mask.columns)] == 0).to_numpy().mean()):.4f}")
    print(f"zero share, on-sale cells only: {zero_share_on_sale(sales, mask):.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
