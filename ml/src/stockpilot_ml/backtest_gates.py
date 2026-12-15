"""Pass gates and paired bootstrap for the hybrid backtest (decision 0006).

The thresholds are frozen in decision 0006. Changing any number here after the run starts
invalidates the protocol.
"""

import numpy as np

N_WINDOWS = 13
MAE_GAIN = 0.01  # mean relative MAE improvement over the reference
MIN_WINS = 10  # windows where the candidate beats the reference on MAE
BIAS_LIMIT = 0.02  # how much more negative than the reference bias may be
SEGMENT_MAE_TOLERANCE = 0.005
WINDOW_TOLERANCE = 0.01
EPSILON = 1e-12
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 42


def paired_bootstrap_ci(candidate, reference, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """Relative MAE improvement 1 - sum(candidate) / sum(reference), resampling series.

    `candidate` and `reference` hold each series' summed absolute error on the common cells.
    The same resampled series are used for both, so the comparison is paired.
    Returns (estimate, low, high) with a 95% percentile interval.
    """
    candidate = np.asarray(candidate, dtype=float)
    reference = np.asarray(reference, dtype=float)
    if candidate.shape != reference.shape or candidate.ndim != 1 or candidate.size == 0:
        raise ValueError("candidate and reference must be 1-D arrays of the same length")
    if reference.sum() <= 0:
        raise ValueError("reference error must be positive")
    rng = np.random.default_rng(seed)
    n = len(reference)
    stats = np.empty(draws)
    for k in range(draws):
        pick = rng.integers(0, n, n)
        stats[k] = 1.0 - candidate[pick].sum() / reference[pick].sum()
    low, high = np.percentile(stats, [2.5, 97.5])
    return float(1.0 - candidate.sum() / reference.sum()), float(low), float(high)


def _series(side: dict, key: str) -> np.ndarray:
    values = np.asarray(side[key], dtype=float)
    if values.shape != (N_WINDOWS,):
        raise ValueError(f"{key} needs one value per window: expected {N_WINDOWS} windows")
    return values


def check_gates(candidate: dict, reference: dict, ci_low: float) -> dict:
    """Apply the six gates. Each side holds per-window mae, rmsse and bias lists,
    `routed_bias`, and `segments` {name: {"mae", "bias"}}. `ci_low` is the bootstrap low end."""
    c_mae, r_mae = _series(candidate, "mae"), _series(reference, "mae")
    c_rmsse, r_rmsse = _series(candidate, "rmsse"), _series(reference, "rmsse")
    c_bias, r_bias = _series(candidate, "bias"), _series(reference, "bias")

    gain = float(np.mean(1.0 - c_mae / r_mae))
    wins = int((c_mae < r_mae).sum())
    gates = {
        "mae": {
            "passed": bool(gain >= MAE_GAIN - EPSILON and wins >= MIN_WINS),
            "detail": f"mean gain {gain:+.2%}, wins {wins}/{N_WINDOWS}",
        },
        "ci": {"passed": bool(ci_low > 0), "detail": f"95% CI low end {ci_low:+.4%}"},
    }
    c_rmsse_mean, r_rmsse_mean = float(c_rmsse.mean()), float(r_rmsse.mean())
    gates["rmsse"] = {
        "passed": bool(c_rmsse_mean <= r_rmsse_mean + EPSILON),
        "detail": f"{c_rmsse_mean:.4f} vs {r_rmsse_mean:.4f}",
    }
    overall = float(c_bias.mean() - r_bias.mean())
    routed = float(candidate["routed_bias"] - reference["routed_bias"])
    gates["bias"] = {
        "passed": bool(overall >= -BIAS_LIMIT - EPSILON and routed >= -BIAS_LIMIT - EPSILON),
        "detail": f"overall {overall:+.4f}, routed {routed:+.4f} vs reference",
    }
    failed = []
    for name, ref in reference["segments"].items():
        cand = candidate["segments"][name]
        too_costly = cand["mae"] > ref["mae"] * (1 + SEGMENT_MAE_TOLERANCE) + EPSILON
        too_biased = cand["bias"] - ref["bias"] < -BIAS_LIMIT - EPSILON
        if too_costly or too_biased:
            failed.append(name)
    gates["segments"] = {
        "passed": not failed,
        "detail": "failed: " + ", ".join(failed) if failed else "all segments within limits",
    }
    worst = float(np.max(c_mae / r_mae - 1.0))
    gates["windows"] = {
        "passed": bool(worst <= WINDOW_TOLERANCE + EPSILON),
        "detail": f"worst window {worst:+.2%} vs reference",
    }
    return {"passed": all(g["passed"] for g in gates.values()), "gates": gates}
