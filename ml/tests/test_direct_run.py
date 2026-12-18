import numpy as np
import pytest

from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.direct_criteria import BENCHMARK, CANDIDATE, REFERENCE, check_criteria
from stockpilot_ml.direct_run import (
    PLANNED,
    criteria_data,
    evaluate_window,
    limit_problems,
    render_direct_report,
)
from stockpilot_ml.metrics import mae

TRAIN_DAYS = 120
PROVENANCE = {"git_sha": "a" * 40, "git_clean": True, "dataset_sha256": "f" * 64}


def inputs(seed=0, n=24, train_value=None, actual_value=None):
    rng = np.random.default_rng(seed)
    train = rng.poisson(2.0, (n, TRAIN_DAYS)).astype(float)
    actual = rng.poisson(2.0, (n, 28)).astype(float)
    if train_value is not None:
        train[:] = train_value
    if actual_value is not None:
        actual[:] = actual_value
    mask = np.ones((n, TRAIN_DAYS), dtype=bool)
    valid = np.ones((n, 28), dtype=bool)
    wd_train = np.arange(TRAIN_DAYS) % 7 + 1
    wd_valid = np.arange(TRAIN_DAYS, TRAIN_DAYS + 28) % 7 + 1
    return actual, valid, train, mask, wd_train, wd_valid


def direct_like(train, mask):
    forecast = moving_average_forecast(train, mask, 28)
    back = moving_average_forecast(train[:, :-28], mask[:, :-28], 28)
    return {CANDIDATE: forecast, PLANNED: forecast.copy(), "backcast": back}


def run(seed=0, direct=None, **kwargs):
    args = inputs(seed, **kwargs)
    chosen = direct if direct is not None else direct_like(args[2], args[3])
    return evaluate_window(*args, chosen)


def test_a_direct_forecast_equal_to_ma28_scores_and_simulates_the_same():
    result, _ = run()
    assert result["metrics"][CANDIDATE] == result["metrics"][REFERENCE]
    assert result["stock"][CANDIDATE] == pytest.approx(result["stock"][REFERENCE], nan_ok=True)
    assert result["order_share"][CANDIDATE] == 0.0


def test_scored_cells_are_one_set_and_exclude_series_without_a_direct_forecast():
    args = inputs()
    direct = direct_like(args[2], args[3])
    direct[CANDIDATE][0] = np.nan
    result, forecasts = evaluate_window(*args, direct)
    assert result["coverage"]["scored_cells"] == 23 * 28
    assert result["coverage"]["simulated_series"] == 23
    assert result["metrics"][REFERENCE]["mae"] == pytest.approx(
        mae(args[0][1:], forecasts[REFERENCE][1:], args[1][1:])
    )
    total = sum(s["cells"] for s in result["segments"][REFERENCE].values())
    assert total == 23 * 28


def test_weekday_bias_is_hand_computed():
    result, _ = run(train_value=1.0, actual_value=2.0)  # MA28 = 1, actual 2: bias -0.5
    assert result["weekday_bias"][REFERENCE] == pytest.approx([-0.5] * 7)
    assert result["metrics"][REFERENCE]["bias"] == pytest.approx(-0.5)


def test_simulated_stock_is_hand_computed():
    result, _ = run(n=3, train_value=1.0, actual_value=1.0)  # 133 / 28 per series
    assert result["stock"][REFERENCE] == pytest.approx(3 * 133 / 28)
    assert result["fill_rates"][REFERENCE][0] == 1.0


def test_thirteen_windows_feed_the_criteria_checker_and_the_report():
    results = []
    for number in range(1, 14):
        result, _ = run(seed=number)
        results.append(result | {"window": number, "days": f"d_{number} to d_{number + 27}"})
    data = criteria_data(results)
    binding = tuple(data[CANDIDATE]["segments"])
    verdict = check_criteria(data, binding=binding)
    assert set(verdict["gates"]) == {
        "mae",
        "rmsse",
        "segments",
        "bias",
        "weekday_bias",
        "inventory",
    }
    assert all(len(data[n]["mae"]) == 13 for n in (CANDIDATE, REFERENCE, BENCHMARK))
    report = render_direct_report(results, verdict, PROVENANCE)
    assert "simulated" in report and "d_1074 to d_1437" in report
    assert ("PASSED" in report) or ("FAILED" in report)
    assert "holdout" in report and "not run" in report


def test_the_fit_limits_are_fifteen_minutes_and_five_gigabytes():
    gb = 1024**3
    assert limit_problems({"seconds": 900, "peak_memory_bytes": 5 * gb}) == []
    assert len(limit_problems({"seconds": 901, "peak_memory_bytes": 6 * gb})) == 2
    assert limit_problems({"seconds": 10, "peak_memory_bytes": None}) == [
        "peak memory could not be read"
    ]
