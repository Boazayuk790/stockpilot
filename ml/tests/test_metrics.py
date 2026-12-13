import numpy as np
import pytest

from stockpilot_ml.metrics import (
    count_undefined,
    mae,
    mase,
    mase_per_series,
    naive_scale,
    rmse,
    rmsse,
    rmsse_per_series,
    wape,
)

T = True
F = False


def test_mae_rmse_wape_on_all_cells():
    actual = np.array([[1, 2, 3]])
    forecast = np.array([[2, 2, 5]])
    mask = np.array([[T, T, T]])
    assert mae(actual, forecast, mask) == pytest.approx(1.0)  # (1 + 0 + 2) / 3
    assert rmse(actual, forecast, mask) == pytest.approx(np.sqrt(5 / 3))  # (1 + 0 + 4) / 3
    assert wape(actual, forecast, mask) == pytest.approx(0.5)  # 3 / 6


def test_mask_excludes_cells_from_every_metric():
    actual = np.array([[1, 2, 3]])
    forecast = np.array([[2, 2, 5]])
    mask = np.array([[T, T, F]])  # the badly forecast third cell is not on sale
    assert mae(actual, forecast, mask) == pytest.approx(0.5)
    assert rmse(actual, forecast, mask) == pytest.approx(np.sqrt(0.5))
    assert wape(actual, forecast, mask) == pytest.approx(1 / 3)


def test_wape_is_nan_when_total_actual_is_zero():
    actual = np.array([[0, 0]])
    forecast = np.array([[1, 1]])
    mask = np.array([[T, T]])
    assert mae(actual, forecast, mask) == pytest.approx(1.0)
    assert np.isnan(wape(actual, forecast, mask))


def test_metrics_with_no_on_sale_cells_are_nan():
    actual = np.array([[1, 2]])
    forecast = np.array([[1, 2]])
    mask = np.array([[F, F]])
    assert np.isnan(mae(actual, forecast, mask))
    assert np.isnan(rmse(actual, forecast, mask))
    assert np.isnan(wape(actual, forecast, mask))


def test_shape_mismatch_raises():
    with pytest.raises(ValueError, match="shape"):
        mae(np.zeros((1, 3)), np.zeros((1, 2)), np.ones((1, 3), dtype=bool))


def test_naive_scale_mae_and_mse():
    train = np.array([[1, 3, 2, 2]])
    mask = np.array([[T, T, T, T]])
    assert naive_scale(train, mask)[0] == pytest.approx(1.0)  # (2 + 1 + 0) / 3
    assert naive_scale(train, mask, squared=True)[0] == pytest.approx(5 / 3)  # (4 + 1 + 0) / 3


def test_naive_scale_skips_pairs_with_an_unpriced_day():
    train = np.array([[0, 0, 4, 10]])
    mask = np.array([[F, F, T, T]])  # only the pair (day 3, day 4) counts
    assert naive_scale(train, mask)[0] == pytest.approx(6.0)


def test_naive_scale_is_nan_for_constant_or_too_short_series():
    train = np.array([[5, 5, 5], [0, 0, 7]])
    mask = np.array([[T, T, T], [F, F, T]])  # zero scale, and a single on-sale day
    assert np.isnan(naive_scale(train, mask)).all()


def test_mase_scale_comes_from_training_only():
    train = np.array([[1, 3, 2, 2]])  # naive scale is exactly 1.0
    train_mask = np.array([[T, T, T, T]])
    forecast = np.array([[1, 1]])
    mask = np.array([[T, T]])
    low = np.array([[2, 2]])
    high = np.array([[3, 3]])
    # The scale stays 1.0, so MASE equals the validation MAE whatever the actuals are.
    assert mase(low, forecast, mask, train, train_mask) == pytest.approx(1.0)
    assert mase(high, forecast, mask, train, train_mask) == pytest.approx(2.0)


def test_rmsse_uses_squared_naive_scale():
    train = np.array([[1, 3, 2, 2]])  # squared naive scale is 5/3
    train_mask = np.array([[T, T, T, T]])
    actual = np.array([[2, 2]])
    forecast = np.array([[1, 1]])  # validation MSE is 1
    mask = np.array([[T, T]])
    expected = np.sqrt(1 / (5 / 3))
    assert rmsse(actual, forecast, mask, train, train_mask) == pytest.approx(expected)


def test_undefined_series_are_excluded_from_the_mean_and_counted():
    train = np.array([[1, 3, 2, 2], [5, 5, 5, 5]])  # the second series has zero scale
    train_mask = np.ones((2, 4), dtype=bool)
    actual = np.array([[2, 2], [5, 5]])
    forecast = np.array([[1, 1], [5, 5]])
    mask = np.ones((2, 2), dtype=bool)
    per_series = mase_per_series(actual, forecast, mask, train, train_mask)
    assert per_series[0] == pytest.approx(1.0)
    assert np.isnan(per_series[1])
    assert count_undefined(per_series) == 1
    assert mase(actual, forecast, mask, train, train_mask) == pytest.approx(1.0)
    assert np.isnan(rmsse_per_series(actual, forecast, mask, train, train_mask)[1])


def test_series_count_mismatch_raises():
    ones = np.ones((2, 2), dtype=bool)
    with pytest.raises(ValueError, match="series"):
        mase_per_series(
            np.zeros((2, 2)), np.zeros((2, 2)), ones, np.zeros((1, 4)), np.ones((1, 4), dtype=bool)
        )
