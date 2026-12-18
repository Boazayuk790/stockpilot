import numpy as np
import pytest

from stockpilot_ml.backtest import common_cells
from stockpilot_ml.baselines import moving_average_forecast
from stockpilot_ml.diagnostics import series_profile
from stockpilot_ml.direct_benchmark import (
    backcast_ma28,
    ma28_adjusted,
    segment_labels,
    weekday_factors,
)
from stockpilot_ml.profile_windows import profile_window


def weekdays(n):
    return (np.arange(n) % 7) + 1


def labels_of(n, name="s"):
    return np.array([name] * n)


# --- weekday factors


def test_weekday_factors_use_the_last_56_on_sale_days_and_are_normalised():
    wd = weekdays(70)
    train = np.ones((1, 70))
    train[0, wd == 1] = 2
    train[0, :14] = 100  # older than 56 days: ignored
    mask = np.ones((1, 70), dtype=bool)
    mondays = 14 + np.flatnonzero(wd[14:] == 1)  # eight days in the last 56
    train[0, mondays[:4]] = 99
    mask[0, mondays[:4]] = False  # off sale: ignored even with a large value
    factors = weekday_factors(train, mask, wd, labels_of(1))["s"]
    assert factors == pytest.approx([1.75] + [0.875] * 6)
    assert factors.mean() == pytest.approx(1.0)


@pytest.mark.parametrize("case", ["no_on_sale", "no_sales", "weekday_never_on_sale"])
def test_undefined_factors_are_neutral(case):
    wd = weekdays(70)
    train = np.full((1, 70), 3.0)
    mask = np.ones((1, 70), dtype=bool)
    if case == "no_on_sale":
        mask[:] = False
    elif case == "no_sales":
        train[:] = 0
    else:
        mask[0, wd == 1] = False
    assert weekday_factors(train, mask, wd, labels_of(1))["s"].tolist() == [1.0] * 7


# --- the full benchmark


def test_a_repeating_weekday_pattern_is_recovered_exactly():
    n = 100
    wd = weekdays(n + 28)
    train = np.where(wd[:n] == 1, 2.0, 1.0)[None, :]
    mask = np.ones((1, n), dtype=bool)
    result = ma28_adjusted(train, mask, wd[:n], wd[n:], labels_of(1))
    assert result[0] == pytest.approx(np.where(wd[n:] == 1, 2.0, 1.0))


def test_each_segment_gets_its_own_weekday_factors():
    n = 100
    wd = weekdays(n + 28)
    train = np.vstack([np.where(wd[:n] == 1, 2.0, 1.0), np.ones(n)])
    mask = np.ones((2, n), dtype=bool)
    result = ma28_adjusted(train, mask, wd[:n], wd[n:], np.array(["spike", "flat"]))
    assert result[0] == pytest.approx(np.where(wd[n:] == 1, 2.0, 1.0))
    assert result[1] == pytest.approx(np.ones(28))


@pytest.mark.parametrize(
    ("old", "new", "bias_factor"), [(2.0, 3.0, 1.5), (2.0, 8.0, 2.0), (4.0, 1.0, 0.5)]
)
def test_bias_factor_scales_and_is_clipped(old, new, bias_factor):
    n = 120
    wd = weekdays(n + 28)
    train = np.full((1, n), old)
    train[0, -28:] = new  # MA28 at the origin is `new`; at origin-28 it was `old`
    mask = np.ones((1, n), dtype=bool)
    result = ma28_adjusted(train, mask, wd[:n], wd[n:], labels_of(1))
    assert result[0] == pytest.approx(np.full(28, new * bias_factor))


def test_backcast_never_reads_the_last_28_training_days():
    rng = np.random.default_rng(3)
    n = 120
    wd = weekdays(n)
    train = rng.integers(0, 6, size=(5, n)).astype(float)
    mask = rng.random((5, n)) > 0.2
    labels = np.array(["a", "a", "b", "b", "b"])
    before = backcast_ma28(train, mask, wd, labels)
    changed, changed_mask = train.copy(), mask.copy()
    changed[:, -28:] += 50
    changed_mask[:, -28:] = ~changed_mask[:, -28:]
    np.testing.assert_array_equal(backcast_ma28(changed, changed_mask, wd, labels), before)
    older = train.copy()
    older[:, -29] = 1000  # the last day the backcast may read
    assert not np.array_equal(backcast_ma28(older, mask, wd, labels), before, equal_nan=True)


def test_series_without_an_ma28_stay_nan_and_the_rest_are_finite_and_non_negative():
    rng = np.random.default_rng(4)
    n = 120
    wd = weekdays(n + 28)
    train = rng.integers(0, 6, size=(4, n)).astype(float)
    mask = np.ones((4, n), dtype=bool)
    mask[0, -28:] = False  # no on-sale day in the last 28 training days
    result = ma28_adjusted(train, mask, wd[:n], wd[n:], labels_of(4))
    assert np.isnan(result[0]).all()
    assert np.isfinite(result[1:]).all()
    assert (result[1:] >= 0).all()


def test_segment_labels_match_the_profile_used_by_the_profile_step():
    rng = np.random.default_rng(1)
    train = rng.integers(0, 4, size=(9, 400)).astype(float)
    mask = rng.random((9, 400)) > 0.1
    profile = series_profile(train, mask, days=365)
    expected = profile["demand"].astype(str) + " / " + profile["volume"].astype(str)
    assert segment_labels(train, mask).tolist() == expected.tolist()


# --- scored cells


def test_scored_cells_are_one_set_for_every_candidate():
    valid = np.ones((3, 4), dtype=bool)
    valid[2, 3] = False
    ma28 = np.ones((3, 4))
    ma28[0, 0] = np.nan
    direct = np.ones((3, 4))
    direct[1, 1] = np.nan
    forecasts = {"ma28": ma28, "ma28_adjusted": ma28.copy(), "direct_past": direct}
    cells = common_cells(valid, forecasts)
    expected = valid.copy()
    expected[0, 0] = expected[1, 1] = False
    assert (cells == expected).all()
    reordered = dict(reversed(list(forecasts.items())))
    assert (common_cells(valid, reordered) == cells).all()


def test_scored_cells_equal_the_cells_counted_by_the_profile_step():
    rng = np.random.default_rng(5)
    n = 400
    wd = weekdays(n + 28)
    train = rng.integers(0, 6, size=(12, n)).astype(float)
    mask = rng.random((12, n)) > 0.1
    mask[0, -28:] = False  # no MA28 forecast
    mask[1, :] = False  # no history at all
    valid = rng.random((12, 28)) > 0.2
    ma28 = moving_average_forecast(train, mask, 28, window=28)
    adjusted = ma28_adjusted(train, mask, wd[:n], wd[n:], segment_labels(train, mask))
    direct = np.ones((12, 28))  # a model forecasts every series
    cells = common_cells(valid, {"ma28": ma28, "adjusted": adjusted, "direct": direct})
    counted = profile_window(train, mask, valid)["scored_cells"].sum()
    assert cells.sum() == counted
    assert 0 < cells.sum() < valid.sum()
