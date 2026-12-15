import numpy as np
import pytest

from stockpilot_ml.backtest import (
    build_candidates,
    evaluate_candidate,
    gate_inputs,
    pooled_series_errors,
    score_window,
)

N = 13
REGULAR = list(range(9))


def make_windows(with_intermittent=True):
    """13 windows. Rows 0-8 regular, then intermittent rows (optional), then a never-sells row."""
    base = np.arange(60)
    rows = [3 + k + base % 3 for k in range(9)]
    if with_intermittent:
        rows += [np.where(base % 4 == 0, 8, 0), np.where(base % 5 == 0, 6, 0)]
    rows.append(np.zeros(60))
    train = np.vstack(rows).astype(float)
    mask = np.ones(train.shape, dtype=bool)
    valid = np.ones((len(train), 10), dtype=bool)
    results, raw = [], []
    for w in range(N):
        rng = np.random.default_rng(w)
        actual = np.vstack([r[-1] + 3 + rng.integers(0, 2, 10) for r in rows[:9]]).astype(float)
        rest = rng.integers(0, 4, (len(train) - 9, 10)).astype(float)
        actual = np.vstack([actual, rest])
        forecasts = build_candidates(train, mask, actual)  # a perfect model
        results.append(score_window(actual, valid, train, mask, forecasts))
        raw.append((actual, forecasts))
    return results, raw


def test_per_window_lists_come_from_the_window_scores():
    results, _ = make_windows()
    inputs = gate_inputs(results, "hybrid_a")
    for key in ("mae", "rmsse", "bias"):
        assert inputs[key] == [r["scores"]["hybrid_a"][key] for r in results]


def test_routed_bias_is_pooled_from_sums_across_windows():
    results, raw = make_windows()
    err = sum((f["hybrid_a"][REGULAR] - a[REGULAR]).sum() for a, f in raw)
    total = sum(a[REGULAR].sum() for a, _ in raw)
    assert gate_inputs(results, "hybrid_a")["routed_bias"] == pytest.approx(err / total)
    ref_err = sum((f["moving_average_28"][REGULAR] - a[REGULAR]).sum() for a, f in raw)
    assert gate_inputs(results, "moving_average_28")["routed_bias"] == pytest.approx(
        ref_err / total
    )


def test_segments_are_pooled_mae_and_bias():
    results, raw = make_windows()
    rows = [9, 10]  # the intermittent series
    abs_total = sum(np.abs(f["hybrid_b"][rows] - a[rows]).sum() for a, f in raw)
    err_total = sum((f["hybrid_b"][rows] - a[rows]).sum() for a, f in raw)
    actual_total = sum(a[rows].sum() for a, _ in raw)
    segment = gate_inputs(results, "hybrid_b")["segments"]["intermittent"]
    assert segment["mae"] == pytest.approx(abs_total / (len(rows) * 10 * N))
    assert segment["bias"] == pytest.approx(err_total / actual_total)
    assert set(gate_inputs(results, "hybrid_b")["segments"]) == {"intermittent", "low_volume"}


def test_a_segment_with_no_cells_is_left_out_and_not_made_up():
    results, _ = make_windows(with_intermittent=False)
    assert "intermittent" not in gate_inputs(results, "hybrid_a")["segments"]


def test_pooled_series_errors_sum_over_windows():
    results, raw = make_windows()
    pooled = pooled_series_errors(results, "moving_average_28")
    expected = sum(np.abs(f["moving_average_28"] - a).sum(axis=1) for a, f in raw)
    np.testing.assert_allclose(pooled, expected)
    assert pooled.shape == (12,)


def test_series_count_mismatch_between_windows_raises():
    results, _ = make_windows()
    other, _ = make_windows(with_intermittent=False)
    with pytest.raises(ValueError, match="series"):
        pooled_series_errors([results[0], other[1]], "hybrid_a")


def test_a_perfect_model_on_the_routed_series_passes_every_gate():
    results, _ = make_windows()
    verdict = evaluate_candidate(results, "hybrid_a")
    assert verdict["passed"] is True, verdict["gates"]
    assert verdict["estimate"] > 0.01 and verdict["ci_low"] > 0


def test_the_reference_against_itself_fails():
    results, _ = make_windows()
    verdict = evaluate_candidate(results, "moving_average_28")
    assert verdict["passed"] is False
    assert verdict["gates"]["mae"]["passed"] is False
    assert verdict["gates"]["ci"]["passed"] is False


def test_wrong_window_count_raises():
    results, _ = make_windows()
    with pytest.raises(ValueError, match="13"):
        evaluate_candidate(results[:12], "hybrid_a")
