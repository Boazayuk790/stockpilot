import numpy as np

from stockpilot_ml.backtest import build_candidates, common_cells, coverage, routing_mask
from stockpilot_ml.diagnostics import series_profile

NAMES = {
    "moving_average_14",
    "moving_average_28",
    "lgbm_past_only",
    "hybrid_a",
    "hybrid_b",
}


def world():
    """s0 regular, s1 intermittent, s2 never sells, s3 never on sale."""
    base = np.arange(60)
    rows = [3 + base % 3, np.where(base % 4 == 0, 8, 0), np.zeros(60), np.full(60, 5)]
    train = np.vstack(rows).astype(float)
    mask = np.ones((4, 60), dtype=bool)
    mask[3, :] = False
    return train, mask


def candidates():
    train, mask = world()
    return build_candidates(train, mask, np.full((4, 10), 9.0))


def test_only_series_with_regular_demand_are_routed():
    train, mask = world()
    assert routing_mask(train, mask).tolist() == [True, False, False, False]


def test_candidates_are_exactly_the_frozen_set():
    assert set(candidates()) == NAMES


def test_a_uses_the_model_where_routed_and_ma28_elsewhere():
    f = candidates()
    np.testing.assert_array_equal(f["hybrid_a"][0], f["lgbm_past_only"][0])
    for row in (1, 2):
        np.testing.assert_array_equal(f["hybrid_a"][row], f["moving_average_28"][row])


def test_b_uses_the_model_where_routed_and_ma14_elsewhere():
    f = candidates()
    np.testing.assert_array_equal(f["hybrid_b"][0], f["lgbm_past_only"][0])
    for row in (1, 2):
        np.testing.assert_array_equal(f["hybrid_b"][row], f["moving_average_14"][row])
    assert not np.array_equal(f["hybrid_a"][1], f["hybrid_b"][1])  # MA14 and MA28 differ here


def test_series_without_history_stay_nan_and_are_never_filled_by_the_model():
    f = candidates()
    for name in ("moving_average_14", "moving_average_28", "hybrid_a", "hybrid_b"):
        assert np.isnan(f[name][3]).all()
    assert np.isfinite(f["lgbm_past_only"]).all()


def test_common_cells_need_every_forecast_and_an_on_sale_day():
    f = candidates()
    valid = np.ones((4, 10), dtype=bool)
    valid[0, :2] = False
    cells = common_cells(valid, f)
    assert cells.sum() == 28  # 40 cells, 2 not on sale, 10 for the series without history
    assert not cells[3].any() and not cells[0, :2].any()


def test_coverage_shows_what_the_mask_failed_to_forecast():
    f = candidates()
    valid = np.ones((4, 10), dtype=bool)
    profile = series_profile(*world())
    report = coverage(valid, common_cells(valid, f), profile)
    assert report["eligible_cells"] == 40 and report["common_cells"] == 30
    assert report["coverage"] == 0.75
    assert report["excluded_series"] == 1 and report["excluded_cells"] == 10
    assert report["excluded_by_group"] == {"no_history / none": {"series": 1, "cells": 10}}


def test_partial_exclusions_are_counted_by_group_too():
    f = candidates()
    f["hybrid_a"] = f["hybrid_a"].copy()
    f["hybrid_a"][0, 2] = np.nan
    valid = np.ones((4, 10), dtype=bool)
    profile = series_profile(*world())
    report = coverage(valid, common_cells(valid, f), profile)
    assert report["excluded_series"] == 2 and report["excluded_cells"] == 11
    assert report["excluded_by_group"]["regular / high"] == {"series": 1, "cells": 1}
