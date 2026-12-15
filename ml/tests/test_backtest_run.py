import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest

try:
    from tests.test_backtest_pooling import make_windows
    from tests.test_model import make_world
except ImportError:  # tests directory is not a package
    from test_backtest_pooling import make_windows
    from test_model import make_world

from stockpilot_ml.backtest import CANDIDATE_NAMES, evaluate_candidate
from stockpilot_ml.backtest_run import (
    assert_clean_tree,
    check_windows,
    render_backtest_report,
    run_windows,
)
from stockpilot_ml.forecast_store import load_forecast_set
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.split import Split

PROVENANCE = {"git_sha": "a" * 40, "git_clean": True, "dataset_sha256": "f" * 64}


def make_sales(n_days):
    data = {"id": ["a", "b"]} | {f"d_{n}": [1, 1] for n in range(1, n_days + 1)}
    return pd.DataFrame(data)


def day_names(first, last):
    return [f"d_{n}" for n in range(first, last + 1)]


def test_the_frozen_thirteen_windows_are_accepted():
    check_windows(rolling_splits(make_sales(1913), n_windows=13, end_offset=112))


def test_any_other_windows_are_refused():
    with pytest.raises(ValueError, match="frozen"):
        check_windows(rolling_splits(make_sales(1913)))  # the four scored windows
    with pytest.raises(ValueError, match="frozen"):
        check_windows(rolling_splits(make_sales(1913), n_windows=13, end_offset=84))


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_a_dirty_tree_is_refused_and_a_clean_one_returns_the_sha(tmp_path):
    def run(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    run("init")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (tmp_path / "f.txt").write_text("1")
    run("add", ".")
    run("commit", "-m", "x")
    assert len(assert_clean_tree(tmp_path)) == 40
    (tmp_path / "g.txt").write_text("untracked")
    with pytest.raises(RuntimeError, match="clean"):
        assert_clean_tree(tmp_path)


def small_splits():
    return [
        Split(day_names(1, 144), day_names(145, 172)),
        Split(day_names(1, 172), day_names(173, 200)),
    ]


def test_windows_train_past_only_and_save_stamped_forecasts(tmp_path):
    sales, mask, prices, calendar = make_world()
    results = run_windows(
        sales, mask, prices, calendar, small_splits(), tmp_path, PROVENANCE, history=100, rounds=10
    )
    assert [r["window"] for r in results] == [1, 2]
    assert results[0]["days"] == "d_145 to d_172"
    assert set(results[0]["scores"]) == set(CANDIDATE_NAMES)
    files = sorted(tmp_path.glob("*.npz"))
    assert len(files) == 2
    split = small_splits()[0]
    arrays, meta = load_forecast_set(files[0], sales["id"], split.valid_days)
    assert set(arrays) == set(CANDIDATE_NAMES)
    assert meta["config"] == "past_only" and meta["history_days"] == 100
    assert meta["git_sha"] == PROVENANCE["git_sha"] and meta["git_clean"] is True
    assert meta["dataset_sha256"] == PROVENANCE["dataset_sha256"]
    with pytest.raises(ValueError, match="days"):  # the other window's days are refused
        load_forecast_set(files[0], sales["id"], small_splits()[1].valid_days)


def test_report_states_verdicts_coverage_provenance_and_caveats():
    results, _ = make_windows()
    for number, result in enumerate(results, start=1):
        result["window"], result["days"] = number, f"d_{number} to d_{number + 27}"
    verdicts = {name: evaluate_candidate(results, name) for name in ("hybrid_a", "hybrid_b")}
    text = render_backtest_report(results, verdicts, PROVENANCE)
    for needle in (
        "past_only",
        PROVENANCE["git_sha"],
        PROVENANCE["dataset_sha256"],
        "hybrid_a",
        "hybrid_b",
        "Coverage",
        "never forecast",
        "bootstrap",
        "backtest on earlier data",
        "multiplicity",
        "d_1914 to d_1941",
        "untouched",
    ):
        assert needle in text, needle
    for gate in ("mae", "ci", "rmsse", "bias", "segments", "windows"):
        assert f"| {gate} |" in text
    assert text.count("PASSED") + text.count("FAILED") >= 2
    assert "reference bias" in text and "candidate bias" in text


def test_report_names_the_failed_gate_when_a_candidate_fails():
    results, _ = make_windows()
    for number, result in enumerate(results, start=1):
        result["window"], result["days"] = number, "d_1 to d_28"
    verdicts = {"moving_average_28": evaluate_candidate(results, "moving_average_28")}
    text = render_backtest_report(results, verdicts, PROVENANCE)
    assert "FAILED" in text and "moving_average_28" in text
    assert np.isfinite(verdicts["moving_average_28"]["estimate"])
