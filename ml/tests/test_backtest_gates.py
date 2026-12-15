import numpy as np
import pytest

from stockpilot_ml.backtest_gates import check_gates, paired_bootstrap_ci

N = 13


def side(mae=1.0, rmsse=0.70, bias=-0.04, routed=-0.04, seg_mae=0.8, seg_bias=-0.05):
    segment = {"mae": seg_mae, "bias": seg_bias}
    return {
        "mae": [mae] * N,
        "rmsse": [rmsse] * N,
        "bias": [bias] * N,
        "routed_bias": routed,
        "segments": {"intermittent": dict(segment), "low_volume": dict(segment)},
    }


def passing_candidate():
    return side(mae=0.98)  # 2% better than the reference's 1.0 in every window


def verdict(candidate, reference=None, ci_low=0.005):
    return check_gates(candidate, reference or side(), ci_low)


def test_a_clearly_better_candidate_passes_every_gate():
    result = verdict(passing_candidate())
    assert result["passed"] is True
    assert all(g["passed"] for g in result["gates"].values())
    assert set(result["gates"]) == {"mae", "ci", "rmsse", "bias", "segments", "windows"}


def test_mae_gain_below_one_percent_fails():
    assert verdict(side(mae=0.995))["gates"]["mae"]["passed"] is False


def test_must_win_at_least_ten_of_thirteen_windows():
    candidate = passing_candidate()
    candidate["mae"] = [0.90] * 9 + [1.001] * 4  # big mean gain, only 9 wins
    assert verdict(candidate)["gates"]["mae"]["passed"] is False
    candidate["mae"] = [0.90] * 10 + [1.001] * 3
    assert verdict(candidate)["gates"]["mae"]["passed"] is True


def test_confidence_interval_must_exclude_zero():
    assert verdict(passing_candidate(), ci_low=0.0)["gates"]["ci"]["passed"] is False
    assert verdict(passing_candidate(), ci_low=-0.001)["gates"]["ci"]["passed"] is False


def test_worse_mean_rmsse_fails():
    assert verdict(side(mae=0.98, rmsse=0.71))["gates"]["rmsse"]["passed"] is False


def test_bias_limit_applies_overall_and_on_routed_series():
    assert verdict(side(mae=0.98, bias=-0.065))["gates"]["bias"]["passed"] is False
    assert verdict(side(mae=0.98, bias=-0.059))["gates"]["bias"]["passed"] is True
    assert verdict(side(mae=0.98, routed=-0.065))["gates"]["bias"]["passed"] is False


def test_segments_may_not_be_more_than_half_a_percent_worse_or_more_biased():
    assert verdict(side(mae=0.98, seg_mae=0.8039))["gates"]["segments"]["passed"] is True
    assert verdict(side(mae=0.98, seg_mae=0.8045))["gates"]["segments"]["passed"] is False
    assert verdict(side(mae=0.98, seg_mae=0.81))["gates"]["segments"]["passed"] is False
    assert verdict(side(mae=0.98, seg_bias=-0.08))["gates"]["segments"]["passed"] is False


def test_no_window_may_be_more_than_one_percent_worse():
    candidate = passing_candidate()
    candidate["mae"] = [0.95] * 12 + [1.0101]
    assert verdict(candidate)["gates"]["windows"]["passed"] is False
    candidate["mae"] = [0.95] * 12 + [1.0099]
    assert verdict(candidate)["gates"]["windows"]["passed"] is True


def test_one_failed_gate_fails_the_candidate():
    assert verdict(side(mae=0.98, rmsse=0.71))["passed"] is False


def test_wrong_number_of_windows_raises():
    candidate = passing_candidate()
    candidate["mae"] = candidate["mae"][:12]
    with pytest.raises(ValueError, match="13"):
        verdict(candidate)


def test_bootstrap_is_reproducible_and_paired():
    rng = np.random.default_rng(1)
    reference = rng.uniform(5, 15, 500)
    candidate = reference * 0.97
    first = paired_bootstrap_ci(candidate, reference)
    assert first == paired_bootstrap_ci(candidate, reference)
    estimate, low, high = first
    assert estimate == pytest.approx(0.03)
    assert low == pytest.approx(0.03) and high == pytest.approx(0.03)  # paired: no spread


def test_bootstrap_interval_covers_zero_for_pure_noise():
    rng = np.random.default_rng(2)
    reference = rng.uniform(5, 15, 400)
    noise = rng.normal(0, 3, 400)
    candidate = reference + noise - noise.mean()
    estimate, low, high = paired_bootstrap_ci(candidate, reference)
    assert estimate == pytest.approx(0.0, abs=1e-9)
    assert low < 0 < high


def test_bootstrap_rejects_bad_input():
    with pytest.raises(ValueError):
        paired_bootstrap_ci(np.ones(3), np.ones(4))
    with pytest.raises(ValueError):
        paired_bootstrap_ci(np.ones(3), np.zeros(3))
