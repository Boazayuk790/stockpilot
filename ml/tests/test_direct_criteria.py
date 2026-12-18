import numpy as np
import pytest

from stockpilot_ml.direct_criteria import (
    BENCHMARK,
    BINDING_SEGMENTS,
    CANDIDATE,
    N_WINDOWS,
    REFERENCE,
    check_criteria,
)

W = N_WINDOWS


def per_window(value):
    return np.broadcast_to(np.asarray(value, dtype=float), (W,)).copy()


def make_side(mae=1.0, rmsse=0.7, bias=0.02, weekday=0.02, stock=100.0, ratio=1.0, cells=1000.0):
    ratios = ratio if isinstance(ratio, dict) else {s: ratio for s in BINDING_SEGMENTS}
    return {
        "mae": per_window(mae),
        "rmsse": per_window(rmsse),
        "bias": per_window(bias),
        "weekday_bias": np.broadcast_to(np.asarray(weekday, dtype=float), (W, 7)).copy(),
        "stock": per_window(stock),
        "segments": {
            name: {"abs": per_window(r) * per_window(cells), "cells": per_window(cells)}
            for name, r in ratios.items()
        },
    }


def good(**kwargs):
    return make_side(**(dict(mae=0.98, rmsse=0.69, stock=90.0, ratio=0.98) | kwargs))


def run(candidate=None, ma28=None, adjusted=None, **extra):
    data = {
        CANDIDATE: candidate if candidate is not None else good(),
        REFERENCE: ma28 if ma28 is not None else make_side(),
        BENCHMARK: adjusted if adjusted is not None else make_side(),
    }
    return check_criteria(data | extra)


def passed(result, gate):
    return result["gates"][gate]["passed"]


def test_a_clearly_better_candidate_passes_every_criterion():
    result = run()
    assert result["passed"] is True
    assert set(result["gates"]) == {
        "mae",
        "rmsse",
        "segments",
        "bias",
        "weekday_bias",
        "inventory",
    }
    assert all(g["passed"] for g in result["gates"].values())


def test_the_binding_set_is_the_one_fixed_in_decision_0008():
    assert list(BINDING_SEGMENTS) == [
        "intermittent / high",
        "intermittent / low",
        "intermittent / medium",
        "regular / high",
    ]


# --- 1. MAE


@pytest.mark.parametrize("which", [REFERENCE, BENCHMARK])
@pytest.mark.parametrize(("mae", "expected"), [(0.99, True), (0.991, False)])
def test_mae_needs_a_one_percent_gain_over_each_reference(which, mae, expected):
    refs = {REFERENCE: make_side(mae=1.1), BENCHMARK: make_side(mae=1.1)}
    refs[which] = make_side(mae=1.0)
    result = run(candidate=good(mae=mae), ma28=refs[REFERENCE], adjusted=refs[BENCHMARK])
    assert passed(result, "mae") is expected


@pytest.mark.parametrize(("wins", "expected"), [(8, False), (9, True)])
def test_mae_needs_nine_of_thirteen_wins_over_ma28(wins, expected):
    # a large mean gain does not rescue a candidate that wins too few windows
    candidate_mae = [0.5] * wins + [1.5] * (W - wins)
    result = run(candidate=good(mae=candidate_mae))
    assert passed(result, "mae") is expected


def test_mae_must_also_beat_ma28_adjusted_on_the_mean():
    assert passed(run(adjusted=make_side(mae=0.97)), "mae") is False


# --- 2. RMSSE


@pytest.mark.parametrize("which", [REFERENCE, BENCHMARK])
@pytest.mark.parametrize(("rmsse", "expected"), [(0.7, True), (0.7001, False)])
def test_rmsse_may_not_be_worse_than_either_reference(which, rmsse, expected):
    refs = {REFERENCE: make_side(rmsse=0.8), BENCHMARK: make_side(rmsse=0.8)}
    refs[which] = make_side(rmsse=0.7)
    result = run(candidate=good(rmsse=rmsse), ma28=refs[REFERENCE], adjusted=refs[BENCHMARK])
    assert passed(result, "rmsse") is expected


# --- 3. Segments


@pytest.mark.parametrize(("ratio", "expected"), [(1.02, True), (1.021, False)])
def test_a_binding_segment_may_be_at_most_two_percent_worse(ratio, expected):
    ratios = {s: 0.98 for s in BINDING_SEGMENTS} | {"regular / high": ratio}
    assert passed(run(candidate=good(ratio=ratios)), "segments") is expected


def test_non_binding_segments_cannot_fail():
    base = {s: 1.0 for s in BINDING_SEGMENTS} | {"no_sales / low": 1.0}
    worse = {s: 0.98 for s in BINDING_SEGMENTS} | {"no_sales / low": 1.5}
    result = run(candidate=good(ratio=worse), ma28=make_side(ratio=base))
    assert passed(result, "segments") is True


