import numpy as np
import pytest

from stockpilot_ml.inventory_sim import (
    K_GRID,
    error_scale,
    order_difference_share,
    simulate,
    simulate_grid,
    stock_at_fill_rate,
)


def ones(rows=1, value=1.0):
    return np.full((rows, 28), value)


def all_cells(rows=1):
    return np.ones((rows, 28), dtype=bool)


def test_k_grid_is_zero_to_three_in_quarter_steps():
    assert len(K_GRID) == 13
    assert K_GRID[0] == 0.0 and K_GRID[-1] == 3.0
    assert all(b - a == 0.25 for a, b in zip(K_GRID, K_GRID[1:], strict=False))


def test_flat_demand_matches_hand_computation():
    # Stock 14, orders of 7 on days 8 and 15 arrive on days 15 and 22. End-of-day stock
    # sums to 70 + 21 + 21 + 21 = 133 over 28 days.
    result = simulate(ones(), ones(), all_cells(), np.zeros(1), 0.0)
    assert result["fill_rate"] == 1.0
    assert result["stockout_days"] == 0
    assert result["average_stock"] == pytest.approx(133 / 28)
    assert result["demand"] == 28 and result["series"] == 1
    np.testing.assert_allclose(result["orders"], [[0.0, 7.0, 7.0]])


def test_shortfall_is_lost_and_counted():
    # Demand 2, forecast 1: stock runs out on day 7, the order of 14 arrives on day 15,
    # and the order on day 15 is 0, so days 22 to 28 are lost again.
    result = simulate(ones(value=2.0), ones(), all_cells(), np.zeros(1), 0.0)
    assert result["fill_rate"] == pytest.approx(0.5)
    assert result["stockout_days"] == 14
    assert result["average_stock"] == pytest.approx(84 / 28)
    np.testing.assert_allclose(result["orders"], [[0.0, 14.0, 0.0]])


def test_first_order_is_the_safety_stock():
    result = simulate(ones(), ones(), all_cells(), np.array([2.0]), 1.0)
    assert result["orders"][0, 0] == pytest.approx(2.0 * np.sqrt(14))


def test_off_sale_days_carry_no_demand_but_stock_is_still_held():
    cells = all_cells()
    cells[0, :14] = False
    result = simulate(ones(value=5.0) * 0.2, ones(), cells, np.zeros(1), 0.0)
    assert result["demand"] == 14 and result["fill_rate"] == 1.0
    assert result["average_stock"] == pytest.approx((14 * 14 + 91) / 28)
    np.testing.assert_allclose(result["orders"], [[0.0, 0.0, 0.0]])


def test_series_never_on_sale_are_left_out():
    actual = np.vstack([ones()[0], ones(value=9.0)[0]])
    forecast = np.vstack([ones()[0], np.full(28, np.nan)])
    cells = np.vstack([all_cells()[0], np.zeros(28, dtype=bool)])
    result = simulate(actual, forecast, cells, np.array([0.0, np.nan]), 0.0)
    assert result["series"] == 1
    assert result["average_stock"] == pytest.approx(133 / 28)


def test_two_identical_series_add_up():
    result = simulate(ones(2), ones(2), all_cells(2), np.zeros(2), 0.0)
    assert result["demand"] == 56 and result["fill_rate"] == 1.0
    assert result["average_stock"] == pytest.approx(2 * 133 / 28)
    assert result["orders"].shape == (2, 3)


@pytest.mark.parametrize(
    "case", ["missing_forecast", "negative_k", "short_horizon", "nan_scale", "shape"]
)
def test_bad_inputs_are_refused(case):
    a, f, c, s, k = ones(), ones(), all_cells(), np.zeros(1), 0.0
    if case == "missing_forecast":
        f[0, 3] = np.nan
    elif case == "negative_k":
        k = -1.0
    elif case == "short_horizon":
        a, f, c = a[:, :27], f[:, :27], c[:, :27]
    elif case == "nan_scale":
        s = np.array([np.nan])
    else:
        f = f[:, :27]
    with pytest.raises(ValueError):
        simulate(a, f, c, s, k)


def test_more_safety_never_lowers_fill_rate_or_stock():
    rng = np.random.default_rng(7)
    actual = rng.poisson(1.5, size=(40, 28)).astype(float)
    forecast = rng.uniform(0, 3, size=(40, 28))
    cells = rng.random((40, 28)) > 0.15
    scale = rng.uniform(0, 2, size=40)
    results = simulate_grid(actual, forecast, cells, scale)
    fills = [r["fill_rate"] for r in results]
    stocks = [r["average_stock"] for r in results]
    assert all(b >= a - 1e-12 for a, b in zip(fills, fills[1:], strict=False))
    assert all(b >= a - 1e-12 for a, b in zip(stocks, stocks[1:], strict=False))
    assert fills[-1] > fills[0]


@pytest.mark.parametrize(
    ("fills", "stocks", "expected"),
    [
        ([0.90, 0.94, 0.96, 0.99], [10, 20, 30, 40], 25.0),  # halfway between 0.94 and 0.96
        ([0.97, 0.98, 0.99], [5, 6, 7], 5.0),  # reached at the first point: no extrapolation
        ([0.90, 0.95, 0.99], [10, 20, 30], 20.0),  # hit exactly
        ([0.80, 0.90, 0.94], [10, 20, 30], float("nan")),  # never reached
    ],
)
def test_stock_is_interpolated_at_the_target_fill_rate(fills, stocks, expected):
    assert stock_at_fill_rate(fills, stocks) == pytest.approx(expected, nan_ok=True)


def test_missing_fill_rate_gives_nan():
    assert np.isnan(stock_at_fill_rate([0.9, np.nan, 0.99], [1, 2, 3]))


def test_error_scale_is_the_rmse_on_scored_cells():
    actual = np.array([[1.0, 3.0, 9.0]])
    backcast = np.array([[2.0, 2.0, 0.0]])
    cells = np.array([[True, True, False]])
    assert error_scale(actual, backcast, cells)[0] == pytest.approx(1.0)


def test_undefined_error_scale_is_zero():
    actual = np.array([[1.0, 3.0], [1.0, 3.0]])
    backcast = np.array([[2.0, 2.0], [np.nan, np.nan]])
    cells = np.array([[False, False], [True, True]])
    assert error_scale(actual, backcast, cells).tolist() == [0.0, 0.0]


def test_order_difference_share_counts_more_than_twenty_percent():
    orders = np.array([10.0, 12.0, 13.0, 0.0, 0.0, 5.0])
    reference = np.array([10.0, 10.0, 10.0, 0.0, 5.0, 0.0])
    # equal, exactly 20% (not counted), 30%, both zero, 100% lower, reference zero
    assert order_difference_share(orders, reference) == pytest.approx(0.5)
    assert np.isnan(order_difference_share(np.array([]), np.array([])))
