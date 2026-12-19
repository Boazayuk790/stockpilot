import math

import pytest

from app.forecasting.service import WINDOW, ma28


def test_the_window_is_28_days():
    assert WINDOW == 28


def test_mean_of_the_counted_days():
    assert ma28([1, 2, 3]) == 2.0


def test_a_counted_day_with_no_sales_is_a_real_zero():
    assert ma28([0, 0, 3]) == 1.0


def test_excluded_days_are_skipped_not_counted_as_zero():
    assert ma28([None, 4, None, 2]) == 3.0


def test_no_counted_days_means_no_forecast_never_zero():
    assert ma28([]) is None
    assert ma28([None, None, None]) is None


def test_all_real_zeros_is_a_zero_forecast_not_no_forecast():
    result = ma28([0, 0, 0])
    assert result == 0.0 and result is not None


def test_only_the_last_28_positions_are_used():
    series = [100.0, 100.0] + [1.0] * 28  # 30 entries: the two old days fall outside
    assert ma28(series) == 1.0


def test_excluded_days_still_occupy_window_positions():
    # last 28 positions: 14 excluded, 14 days of 2. The 10 older days of 9 are outside.
    series = [9.0] * 10 + [None] * 14 + [2.0] * 14
    assert ma28(series) == 2.0
    # an excluded day must not pull an older day into the window
    assert ma28([7.0] + [None] * 28) is None


def test_a_history_shorter_than_the_window_uses_what_exists():
    assert ma28([6]) == 6.0


def test_the_result_is_a_float_even_for_integer_input():
    assert isinstance(ma28([2, 2]), float)


def test_window_can_be_changed_for_checks():
    assert ma28([1, 2, 3, 4], window=2) == 3.5
    with pytest.raises(ValueError):
        ma28([1, 2], window=0)


@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf, -math.inf])
def test_negative_or_non_finite_demand_is_refused(bad):
    with pytest.raises(ValueError):
        ma28([1.0, bad])


def test_a_bad_value_outside_the_window_is_not_inspected():
    assert ma28([-5.0] + [1.0] * 28) == 1.0
