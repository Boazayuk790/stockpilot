import numpy as np
import pytest

from stockpilot_ml.backtest import build_candidates, common_cells, score_window
from stockpilot_ml.metrics import rmsse

GROUPS = {"all", "routed", "intermittent", "low_volume"}


def world():
    """s0 regular, s1 intermittent, s2 never sells (low volume), s3 never on sale."""
    base = np.arange(60)
    rows = [3 + base % 3, np.where(base % 4 == 0, 8, 0), np.zeros(60), np.full(60, 5)]
    train = np.vstack(rows).astype(float)
    train_mask = np.ones((4, 60), dtype=bool)
    train_mask[3, :] = False
    rng = np.random.default_rng(0)
    actual = rng.integers(0, 9, (4, 10)).astype(float)
    model = rng.uniform(0, 6, (4, 10))
    return train, train_mask, actual, np.ones((4, 10), dtype=bool), model


def run(actual=None):
    train, train_mask, base_actual, valid, model = world()
    actual = base_actual if actual is None else actual
    forecasts = build_candidates(train, train_mask, model)
    return score_window(actual, valid, train, train_mask, forecasts), forecasts, valid, actual


def test_scores_match_an_independent_calculation():
    result, forecasts, valid, actual = run()
    train, train_mask, *_ = world()
    cells = common_cells(valid, forecasts)
    for name, forecast in forecasts.items():
        error = (np.nan_to_num(forecast) - actual)[cells]
        scores = result["scores"][name]
        assert scores["mae"] == pytest.approx(np.abs(error).mean())
        assert scores["bias"] == pytest.approx(error.sum() / actual[cells].sum())
        filled = np.nan_to_num(forecast)
        assert scores["rmsse"] == pytest.approx(rmsse(actual, filled, cells, train, train_mask))


def test_coverage_comes_with_the_scores():
    result, *_ = run()
    assert result["coverage"]["coverage"] == 0.75
    assert result["coverage"]["excluded_series"] == 1


def test_cells_outside_the_common_mask_cannot_change_any_score():
    first, *_ = run()
    _, _, actual, _, _ = world()
    changed = actual.copy()
    changed[3, :] = 999  # the series with no forecast
    second, *_ = run(changed)
    assert first["scores"] == second["scores"]


def test_per_series_errors_add_up_and_are_zero_where_nothing_is_scored():
    result, forecasts, valid, actual = run()
    cells = common_cells(valid, forecasts)
    for name, forecast in forecasts.items():
        per_series = result["parts"][name]["series_abs_error"]
        assert per_series.shape == (4,) and per_series[3] == 0
        total = np.abs(np.nan_to_num(forecast) - actual)[cells].sum()
        assert per_series.sum() == pytest.approx(total)
        assert result["parts"][name]["groups"]["all"]["abs"] == pytest.approx(total)


def test_groups_hold_sums_for_routed_intermittent_and_low_volume_series():
    result, forecasts, _, actual = run()
    groups = result["parts"]["hybrid_a"]["groups"]
    assert set(groups) == GROUPS
    assert [groups[g]["cells"] for g in ("all", "routed", "intermittent", "low_volume")] == [
        30, 10, 10, 10,
    ]  # fmt: skip
    model_error = np.abs(forecasts["lgbm_past_only"][0] - actual[0])
    assert groups["routed"]["abs"] == pytest.approx(model_error.sum())
    assert groups["routed"]["actual"] == pytest.approx(actual[0].sum())
    assert groups["routed"]["err"] == pytest.approx(
        (forecasts["lgbm_past_only"][0] - actual[0]).sum()
    )


def test_hybrid_a_matches_ma28_outside_the_routed_series():
    result, *_ = run()
    for group in ("intermittent", "low_volume"):
        a = result["parts"]["hybrid_a"]["groups"][group]
        ma28 = result["parts"]["moving_average_28"]["groups"][group]
        assert a == ma28


def test_shape_mismatch_raises():
    train, train_mask, actual, valid, model = world()
    forecasts = build_candidates(train, train_mask, model)
    with pytest.raises(ValueError, match="shape"):
        score_window(actual[:, :5], valid, train, train_mask, forecasts)
