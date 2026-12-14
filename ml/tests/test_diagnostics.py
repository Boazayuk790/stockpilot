import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.baselines import make_forecasts
from stockpilot_ml.diagnostics import (
    breakdown,
    error_concentration,
    excess_by_series,
    extra_benchmarks,
    pool,
    render_diagnostics,
    series_profile,
    weekday_mean_forecast,
    window_arrays,
)
from stockpilot_ml.split import Split


def day_names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def small_world(n_days: int = 60):
    levels = np.arange(1, 7)
    days = day_names(1, n_days)
    values = np.tile(levels[:, None], (1, n_days)) + (np.arange(n_days) % 3)[None, :]
    sales = pd.DataFrame(values, columns=days)
    sales.insert(0, "id", [f"s{k}" for k in range(6)])
    mask = pd.DataFrame(True, index=sales["id"], columns=days)
    calendar = pd.DataFrame({"d": days, "wday": np.arange(n_days) % 7 + 1})
    return sales, mask, calendar, Split(day_names(1, 32), day_names(33, 60))


def test_profile_separates_regular_intermittent_and_missing_history():
    train = np.array([[1] * 8, [0, 0, 0, 5, 0, 0, 0, 5], [0] * 8, [0] * 8])
    mask = np.array([[True] * 8, [True] * 8, [False] * 8, [True] * 8])
    profile = series_profile(train, mask)
    assert profile["demand"].tolist() == ["regular", "intermittent", "no_history", "no_sales"]
    assert profile["volume"].tolist() == ["medium", "high", "none", "low"]
    assert profile["mean_sales"].iloc[1] == pytest.approx(1.25)


def test_volume_tiers_are_equal_thirds_by_training_mean():
    train = np.tile(np.arange(1, 7)[:, None], (1, 10))
    profile = series_profile(train, np.ones_like(train, dtype=bool))
    assert profile["volume"].tolist() == ["low", "low", "medium", "medium", "high", "high"]


def test_breakdown_groups_cells_and_skips_masked_ones():
    actual = np.array([[1.0, 2.0, 3.0, 4.0]])
    forecast = np.array([[2.0, 2.0, 5.0, 4.0]])
    cells = np.array([[True, True, True, False]])
    labels = np.array([["a", "a", "b", "b"]])
    table = breakdown(actual, {"f": forecast}, cells, labels).set_index("group")
    assert table.loc["a", "cells"] == 2 and table.loc["b", "cells"] == 1
    assert table.loc["a", "mae"] == pytest.approx(0.5)
    assert table.loc["a", "bias"] == pytest.approx(1 / 3)
    assert table.loc["b", "mae"] == pytest.approx(2.0)
    assert table.loc["b", "bias"] == pytest.approx(2 / 3)


def test_excess_is_positive_where_the_model_is_worse():
    actual = np.array([[1.0, 1.0], [2.0, 2.0]])
    model = np.array([[2.0, 2.0], [2.0, 2.0]])
    reference = np.array([[1.0, 1.0], [3.0, 3.0]])
    cells = np.ones((2, 2), dtype=bool)
    np.testing.assert_array_equal(excess_by_series(actual, model, reference, cells), [2.0, -2.0])


def test_error_concentration_is_the_share_held_by_the_top_series():
    actual = np.zeros((3, 1))
    forecast = np.array([[1.0], [3.0], [6.0]])
    shares = error_concentration(actual, forecast, np.ones((3, 1), dtype=bool), top=(1, 2))
    assert shares == {1: pytest.approx(0.6), 2: pytest.approx(0.9)}


def test_weekday_mean_uses_same_weekday_on_sale_days_and_never_zero_fills():
    train = np.arange(1, 15, dtype=float)[None, :]
    weekdays = list(range(1, 8)) * 2
    on_sale = np.ones((1, 14), dtype=bool)
    np.testing.assert_allclose(
        weekday_mean_forecast(train, on_sale, weekdays, [1, 2]), [[4.5, 5.5]]
    )
    on_sale[0, 7] = False
    np.testing.assert_allclose(
        weekday_mean_forecast(train, on_sale, weekdays, [1, 2]), [[1.0, 5.5]]
    )
    assert np.isnan(weekday_mean_forecast(train, np.zeros((1, 14), bool), weekdays, [1])).all()


def test_extra_benchmarks_read_training_days_only():
    sales, mask, calendar, split = small_world()
    before = extra_benchmarks(sales, mask, calendar, split)
    assert set(before) == {
        "moving_average_7",
        "moving_average_14",
        "moving_average_56",
        "weekday_mean_4",
    }
    expected = sales[split.train_days[-7:]].to_numpy(dtype=float).mean(axis=1)
    np.testing.assert_allclose(before["moving_average_7"][:, 0], expected)
    changed = sales.copy()
    changed[split.valid_days] = 999
    after = extra_benchmarks(changed, mask, calendar, split)
    for name in before:
        np.testing.assert_array_equal(before[name], after[name])


def test_pooling_and_report_smoke():
    sales, mask, calendar, split = small_world()
    saved = make_forecasts(sales, mask, calendar, split)
    average = saved["moving_average_28"]
    saved = saved | {"lgbm_no_price": average + 0.5, "lgbm_planned": average + 1.0}
    windows = [window_arrays(sales, mask, calendar, split, saved, n) for n in (1, 2)]
    pooled = pool(windows)
    assert pooled["actual"].shape == (6, 56)
    assert pooled["demand"].shape == (6, 56) and pooled["horizon_day"].max() == 28
    assert pooled["demand_volume"].shape == (6, 56)
    assert set(np.unique(pooled["demand_volume"])) == {
        "regular / low",
        "regular / medium",
        "regular / high",
    }
    text = render_diagnostics(pooled, 365, ["- note"])
    assert "## By volume tier" in text
    assert "## Demand type x volume tier" in text
    assert "weekday_mean_4" in text and "moving_average_7" in text
    assert "- note" in text
