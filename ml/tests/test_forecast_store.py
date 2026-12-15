import shutil
import subprocess

import numpy as np
import pytest

from stockpilot_ml.forecast_store import (
    dataset_fingerprint,
    git_state,
    load_forecast_set,
    save_forecast_set,
)

IDS = np.array(["a", "b", "c"], dtype=object)
DAYS = ["d_1", "d_2"]
PROVENANCE = {"git_sha": "abc", "git_clean": True, "dataset_sha256": "xyz"}


def forecasts():
    return {"ma28": np.ones((3, 2)), "hybrid": np.full((3, 2), 2.0)}


def test_round_trip_keeps_arrays_and_metadata(tmp_path):
    path = tmp_path / "f.npz"
    save_forecast_set(path, forecasts(), IDS, DAYS, {"config": "past_only"}, PROVENANCE)
    loaded, meta = load_forecast_set(path, IDS, DAYS)
    np.testing.assert_array_equal(loaded["hybrid"], forecasts()["hybrid"])
    assert meta["git_clean"] is True and meta["dataset_sha256"] == "xyz"
    assert meta["config"] == "past_only"


def test_reordered_series_are_refused(tmp_path):
    path = tmp_path / "f.npz"
    save_forecast_set(path, forecasts(), IDS, DAYS, {}, PROVENANCE)
    with pytest.raises(ValueError, match="series"):
        load_forecast_set(path, IDS[::-1], DAYS)


def test_wrong_days_are_refused(tmp_path):
    path = tmp_path / "f.npz"
    save_forecast_set(path, forecasts(), IDS, DAYS, {}, PROVENANCE)
    with pytest.raises(ValueError, match="days"):
        load_forecast_set(path, IDS, ["d_1", "d_3"])


def test_legacy_file_without_metadata_is_refused(tmp_path):
    path = tmp_path / "old.npz"
    np.savez_compressed(path, ma28=np.ones((3, 2)))
    with pytest.raises(ValueError, match="metadata"):
        load_forecast_set(path, IDS, DAYS)


def test_wrong_shape_is_refused_on_save(tmp_path):
    with pytest.raises(ValueError, match="shape"):
        save_forecast_set(tmp_path / "f.npz", {"x": np.ones((2, 2))}, IDS, DAYS, {}, PROVENANCE)


def test_dataset_fingerprint_is_stable_and_content_sensitive(tmp_path):
    names = ("sales_train_validation.csv", "calendar.csv", "sell_prices.csv")
    for name in names:
        (tmp_path / name).write_text(name)
    first = dataset_fingerprint(tmp_path)
    assert first == dataset_fingerprint(tmp_path)
    (tmp_path / "calendar.csv").write_text("changed")
    assert dataset_fingerprint(tmp_path) != first


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_state_reports_clean_and_dirty(tmp_path):
    def run(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    run("init")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (tmp_path / "f.txt").write_text("1")
    run("add", ".")
    run("commit", "-m", "x")
    sha, clean = git_state(tmp_path)
    assert len(sha) == 40 and clean is True
    (tmp_path / "f.txt").write_text("2")
    assert git_state(tmp_path)[1] is False
