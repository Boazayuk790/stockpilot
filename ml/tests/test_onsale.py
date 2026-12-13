import pandas as pd
import pytest

from stockpilot_ml.onsale import (
    mid_history_gaps,
    on_sale_mask,
    sales_on_unpriced_days,
    zero_share_on_sale,
)

N_DAYS = 14


def make_calendar() -> pd.DataFrame:
    days = range(1, N_DAYS + 1)
    return pd.DataFrame(
        {
            "d": [f"d_{day}" for day in days],
            "wm_yr_wk": [11101 if day <= 7 else 11102 for day in days],
        }
    )


def sales_row(series_id: str, item: str, sold: dict[int, int] | None = None) -> dict:
    sold = sold or {}
    row: dict = {"id": series_id, "item_id": item, "store_id": "S"}
    for day in range(1, N_DAYS + 1):
        row[f"d_{day}"] = sold.get(day, 0)
    return row


def make_prices(rows: list[tuple[str, int]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item_id": [item for item, _ in rows],
            "store_id": "S",
            "wm_yr_wk": [week for _, week in rows],
        }
    )


def make_sales() -> pd.DataFrame:
    return pd.DataFrame(
        [
            sales_row("a", "A", {3: 2, 9: 1}),  # priced from week 2 only; sale on day 3 is unpriced
            sales_row("b", "B", {1: 1, 2: 1}),  # priced in both weeks
            sales_row("c", "C"),  # priced in week 1 only (delisted)
        ]
    )


def make_price_rows() -> pd.DataFrame:
    return make_prices(
        [
            ("A", 11102),
            ("B", 11101),
            ("B", 11102),
            ("C", 11101),
            ("X", 11101),  # not in the sales frame: ignored
            ("A", 99999),  # week not in the calendar: ignored
        ]
    )


def test_mask_marks_days_whose_week_has_a_price():
    mask = on_sale_mask(make_sales(), make_price_rows(), make_calendar())
    assert list(mask.index) == ["a", "b", "c"]
    assert list(mask.columns) == [f"d_{day}" for day in range(1, N_DAYS + 1)]
    assert mask.loc["a"].tolist() == [False] * 7 + [True] * 7
    assert mask.loc["b"].tolist() == [True] * 14
    assert mask.loc["c"].tolist() == [True] * 7 + [False] * 7


def test_mid_history_gaps_count_unpriced_days_after_the_first_price():
    mask = on_sale_mask(make_sales(), make_price_rows(), make_calendar())
    gaps = mid_history_gaps(mask)
    assert gaps["a"] == 0  # leading unpriced days are not gaps
    assert gaps["b"] == 0
    assert gaps["c"] == 7  # delisted after week 1


def test_sales_on_unpriced_days_counts_sales_where_there_is_no_price():
    mask = on_sale_mask(make_sales(), make_price_rows(), make_calendar())
    assert sales_on_unpriced_days(make_sales(), mask) == 1  # series a, day 3


def test_zero_share_on_sale_ignores_unpriced_cells():
    mask = on_sale_mask(make_sales(), make_price_rows(), make_calendar())
    # on-sale cells: a=7, b=14, c=7 = 28. Sales on those: a day 9, b days 1 and 2 = 3 cells.
    assert zero_share_on_sale(make_sales(), mask) == 25 / 28


def test_missing_calendar_day_raises():
    calendar = make_calendar().iloc[:-1]
    with pytest.raises(ValueError, match="d_14"):
        on_sale_mask(make_sales(), make_price_rows(), calendar)
