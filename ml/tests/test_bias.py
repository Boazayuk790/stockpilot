import numpy as np
import pytest

from stockpilot_ml.metrics import bias

ACTUAL = np.array([[1, 2, 3]])
ALL = np.array([[True, True, True]])


def test_over_forecasting_is_positive_and_under_is_negative():
    assert bias(ACTUAL, np.array([[2, 2, 5]]), ALL) == pytest.approx(3 / 6)
    assert bias(ACTUAL, np.array([[0, 1, 3]]), ALL) == pytest.approx(-2 / 6)


def test_bias_ignores_masked_cells():
    mask = np.array([[True, True, False]])
    assert bias(ACTUAL, np.array([[2, 2, 99]]), mask) == pytest.approx(1 / 3)


def test_bias_is_nan_when_nothing_was_sold():
    zeros = np.zeros((1, 3))
    assert np.isnan(bias(zeros, np.ones((1, 3)), ALL))
