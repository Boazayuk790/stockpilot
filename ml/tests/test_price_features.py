import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from stockpilot_ml.price_features import (
    CONFIGS,
    build_price_features,
    series_launching_in_origin_week,
)


def day_names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def make_world():
    """Week w is days 7w-6 to 7w. A costs 10+w. B launches in week 5 and costs 100+w."""
    sales = pd.DataFrame(0, index=range(2), columns=day_names(1, 80))
    sales.insert(0, "id", ["a", "b"])
    sales.insert(1, "item_id", ["A", "B"])
    sales.insert(2, "store_id", "S")
    calendar = pd.DataFrame(
        {"d": day_names(1, 140), "wm_yr_wk": [11100 + (n - 1) // 7 + 1 for n in range(1, 141)]}
    )
    rows = [("A", w, 10.0 + w) for w in range(1, 21)]
    rows += [("B", w, 100.0 + w) for w in range(5, 21)]
    prices = pd.DataFrame(
        {
            "item_id": [item for item, _, _ in rows],
            "store_id": "S",
            "wm_yr_wk": [11100 + week for _, week, _ in rows],
            "sell_price": [price for _, _, price in rows],
        }
    )
    return sales, prices, calendar


def build(day: int, config: str = "planned", prices: pd.DataFrame | None = None):
    sales, default, calendar = make_world()
    used = default if prices is None else prices
    return build_price_features(sales, used, calendar, [f"d_{day}"], config).set_index("id")


def without(week: int) -> pd.DataFrame:
    prices = make_world()[1]
    return prices[~((prices["item_id"] == "A") & (prices["wm_yr_wk"] == 11100 + week))]


def test_past_only_reads_only_past_columns():
    result = build(70, "past_only")
    assert list(result.columns) == ["d", "price_asof_28", "price_change_past"]
    assert result.loc["a", "price_asof_28"] == 16.0
    assert result.loc["a", "price_change_past"] == pytest.approx(16 / 12 - 1)


@pytest.mark.parametrize(("day", "price"), [(69, 15.0), (71, 16.0), (76, 16.0), (77, 17.0)])
def test_a_week_still_running_is_not_read(day, price):
    assert build(day, "past_only").loc["a", "price_asof_28"] == price


def test_planned_adds_target_week_price_to_the_past_columns():
    past, planned = build(70, "past_only"), build(70)
    assert_frame_equal(past, planned[past.columns])
    assert planned.loc["a", "price_target"] == 20.0
    assert planned.loc["a", "price_change_planned"] == pytest.approx(20 / 16 - 1)
    assert planned.loc["b", "price_target"] == 110.0


def test_missing_target_price_is_nan():
    a = build(70, prices=without(10)).loc["a"]
    assert np.isnan(a["price_target"]) and np.isnan(a["price_change_planned"])
    assert a["price_asof_28"] == 16.0


def test_missing_past_week_is_nan_without_fallback():
    a = build(70, prices=without(6)).loc["a"]
    assert np.isnan(a["price_asof_28"]) and np.isnan(a["price_change_past"])
    assert np.isnan(a["price_change_planned"])


def test_before_launch_and_before_day_one_are_nan():
    a = build(20).loc["a"]
    assert a["price_target"] == 13.0
    assert np.isnan(a["price_asof_28"]) and np.isnan(a["price_change_planned"])
    b = build(30).loc["b"]
    assert b["price_target"] == 105.0
    assert np.isnan(b["price_asof_28"]) and np.isnan(b["price_change_planned"])


@pytest.mark.parametrize("origin", [35, 45, 58, 66, 79])
def test_past_only_ignores_every_week_not_finished_at_the_origin(origin):
    sales, prices, calendar = make_world()
    targets = day_names(origin + 1, origin + 28)
    args = (calendar, targets, "past_only")
    before = build_price_features(sales, prices, *args)
    later = prices["wm_yr_wk"] > 11100 + origin // 7

    changed = prices.copy()
    changed.loc[later, "sell_price"] *= 9
    assert_frame_equal(before, build_price_features(sales, changed, *args))
    assert_frame_equal(before, build_price_features(sales, prices[~later], *args))

    changed = prices.copy()
    changed.loc[changed["wm_yr_wk"] == 11100 + origin // 7, "sell_price"] *= 9
    assert not before.equals(build_price_features(sales, changed, *args))


def test_planned_ignores_weeks_after_the_target_week():
    prices = make_world()[1]
    changed = prices.copy()
    changed.loc[changed["wm_yr_wk"] > 11110, "sell_price"] *= 9
    assert_frame_equal(build(70), build(70, prices=changed))


@pytest.mark.parametrize("config", list(CONFIGS))
def test_sales_values_never_change_price_features(config):
    sales, prices, calendar = make_world()
    before = build_price_features(sales, prices, calendar, ["d_90"], config)
    sales[day_names(1, 80)] = 999
    assert_frame_equal(before, build_price_features(sales, prices, calendar, ["d_90"], config))


@pytest.mark.parametrize("bad", [0.0, -1.0, np.nan])
def test_invalid_prices_raise(bad):
    prices = make_world()[1]
    prices.loc[0, "sell_price"] = bad
    with pytest.raises(ValueError, match="positive"):
        build(70, prices=prices)


def test_duplicate_price_rows_raise():
    prices = make_world()[1]
    with pytest.raises(ValueError, match="Duplicate"):
        build(70, prices=pd.concat([prices, prices.head(1)]))


def test_bad_requests_raise():
    with pytest.raises(ValueError, match="config"):
        build(70, "everything")
    with pytest.raises(ValueError, match="d_109"):
        build(109)


def test_series_launching_in_the_origin_week_are_counted():
    sales, prices, calendar = make_world()
    counts = [series_launching_in_origin_week(sales, prices, calendar, o) for o in (30, 35, 40)]
    assert counts == [1, 0, 0]