def test_segments_are_pooled_over_all_windows_not_averaged_per_window():
    cells = [10] + [1000] * 12
    ratios = {s: 0.98 for s in BINDING_SEGMENTS}
    ratios["regular / high"] = [3.0] + [1.0] * 12  # terrible only in a tiny window
    result = run(candidate=good(ratio=ratios, cells=cells), ma28=make_side(cells=cells))
    assert passed(result, "segments") is True  # pooled: +0.17%, a per-window mean would be +15%


def test_a_missing_binding_segment_is_an_error():
    ratios = {s: 0.98 for s in BINDING_SEGMENTS if s != "intermittent / low"}
    with pytest.raises(ValueError, match="intermittent / low"):
        run(candidate=good(ratio=ratios))


# --- 4. Bias


@pytest.mark.parametrize(
    ("bias", "expected"),
    [
        (0.03, True),
        (-0.03, True),
        (0.0311, False),
        (-0.0311, False),
        ([0.05, -0.05] * 6 + [0.05], False),  # cancels to ~0 but is large every window
    ],
)
def test_mean_absolute_bias_may_exceed_ma28_by_at_most_0_01(bias, expected):
    assert passed(run(candidate=good(bias=bias)), "bias") is expected


def test_bias_is_judged_against_ma28_only():
    result = run(candidate=good(bias=0.03), adjusted=make_side(bias=0.0))
    assert passed(result, "bias") is True


# --- 5. Weekday bias


def test_one_bad_window_for_a_weekday_does_not_fail_when_the_mean_is_fine():
    weekday = np.full((W, 7), 0.02)
    weekday[0, 2] = 0.1  # shown in the per-window table, not judged
    assert passed(run(candidate=good(weekday=weekday)), "weekday_bias") is True


@pytest.mark.parametrize(("value", "expected"), [(0.03, True), (0.031, False), (-0.031, False)])
def test_a_weekday_that_is_off_in_every_window_fails(value, expected):
    weekday = np.full((W, 7), 0.02)
    weekday[:, 6] = value
    assert passed(run(candidate=good(weekday=weekday)), "weekday_bias") is expected


# --- 6. Inventory


@pytest.mark.parametrize(("stock", "expected"), [(98.0, True), (98.5, False)])
def test_stock_needs_a_two_percent_saving(stock, expected):
    assert passed(run(candidate=good(stock=stock)), "inventory") is expected


@pytest.mark.parametrize(("wins", "expected"), [(8, False), (9, True)])
def test_stock_needs_nine_of_thirteen_windows(wins, expected):
    stock = [90.0] * wins + [100.0] * (W - wins)
    assert passed(run(candidate=good(stock=stock)), "inventory") is expected


def test_a_missed_fill_rate_is_not_a_win():
    nan = float("nan")
    assert passed(run(candidate=good(stock=[90.0] * 9 + [nan] * 4)), "inventory") is True
    assert passed(run(candidate=good(stock=[90.0] * 8 + [nan] * 5)), "inventory") is False
    reference = make_side(stock=[nan] * 5 + [100.0] * 8)  # undefined reference: no win
    assert passed(run(ma28=reference), "inventory") is False


@pytest.mark.parametrize(("adjusted_stock", "expected"), [(92.0, True), (91.0, False)])
def test_stock_must_beat_ma28_adjusted_too(adjusted_stock, expected):
    result = run(candidate=good(stock=90.0), adjusted=make_side(stock=adjusted_stock))
    assert passed(result, "inventory") is expected


# --- the whole checker


def test_one_failing_criterion_fails_the_experiment_and_others_are_still_reported():
    result = run(candidate=good(mae=1.0))
    assert result["passed"] is False
    assert passed(result, "mae") is False
    assert passed(result, "rmsse") is True


def test_other_forecasters_are_ignored():
    plain = run()
    extra = run(direct_planned=good(mae=99.0), hybrid_a={"mae": [1, 2]})
    assert extra == plain


@pytest.mark.parametrize("case", ["windows", "nan", "candidate", "weekday_shape"])
def test_bad_inputs_are_errors(case):
    candidate = good()
    if case == "windows":
        candidate["mae"] = candidate["mae"][:12]
    elif case == "nan":
        candidate["mae"][3] = np.nan
    elif case == "weekday_shape":
        candidate["weekday_bias"] = candidate["weekday_bias"][:, :6]
    data = {REFERENCE: make_side(), BENCHMARK: make_side()}
    if case != "candidate":
        data[CANDIDATE] = candidate
    with pytest.raises(ValueError):
        check_criteria(data)
