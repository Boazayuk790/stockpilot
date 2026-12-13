import pandas as pd

from stockpilot_ml.prices import price_vs_first_sale

N_DAYS = 14


def make_calendar() -> pd.DataFrame:
    days = range(1, N_DAYS + 1)
    return pd.DataFrame(
        {
            "d": [f"d_{day}" for day in days],
            "wm_yr_wk": [11101 if day <= 7 else 11102 for day in days],
        }
    )


def sales_row(series_id: str, item: str, first_day: int | None) -> dict:
    row: dict = {"id": series_id, "item_id": item, "store_id": "S"}
    for day in range(1, N_DAYS + 1):
        row[f"d_{day}"] = 1 if day == first_day else 0
    return row


def make_prices(rows: list[tuple[str, int]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item_id": [item for item, _ in rows],
            "store_id": "S",
            "wm_yr_wk": [week for _, week in rows],
            "sell_price": 1.0,
        }
    )


def test_price_vs_first_sale_classifies_every_series():
    sales = pd.DataFrame(
        [
            sales_row("a", "A", 9),  # priced from week 2, sells day 9 (week 2): same week
            sales_row("b", "B", 3),  # priced from week 1, sells day 3 (week 1): same week
            sales_row("c", "C", 2),  # sells day 2 (week 1) but priced only from week 2
            sales_row("d", "D", 4),  # no price rows at all
            sales_row("e", "E", 12),  # priced from week 1, sells day 12 (week 2): priced earlier
        ]
    )
    prices = make_prices([("A", 11102), ("B", 11101), ("B", 11102), ("C", 11102), ("E", 11101)])
    result = price_vs_first_sale(sales, prices, make_calendar())
    assert result["series"] == 5
    assert result["no_price"] == 1
    assert result["sold_before_priced_week"] == 1
    assert result["same_week"] == 2
    assert result["priced_earlier"] == 1
    # leading zeros: A=8, B=2, C=1, D=3, E=11
    assert result["leading_zero_cells"] == 25
    # before the first price: A=7 (days 1-7), B=0, C=1, D=3 (never priced), E=0
    assert result["unpriced_leading_cells"] == 11
    assert result["unpriced_share"] == 11 / 25


def test_series_that_never_sold_are_excluded():
    sales = pd.DataFrame([sales_row("a", "A", 2), sales_row("z", "Z", None)])
    prices = make_prices([("A", 11101), ("Z", 11101)])
    assert price_vs_first_sale(sales, prices, make_calendar())["series"] == 1
