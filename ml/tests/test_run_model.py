import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.baselines import evaluate, make_forecasts
from stockpilot_ml.model import CONFIGS
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.run_model import (
    ModelWindow,
    peak_memory_gb,
    render_model_report,
    score_window,
    summarise_scores,
)
from stockpilot_ml.split import Split

N_DAYS = 200
HISTORY = 100
ROUNDS = 20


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
            "date": pd.date_range("2011-01-29", periods=260).strftime("%Y-%m-%d"),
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


@pytest.fixture(scope="module")
def scored():
    sales, mask, prices, calendar = make_world()
    splits = rolling_splits(sales, n_windows=2, horizon=28)
    windows = [
        score_window(sales, mask, calendar, prices, split, HISTORY, ROUNDS) for split in splits
    ]
    return sales, mask, calendar, splits, windows


def test_baseline_rows_are_unchanged_by_adding_the_model(scored):
    sales, mask, calendar, splits, windows = scored
    for split, window in zip(splits, windows, strict=True):
        alone = evaluate(sales, mask, make_forecasts(sales, mask, calendar, split), split)
        assert window.scored_cells == alone.scored_cells
        assert window.on_sale_cells == alone.on_sale_cells
        for name, metrics in alone.metrics.items():
            assert window.scores[name]["mae"] == pytest.approx(metrics["mae"])
            assert window.scores[name]["rmsse"] == pytest.approx(metrics["rmsse"], nan_ok=True)


def test_scores_cover_every_baseline_and_every_model_config(scored):
    sales, mask, calendar, splits, windows = scored
    baselines = set(make_forecasts(sales, mask, calendar, splits[0]))
    expected = baselines | {f"lgbm_{name}" for name in CONFIGS}
    for window in windows:
        assert set(window.scores) == expected
        assert window.seconds > 0
        for values in window.scores.values():
            assert set(values) == {"mae", "rmsse", "bias"}


def test_bias_is_computed_on_the_scored_cells(scored):
    sales, mask, calendar, splits, windows = scored
    for split, window in zip(splits, windows, strict=True):
        forecasts = make_forecasts(sales, mask, calendar, split)
        actual = sales[split.valid_days].to_numpy(dtype=float)
        cells = mask[split.valid_days].to_numpy(dtype=bool)
        cells = cells & np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])
        for name, forecast in forecasts.items():
            expected = (forecast - actual)[cells].sum() / actual[cells].sum()
            assert window.scores[name]["bias"] == pytest.approx(expected)


def fake_window(scores: dict[str, dict[str, float]]) -> ModelWindow:
    return ModelWindow(Split(["d_1"], ["d_2"]), scores, 10, 10, 1.5)


def fake_windows() -> list[ModelWindow]:
    first = {
        "moving_average_28": {"mae": 1.0, "rmsse": 0.8, "bias": -0.1},
        "lgbm_planned": {"mae": 1.2, "rmsse": 0.7, "bias": 0.1},
    }
    second = {
        "moving_average_28": {"mae": 2.0, "rmsse": 0.9, "bias": -0.3},
        "lgbm_planned": {"mae": 1.8, "rmsse": 0.95, "bias": 0.3},
    }
    return [fake_window(first), fake_window(second)]


def test_summary_means_and_wins_against_the_reference():
    table = summarise_scores(fake_windows())
    model, reference = table.loc["lgbm_planned"], table.loc["moving_average_28"]
    assert model["mae_mean"] == pytest.approx(1.5)
    assert (model["mae_wins"], model["rmsse_wins"]) == (1, 1)
    assert (reference["mae_wins"], reference["rmsse_wins"]) == (0, 0)
    assert model["bias_mean"] == pytest.approx(0.2)
    assert reference["bias_mean"] == pytest.approx(-0.2)
    assert model["abs_bias_mean"] == pytest.approx(0.2)


def test_report_documents_the_method_bias_and_holdout():
    text = render_model_report(fake_windows(), history_days=365, num_rounds=300, peak_gb=3.25)
    assert "Bias = sum(forecast - actual) / sum(actual)" in text
    assert "d_1914 to d_1941" in text
    assert "365" in text and "300" in text
    assert "| lgbm_planned |" in text and "| moving_average_28 |" in text
    assert "3.25" in text


def test_peak_memory_is_positive():
    assert peak_memory_gb() > 0


def test_each_window_keeps_the_forecasts_it_was_scored_on(scored):
    sales, mask, calendar, splits, windows = scored
    for window in windows:
        assert set(window.forecasts) == set(window.scores)
        for forecast in window.forecasts.values():
            assert forecast.shape == (len(sales), 28)
