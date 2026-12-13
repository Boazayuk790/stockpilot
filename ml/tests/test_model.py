import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.model import CONFIGS, FEATURE_COLUMNS, forecast_window, training_data
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.split import chronological_split

N_DAYS = 200
HISTORY = 140
ROUNDS = 30


def day_names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def make_world():
    """Demand triples in cheap weeks. Item C launches on day 148 (week 22)."""
    rng = np.random.default_rng(0)
    every = np.arange(1, 261)
    week = (every - 1) // 7 + 1
    calendar = pd.DataFrame(
        {
            "d": day_names(1, 260),
            "wm_yr_wk": 11100 + week,
            "wday": (every - 1) % 7 + 1,
            "month": (every - 1) // 30 % 12 + 1,
            "event_name_1": None,
            "event_name_2": None,
            "snap_CA": every % 2,
            "snap_TX": every % 3 == 0,
        }
    )
    rows, price_rows = [], []
    for item, dept, level, first_week in [("A", "D1", 2, 1), ("B", "D1", 4, 1), ("C", "D2", 6, 22)]:
        price = rng.choice([1.0, 2.0], size=week.max() + 1)
        for store, state in [("CA_1", "CA"), ("TX_1", "TX")]:
            sold = np.where(price[week[:N_DAYS]] == 1.0, 3 * level, level)
            sold = sold + rng.integers(0, 2, N_DAYS)
            sold[week[:N_DAYS] < first_week] = 0
            row = {"id": f"{item}_{store}", "item_id": item, "dept_id": dept}
            row |= {"store_id": store, "state_id": state}
            rows.append(row | dict(zip(day_names(1, N_DAYS), sold, strict=True)))
            for w in range(first_week, week.max() + 1):
                price_rows.append((item, store, 11100 + w, price[w]))
    sales = pd.DataFrame(rows)
    prices = pd.DataFrame(price_rows, columns=["item_id", "store_id", "wm_yr_wk", "sell_price"])
    mask = on_sale_mask(sales, prices, calendar)
    return sales, mask, prices, calendar


def run(world, split):
    return forecast_window(*world, split, history_days=HISTORY, num_rounds=ROUNDS)


def test_configs_are_nested_and_only_planned_sees_target_prices():
    none, past, planned = (CONFIGS[n] for n in ("no_price", "past_only", "planned"))
    assert past[: len(none)] == none and planned[: len(past)] == past
    assert planned == FEATURE_COLUMNS
    assert not any(name.startswith("price") for name in none)
    assert "price_target" not in past and "price_change_planned" not in past


def test_training_rows_are_the_on_sale_cells_of_the_history_window():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)
    features, labels = training_data(sales, mask, prices, calendar, split, HISTORY)
    days = split.train_days[-HISTORY:]
    on_sale = mask[days].to_numpy()
    assert features.shape == (on_sale.sum(), len(FEATURE_COLUMNS))
    assert features.dtype == np.float32
    np.testing.assert_array_equal(np.sort(labels), np.sort(sales[days].to_numpy()[on_sale]))


def test_unavailable_history_stays_nan():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)
    features, _ = training_data(sales, mask, prices, calendar, split, HISTORY)
    lag = features[:, FEATURE_COLUMNS.index("lag_28")]
    assert np.isnan(lag).sum() == 50  # item C: 25 days in each of two stores
    assert not (lag == 0).any()


def test_training_data_never_reads_the_validation_window():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)
    before = training_data(sales, mask, prices, calendar, split, HISTORY)
    sales[split.valid_days] = 999
    mask[split.valid_days] = ~mask[split.valid_days]
    after = training_data(sales, mask, prices, calendar, split, HISTORY)
    for first, second in zip(before, after, strict=True):
        np.testing.assert_array_equal(first, second)


def test_too_much_history_raises():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)
    with pytest.raises(ValueError, match="history"):
        training_data(sales, mask, prices, calendar, split, 500)


def test_forecasts_are_finite_non_negative_and_reproducible():
    world = make_world()
    split = chronological_split(world[0])
    first, second = run(world, split), run(world, split)
    assert set(first) == set(CONFIGS)
    for name, forecast in first.items():
        assert forecast.shape == (6, 28)
        assert np.isfinite(forecast).all() and (forecast >= 0).all()
        np.testing.assert_array_equal(forecast, second[name])


def test_forecasts_ignore_validation_sales_and_mask():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)
    before = run((sales, mask, prices, calendar), split)
    changed_sales, changed_mask = sales.copy(), mask.copy()
    changed_sales[split.valid_days] = 999
    changed_mask[split.valid_days] = ~changed_mask[split.valid_days]
    after = run((changed_sales, changed_mask, prices, calendar), split)
    for name in CONFIGS:
        np.testing.assert_array_equal(before[name], after[name])


def test_only_the_planned_config_reacts_to_future_prices():
    sales, mask, prices, calendar = make_world()
    split = chronological_split(sales)  # origin d_172 falls inside week 25
    cheap, dear = prices.copy(), prices.copy()
    later = prices["wm_yr_wk"] >= 11125
    cheap.loc[later, "sell_price"] = 1.0
    dear.loc[later, "sell_price"] = 2.0
    low = run((sales, mask, cheap, calendar), split)
    high = run((sales, mask, dear, calendar), split)
    np.testing.assert_array_equal(low["no_price"], high["no_price"])
    np.testing.assert_array_equal(low["past_only"], high["past_only"])
    assert not np.array_equal(low["planned"], high["planned"])
