import numpy as np
import pandas as pd

from stockpilot_ml.baselines import (
    Evaluation,
    evaluate,
    make_forecasts,
    moving_average_forecast,
    naive_forecast,
    render_report,
    seasonal_naive_forecast,
)
from stockpilot_ml.split import chronological_split

T = True
F = False


def make_world(n_days: int = 14):
    """Series a is on sale throughout. Series b launches on day 6 (zeros before that)."""
    days = [f"d_{day}" for day in range(1, n_days + 1)]
    numbers = np.arange(1, n_days + 1)
    values = np.vstack([numbers, np.where(numbers > 5, 10 + numbers, 0)])
    on_sale = np.vstack([np.ones(n_days, dtype=bool), numbers > 5])
    sales = pd.DataFrame(values, columns=days)
    sales.insert(0, "id", ["a", "b"])
    mask = pd.DataFrame(on_sale, index=["a", "b"], columns=days)
    calendar = pd.DataFrame({"d": days, "wday": [(day - 1) % 7 + 1 for day in numbers]})
    return sales, mask, calendar


# --- single forecasters


def test_naive_repeats_last_on_sale_value_and_is_nan_without_one():
    train = np.array([[1.0, 2.0, 3.0], [0.0, 0.0, 5.0], [4.0, 9.0, 0.0], [0.0, 0.0, 0.0]])
    mask = np.array([[T, T, T], [F, F, T], [T, T, F], [F, F, F]])
    result = naive_forecast(train, mask, horizon=2)
    assert result.shape == (4, 2)
    np.testing.assert_array_equal(result[:3, 0], [3.0, 5.0, 9.0])
    assert np.isnan(result[3]).all()


def test_moving_average_excludes_unpriced_days():
    train = np.array([[0.0, 0.0, 6.0, 9.0]])
    mask = np.array([[F, F, T, T]])
    result = moving_average_forecast(train, mask, horizon=2, window=3)
    # Counting the pre-launch zero would give (0 + 6 + 9) / 3 = 5.
    np.testing.assert_array_equal(result, [[7.5, 7.5]])


def test_moving_average_is_nan_not_zero_without_on_sale_days():
    train = np.array([[0.0, 0.0, 0.0]])
    mask = np.array([[F, F, F]])
    assert np.isnan(moving_average_forecast(train, mask, horizon=2)).all()


def test_moving_average_is_the_plain_mean_when_always_on_sale():
    train = np.array([[1.0, 2.0, 3.0]])
    mask = np.array([[T, T, T]])
    np.testing.assert_array_equal(moving_average_forecast(train, mask, horizon=1), [[2.0]])


def test_seasonal_naive_uses_most_recent_same_weekday_if_it_was_on_sale():
    train = np.array(
        [[10, 20, 30, 40, 50, 60, 70, 80, 90], [0, 0, 0, 0, 5, 6, 7, 8, 9]], dtype=float
    )
    mask = np.array([[T] * 9, [F, F, F, F, T, T, T, T, T]])
    train_weekdays = [1, 2, 3, 4, 5, 6, 7, 1, 2]
    result = seasonal_naive_forecast(train, mask, train_weekdays, [1, 3, 4, 9])
    expected = np.array([[80, 30, 40, np.nan], [8, np.nan, np.nan, np.nan]])
    np.testing.assert_array_equal(result, expected)


# --- the pipeline


def test_forecasts_do_not_depend_on_validation_data():
    sales, mask, calendar = make_world()
    split = chronological_split(sales, horizon=3)
    before = make_forecasts(sales, mask, calendar, split)
    changed_sales = sales.copy()
    changed_sales[split.valid_days] = 999
    changed_mask = mask.copy()
    changed_mask[split.valid_days] = ~changed_mask[split.valid_days]
    after = make_forecasts(changed_sales, changed_mask, calendar, split)
    assert before.keys() == after.keys()
    for name in before:
        np.testing.assert_array_equal(before[name], after[name])


def test_forecasts_do_react_to_training_data():
    sales, mask, calendar = make_world()
    split = chronological_split(sales, horizon=3)
    before = make_forecasts(sales, mask, calendar, split)
    changed = sales.copy()
    changed.loc[0, "d_11"] = 500  # the last training day
    after = make_forecasts(changed, mask, calendar, split)
    assert not np.array_equal(before["naive"], after["naive"])


