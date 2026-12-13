import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from stockpilot_ml.baselines import Evaluation, evaluate, make_forecasts
from stockpilot_ml.rolling import (
    WindowResult,
    evaluate_windows,
    horizon_week_mae,
    render_report,
    rolling_splits,
    summarise,
    worst_days,
)


def day_names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def make_world(n_days: int = 100):
    """Series a is always on sale. Series b launches on day 80."""
    numbers = np.arange(1, n_days + 1)
    days = day_names(1, n_days)
    values = np.vstack([numbers, np.where(numbers >= 80, 2 * numbers, 0)])
    on_sale = np.vstack([numbers >= 1, numbers >= 80])
    sales = pd.DataFrame(values, columns=days)
    sales.insert(0, "id", ["a", "b"])
    mask = pd.DataFrame(on_sale, index=["a", "b"], columns=days)
    calendar = pd.DataFrame(
        {
            "d": days,
            "date": pd.date_range("2011-01-29", periods=n_days).strftime("%Y-%m-%d"),
            "wday": (numbers - 1) % 7 + 1,
            "event_name_1": np.where(numbers == 75, "SuperBowl", None),
            "event_name_2": None,
        }
    )
    return sales, mask, calendar


def splits_of(sales):
    return rolling_splits(sales, n_windows=4, horizon=7)


def empty_sales(n_days: int) -> pd.DataFrame:
    return pd.DataFrame([[0] * n_days], columns=day_names(1, n_days))


# --- windows


def test_four_windows_are_the_last_four_blocks_in_time_order():
    splits = rolling_splits(empty_sales(1913))
    assert [s.valid_days[0] for s in splits] == ["d_1802", "d_1830", "d_1858", "d_1886"]
    for split in splits:
        start = int(split.valid_days[0][2:])
        assert split.valid_days == day_names(start, start + 27)
        assert split.train_days == day_names(1, start - 1)
    assert splits[-1].valid_days[-1] == "d_1913"


def test_order_comes_from_day_numbers_not_column_position():
    frame = empty_sales(100)[day_names(1, 100)[::-1]]
    splits = rolling_splits(frame, n_windows=2, horizon=7)
    assert [s.valid_days for s in splits] == [day_names(87, 93), day_names(94, 100)]


@pytest.mark.parametrize("n_days", [1914, 1941])
def test_holdout_days_are_refused(n_days):
    with pytest.raises(ValueError, match="holdout"):
        rolling_splits(empty_sales(n_days))


@pytest.mark.parametrize(("n_windows", "horizon"), [(0, 28), (4, 0), (4, 28)])
def test_impossible_windows_raise(n_windows, horizon):
    with pytest.raises(ValueError, match="window"):
        rolling_splits(empty_sales(100), n_windows=n_windows, horizon=horizon)


def test_missing_day_raises():
    with pytest.raises(ValueError, match="contiguous"):
        rolling_splits(empty_sales(100).drop(columns=["d_5"]), n_windows=2, horizon=7)


# --- rules and leakage


def test_each_window_is_scored_by_the_same_rules():
    sales, mask, calendar = make_world()
    splits = splits_of(sales)
    results = evaluate_windows(sales, mask, calendar, splits)
    for split, result in zip(splits, results, strict=True):
        forecasts = make_forecasts(sales, mask, calendar, split)
        assert result.evaluation == evaluate(sales, mask, forecasts, split)


def test_a_window_ignores_everything_after_it():
    sales, mask, calendar = make_world()
    first = splits_of(sales)[:1]
    before = evaluate_windows(sales, mask, calendar, first)[0]
    later = day_names(80, 100)
    changed_sales, changed_mask = sales.copy(), mask.copy()
    changed_sales[later] = 999
    changed_mask[later] = ~changed_mask[later]
    after = evaluate_windows(changed_sales, changed_mask, calendar, first)[0]
    assert before.evaluation == after.evaluation
    assert_frame_equal(before.daily, after.daily)


def test_forecasts_ignore_the_window_and_later():
    sales, mask, calendar = make_world()
    for split in splits_of(sales):
        later = day_names(int(split.valid_days[0][2:]), 100)
        changed_sales, changed_mask = sales.copy(), mask.copy()
        changed_sales[later] = 999
        changed_mask[later] = ~changed_mask[later]
        before = make_forecasts(sales, mask, calendar, split)
        after = make_forecasts(changed_sales, changed_mask, calendar, split)
        for name in before:
            np.testing.assert_array_equal(before[name], after[name])


def test_cold_start_series_are_excluded_and_reported():
    sales, mask, calendar = make_world()
    results = evaluate_windows(sales, mask, calendar, splits_of(sales))
    found = [
        (r.evaluation.on_sale_cells, r.evaluation.scored_cells, r.evaluation.cold_start_series)
        for r in results
    ]
    assert found == [(7, 7, 1), (14, 7, 1), (14, 14, 0), (14, 14, 0)]


def test_daily_errors_add_up_to_the_window_mae():
    sales, mask, calendar = make_world()
    for result in evaluate_windows(sales, mask, calendar, splits_of(sales)):
        for name, metrics in result.evaluation.metrics.items():
            rows = result.daily[result.daily["baseline"] == name]
            assert rows["abs_error"].sum() / rows["cells"].sum() == pytest.approx(metrics["mae"])


# --- aggregation and report


def make_result(naive: tuple[float, float], average: tuple[float, float]) -> WindowResult:
    metrics = {
        "naive": {"mae": naive[0], "rmsse": naive[1]},
        "average": {"mae": average[0], "rmsse": average[1]},
    }
    split = splits_of(make_world()[0])[0]
    return WindowResult(split, Evaluation(metrics, 1, 1, 0), pd.DataFrame())


def test_summary_aggregates_windows():
    table = summarise([make_result((2, 1.0), (3, 0.9)), make_result((4, 0.6), (1, 0.7))])
    naive = table.loc["naive"]
    assert (naive["mae_mean"], naive["mae_min"], naive["mae_max"]) == (3, 2, 4)
    assert (naive["mae_wins"], naive["rmsse_wins"]) == (1, 1)
    assert table.loc["average", "mae_mean"] == 2
    assert table.loc["average", "rmsse_mean"] == pytest.approx(0.8)


def test_horizon_weeks_pool_cells_and_worst_days_rank_by_mae():
    daily = pd.DataFrame(
        {
            "baseline": "naive",
            "d": ["d_1", "d_2", "d_8"],
            "horizon_day": [1, 2, 8],
            "cells": [1, 3, 2],
            "abs_error": [4.0, 0.0, 10.0],
            "actual": [2.0, 6.0, 5.0],
        }
    )
    weeks = horizon_week_mae(daily)
    assert weeks.loc["naive", 1] == 1.0  # (4 + 0) / (1 + 3)
    assert weeks.loc["naive", 2] == 5.0
    assert worst_days(daily, n=2)["d"].tolist() == ["d_8", "d_1"]


def test_report_documents_the_method_and_the_holdout():
    sales, mask, calendar = make_world()
    results = evaluate_windows(sales, mask, calendar, splits_of(sales))
    text = render_report(results, calendar)
    assert "d_1914 to d_1941" in text
    assert "d_73 to d_79" in text
    assert "| moving_average_28 |" in text
