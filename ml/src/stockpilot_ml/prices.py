"""Compare each series' first sale with the first week it has a price."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.eda import DEFAULT_RAW_DIR, first_sale_day


def price_vs_first_sale(
    sales: pd.DataFrame, prices: pd.DataFrame, calendar: pd.DataFrame
) -> dict[str, float]:
    """Classify series by first priced week vs first sale week, and size the unpriced zeros.

    Series that never sold are excluded. A leading zero is a day before the first sale.
    It counts as "unpriced" when it falls before the first day of the first priced week.
    """
    days = pd.DataFrame({"day": calendar["d"].str[2:].astype(int), "week": calendar["wm_yr_wk"]})
    week_of_day = days.set_index("day")["week"]
    first_day_of_week = days.groupby("week")["day"].min()
    priced_week = prices.groupby(["item_id", "store_id"])["wm_yr_wk"].min()

    keys = pd.MultiIndex.from_frame(sales[["item_id", "store_id"]])
    frame = pd.DataFrame({"first_sale": first_sale_day(sales).to_numpy()}, index=keys).dropna()
    frame["sale_week"] = week_of_day.reindex(frame["first_sale"].astype(int)).to_numpy()
    frame["priced_week"] = priced_week.reindex(frame.index).to_numpy()

    has_price = frame["priced_week"].notna()
    priced = frame[has_price]
    priced_weeks = priced["priced_week"].astype(int)
    first_priced_day = first_day_of_week.reindex(priced_weeks).to_numpy()

    leading = int((frame["first_sale"] - 1).sum())
    unpriced = int(
        (frame.loc[~has_price, "first_sale"] - 1).sum()
        + (np.minimum(first_priced_day, priced["first_sale"].to_numpy()) - 1).sum()
    )
    return {
        "series": len(frame),
        "no_price": int((~has_price).sum()),
        "sold_before_priced_week": int((priced["sale_week"] < priced_weeks).sum()),
        "same_week": int((priced["sale_week"] == priced_weeks).sum()),
        "priced_earlier": int((priced["sale_week"] > priced_weeks).sum()),
        "leading_zero_cells": leading,
        "unpriced_leading_cells": unpriced,
        "unpriced_share": unpriced / leading if leading else 0.0,
    }


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw_dir / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    for name, value in price_vs_first_sale(sales, prices, calendar).items():
        print(f"{name}: {value:.4f}" if isinstance(value, float) else f"{name}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