def test_forecasts_for_a_newly_launched_product():
    sales, mask, calendar = make_world()
    split = chronological_split(sales, horizon=3)  # train d_1..d_11, valid d_12..d_14
    result = make_forecasts(sales, mask, calendar, split)
    np.testing.assert_array_equal(result["naive"][:, 0], [11.0, 21.0])
    # b: mean of its on-sale days 16..21 is 18.5. Counting its five zeros would give ~10.1.
    np.testing.assert_array_equal(result["moving_average_28"][:, 0], [6.0, 18.5])
    # Validation weekdays are 5, 6, 7. Series b was not on sale on the last weekday-5 day.
    expected = np.array([[5.0, 6.0, 7.0], [np.nan, 16.0, 17.0]])
    np.testing.assert_array_equal(result["seasonal_naive"], expected)


def test_calendar_row_order_does_not_matter():
    sales, mask, calendar = make_world()
    split = chronological_split(sales, horizon=3)
    expected = make_forecasts(sales, mask, calendar, split)
    shuffled = calendar.sample(frac=1, random_state=0)
    result = make_forecasts(sales, mask, shuffled, split)
    for name in expected:
        np.testing.assert_array_equal(result[name], expected[name])


# --- evaluation


def make_eval_world():
    sales = pd.DataFrame(
        {
            "id": ["a", "b"],
            "d_1": [1, 1],
            "d_2": [3, 3],
            "d_3": [2, 2],
            "d_4": [2, 2],
            "d_5": [2, 4],
            "d_6": [2, 4],
        }
    )
    mask = pd.DataFrame(True, index=["a", "b"], columns=[f"d_{n}" for n in range(1, 7)])
    return sales, mask


def test_scoring_uses_only_cells_where_every_baseline_has_a_forecast():
    sales, mask = make_eval_world()
    split = chronological_split(sales, horizon=2)
    forecasts = {
        "f1": np.array([[1.0, 1.0], [2.0, 2.0]]),
        "f2": np.array([[1.0, 1.0], [np.nan, np.nan]]),
    }
    result = evaluate(sales, mask, forecasts, split)
    assert (result.on_sale_cells, result.scored_cells, result.cold_start_series) == (4, 2, 0)
    for name in ("f1", "f2"):  # f1 is not scored on series b, where it has an error of 2
        metrics = result.metrics[name]
        assert metrics["mae"] == 1.0
        assert metrics["rmse"] == 1.0
        assert metrics["wape"] == 0.5
        assert metrics["mase"] == 1.0
        assert np.isclose(metrics["rmsse"], np.sqrt(0.6))
        assert metrics["undefined_mase"] == 1.0  # series b has no scored cell


def test_cold_start_series_are_counted():
    sales, mask = make_eval_world()
    split = chronological_split(sales, horizon=2)
    mask.loc["b", split.train_days] = False
    forecasts = {"f": np.array([[1.0, 1.0], [np.nan, np.nan]])}
    assert evaluate(sales, mask, forecasts, split).cold_start_series == 1


# --- report


def test_report_states_the_decisions_and_the_numbers():
    evaluation = Evaluation(
        metrics={
            "naive": {
                "mae": 1.0,
                "rmse": 2.0,
                "wape": 0.5,
                "mase": 1.25,
                "rmsse": 0.75,
                "undefined_mase": 3.0,
            }
        },
        on_sale_cells=100,
        scored_cells=90,
        cold_start_series=7,
    )
    evidence = {
        "zero_share_all": 0.682,
        "zero_share_on_sale": 0.597,
        "unpriced_leading_share": 0.9931,
        "sales_on_unpriced_days": 0.0,
    }
    setup = {"train_range": "d_1 to d_5", "valid_range": "d_6 to d_7", "versions": "test"}
    text = render_report(evaluation, evidence, setup)
    assert "| naive | 1.0000 | 2.0000 | 0.5000 | 1.2500 | 0.7500 | 3 |" in text
    assert "99.3%" in text
    assert "never filled with zero" in text
    assert "cold-start" in text.lower()
