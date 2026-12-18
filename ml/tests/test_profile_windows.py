import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.profile_windows import (
    binding_segments,
    check_profile_windows,
    profile_window,
    profile_windows,
    render_profile_report,
)
from stockpilot_ml.rolling import rolling_splits


def make_sales(n_days):
    data = {"id": ["a", "b"]} | {f"d_{n}": [1, 1] for n in range(1, n_days + 1)}
    return pd.DataFrame(data)


def world(n_days=450):
    rng = np.random.default_rng(0)
    values = rng.integers(0, 6, size=(8, n_days))
    days = [f"d_{n}" for n in range(1, n_days + 1)]
    ids = [f"s{i}" for i in range(8)]
    sales = pd.DataFrame({"id": ids} | {d: values[:, i] for i, d in enumerate(days)})
    mask = pd.DataFrame(np.ones((8, n_days), dtype=bool), index=ids, columns=days)
    return sales, mask


def long(segment, cells, series, windows=13):
    return pd.DataFrame(
        {
            "window": range(1, windows + 1),
            "segment": segment,
            "series": series,
            "scored_series": series,
            "scored_cells": cells,
        }
    )


def test_counts_series_and_scored_cells_per_segment():
    train = np.zeros((4, 400))
    train[0], train[1], train[2] = 5, 3, 1  # means 5, 3, 1 give high, medium, low
    train_mask = np.ones((4, 400), dtype=bool)
    train_mask[3] = False  # no history at all
    train_mask[2, -28:] = False  # no ma28 forecast
    valid = np.ones((4, 28), dtype=bool)
    valid[1, 14:] = False
    result = profile_window(train, train_mask, valid).set_index("segment")
    assert set(result.index) == {
        "regular / high",
        "regular / medium",
        "regular / low",
        "no_history / none",
    }
    # columns: series, scored_series, scored_cells
    assert result.loc["regular / high"].tolist() == [1, 1, 28]
    assert result.loc["regular / medium"].tolist() == [1, 1, 14]
    assert result.loc["regular / low"].tolist() == [1, 0, 0]
    assert result.loc["no_history / none"].tolist() == [1, 0, 0]


def test_nothing_from_the_window_days_changes_the_profile():
    sales, mask = world()
    (split,) = rolling_splits(sales, n_windows=1, horizon=28)
    before = profile_windows(sales, mask, [split])
    changed = sales.copy()
    changed[split.valid_days] = 99
    pd.testing.assert_frame_equal(profile_windows(changed, mask, [split]), before)


def test_the_validation_price_mask_decides_the_scored_cells():
    sales, mask = world()
    (split,) = rolling_splits(sales, n_windows=1, horizon=28)
    before = profile_windows(sales, mask, [split])
    off = mask.copy()
    off[split.valid_days] = False
    after = profile_windows(sales, off, [split])
    assert before["scored_cells"].sum() > 0
    assert after["scored_cells"].sum() == 0


def test_binding_needs_both_minimums_in_every_window():
    good = long("regular / high", 10_000, 100)  # exactly at both minimums
    weak_cells = long("regular / low", [10_000] * 12 + [9_999], 100)
    weak_series = long("regular / medium", 10_000, [100] * 12 + [99])
    absent = long("no_sales / low", 50_000, 500).query("window != 7")
    profile = pd.concat([good, weak_cells, weak_series, absent], ignore_index=True)
    assert binding_segments(profile) == ["regular / high"]


def test_wrong_window_count_raises():
    with pytest.raises(ValueError, match="windows"):
        binding_segments(long("regular / high", 10_000, 100, windows=12))


def test_only_the_frozen_range_is_accepted():
    check_profile_windows(rolling_splits(make_sales(1913), n_windows=13, end_offset=476))
    for offset in (0, 84, 112):  # 112 is the range already scored in decision 0007
        with pytest.raises(ValueError, match="frozen"):
            check_profile_windows(rolling_splits(make_sales(1913), n_windows=13, end_offset=offset))
    with pytest.raises(ValueError, match="frozen"):
        check_profile_windows(rolling_splits(make_sales(1913)))  # the four scored windows


def test_report_states_the_rules_and_lists_the_binding_set():
    profile = pd.concat(
        [long("regular / high", 12_000, 150), long("no_sales / low", 900, 20)], ignore_index=True
    )
    provenance = {"git_sha": "a" * 40, "git_clean": True, "dataset_sha256": "f" * 64}
    text = render_profile_report(profile, binding_segments(profile), provenance)
    assert "no sales values from the validation days" in text
    assert "| regular / high | 12,000 | 150 | yes |" in text
    assert "| no_sales / low | 900 | 20 | no |" in text
