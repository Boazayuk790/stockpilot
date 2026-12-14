import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.hybrid_experiment import (
    hybrid_forecast,
    render_report,
    route_mask,
    score_window,
)
from stockpilot_ml.split import Split

NAMES = {"moving_average_14", "moving_average_28", "lgbm_planned", "hybrid"}


def day_names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def make_world():
    """s0-s5 sell every day (levels 2 to 7). s6 is intermittent with the highest mean.

    s0 has no on-sale day in the last 14 training days, so MA14 is undefined for it.
    """
    base = np.arange(60)
    rows = [np.full(60, level) + base % 3 for level in range(1, 7)]
    rows.append(np.where(base % 4 == 0, 80, 0))
    sales = pd.DataFrame(np.vstack(rows), columns=day_names(1, 60))
    sales.insert(0, "id", [f"s{k}" for k in range(7)])
    mask = pd.DataFrame(True, index=sales["id"], columns=day_names(1, 60))
    mask.loc["s0", day_names(19, 32)] = False
    return sales, mask, Split(day_names(1, 32), day_names(33, 60))


def training_arrays(sales, mask, split):
    return (
        sales[split.train_days].to_numpy(dtype=float),
        mask[split.train_days].to_numpy(dtype=bool),
    )


def saved_forecasts(sales, mask, split):
    train, on_sale = training_arrays(sales, mask, split)
    average = moving_average_forecast(train, on_sale, 28, window=28)
    return {"moving_average_28": average, "lgbm_planned": average + 1.0}


def test_only_regular_high_volume_series_are_routed_to_the_model():
    sales, mask, split = make_world()
    route = route_mask(*training_arrays(sales, mask, split))
    assert route.tolist() == [False] * 5 + [True, False]  # s6 is high volume but intermittent


def test_hybrid_takes_the_model_where_routed_and_the_fallback_elsewhere():
    route = np.array([True, False])
    model = np.array([[5.0, 5.0], [6.0, 6.0]])
    fallback = np.array([[1.0, 1.0], [2.0, 2.0]])
    np.testing.assert_array_equal(hybrid_forecast(route, model, fallback), [[5, 5], [2, 2]])


def test_all_four_forecasts_are_scored_on_the_same_cells():
    sales, mask, split = make_world()
    result = score_window(sales, mask, split, saved_forecasts(sales, mask, split), 1)
    assert (result["on_sale"], result["scored"]) == (196, 168)  # s0 has no MA14: 28 cells out
    assert set(result["scores"]) == NAMES
    assert result["routed"] == 1


def test_scores_match_an_independent_calculation():
    sales, mask, split = make_world()
    result = score_window(sales, mask, split, saved_forecasts(sales, mask, split), 1)
    train, on_sale = training_arrays(sales, mask, split)
    ma14 = moving_average_forecast(train, on_sale, 28, window=14)
    actual = sales[split.valid_days].to_numpy(dtype=float)
    cells = np.ones(actual.shape, dtype=bool)
    cells[0, :] = False
    mae = np.abs(actual - ma14)[cells].mean()
    bias = (ma14 - actual)[cells].sum() / actual[cells].sum()
    assert result["scores"]["moving_average_14"]["mae"] == pytest.approx(mae)
    assert result["scores"]["moving_average_14"]["bias"] == pytest.approx(bias)


def test_routing_ignores_validation_sales():
    sales, mask, split = make_world()
    saved = saved_forecasts(sales, mask, split)
    before = score_window(sales, mask, split, saved, 1)
    changed = sales.copy()
    changed[split.valid_days] = 999
    after = score_window(changed, mask, split, saved, 1)
    assert after["routed"] == before["routed"]


def test_report_states_the_selection_caveat_and_the_cell_difference():
    sales, mask, split = make_world()
    result = score_window(sales, mask, split, saved_forecasts(sales, mask, split), 1)
    text = render_report([result] * 4, 365)
    assert "optimistic" in text
    assert "model_365d.md" in text
    assert "d_1914 to d_1941" in text
    assert "| hybrid |" in text
