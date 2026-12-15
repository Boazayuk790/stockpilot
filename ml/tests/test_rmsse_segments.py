import numpy as np
import pytest

from stockpilot_ml.rmsse_segments import mean_over_windows, segment_rmsse


def world():
    """Naive squared scales are 1, 4 and 9, so a constant error e gives RMSSE e, e/2, e/3."""
    train = np.array(
        [[0, 1] * 5, [0, 2] * 5, [0, 3] * 5, [5] * 10],
        dtype=float,
    )
    train_mask = np.ones(train.shape, dtype=bool)
    actual = np.full((4, 4), 10.0)
    forecasts = {"f1": actual - 1.0, "f2": actual + 2.0}
    cells = np.ones((4, 4), dtype=bool)
    return actual, forecasts, cells, train, train_mask


def test_rmsse_is_the_mean_over_the_series_of_each_group():
    actual, forecasts, cells, train, train_mask = world()
    groups = {"a": np.array([True, True, False, False]), "b": np.array([False, False, True, False])}
    result = segment_rmsse(actual, forecasts, cells, train, train_mask, groups)
    assert result["a"]["f1"]["rmsse"] == pytest.approx((1 + 1 / 2) / 2)
    assert result["a"]["f2"]["rmsse"] == pytest.approx((2 + 2 / 2) / 2)
    assert result["b"]["f1"]["rmsse"] == pytest.approx(1 / 3)
    assert result["a"]["f1"]["series"] == 2 and result["b"]["f1"]["series"] == 1


def test_series_with_an_undefined_scale_or_no_scored_cell_are_skipped_and_counted():
    actual, forecasts, cells, train, train_mask = world()
    cells[1, :] = False  # series 1 has no scored cell
    groups = {"all": np.ones(4, dtype=bool)}  # series 3 is constant, so its scale is undefined
    result = segment_rmsse(actual, forecasts, cells, train, train_mask, groups)
    assert result["all"]["f1"]["rmsse"] == pytest.approx((1 + 1 / 3) / 2)
    assert result["all"]["f1"]["series"] == 2


def test_cells_outside_the_mask_cannot_change_the_result():
    actual, forecasts, cells, train, train_mask = world()
    cells[0, 2:] = False
    groups = {"all": np.ones(4, dtype=bool)}
    before = segment_rmsse(actual, forecasts, cells, train, train_mask, groups)
    changed = {k: v.copy() for k, v in forecasts.items()}
    changed["f1"][0, 2:] = 999.0
    after = segment_rmsse(actual, changed, cells, train, train_mask, groups)
    assert before == after


def test_an_empty_group_gives_nan_and_zero_series():
    actual, forecasts, cells, train, train_mask = world()
    result = segment_rmsse(
        actual, forecasts, cells, train, train_mask, {"none": np.zeros(4, dtype=bool)}
    )
    assert np.isnan(result["none"]["f1"]["rmsse"]) and result["none"]["f1"]["series"] == 0


def test_mismatched_group_length_raises():
    actual, forecasts, cells, train, train_mask = world()
    with pytest.raises(ValueError, match="group"):
        segment_rmsse(actual, forecasts, cells, train, train_mask, {"bad": np.ones(3, dtype=bool)})


def test_windows_are_averaged_with_equal_weight():
    one = {"g": {"f": {"rmsse": 0.5, "series": 100}}}
    two = {"g": {"f": {"rmsse": 1.0, "series": 1}}}
    assert mean_over_windows([one, two])["g"]["f"] == pytest.approx(0.75)


def test_nan_windows_are_ignored_and_all_nan_stays_nan():
    one = {"g": {"f": {"rmsse": float("nan"), "series": 0}}}
    two = {"g": {"f": {"rmsse": 1.0, "series": 3}}}
    assert mean_over_windows([one, two])["g"]["f"] == pytest.approx(1.0)
    assert np.isnan(mean_over_windows([one, one])["g"]["f"])
