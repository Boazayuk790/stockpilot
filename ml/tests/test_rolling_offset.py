import pandas as pd
import pytest

from stockpilot_ml.rolling import rolling_splits


def make_sales(n_days):
    data = {"id": ["a", "b"]} | {f"d_{n}": [1, 1] for n in range(1, n_days + 1)}
    return pd.DataFrame(data)


def test_default_windows_still_end_at_the_last_day():
    splits = rolling_splits(make_sales(120), n_windows=2, horizon=10)
    assert len(splits) == 2 and splits[-1].valid_days[-1] == "d_120"


def test_end_offset_moves_all_windows_earlier():
    splits = rolling_splits(make_sales(120), n_windows=2, horizon=10, end_offset=20)
    assert splits[-1].valid_days[-1] == "d_100"
    assert splits[0].valid_days == [f"d_{n}" for n in range(81, 91)]
    assert splits[0].train_days[-1] == "d_80"


def test_backtest_windows_are_the_thirteen_unscored_ones():
    splits = rolling_splits(make_sales(1913), n_windows=13, end_offset=112)
    assert len(splits) == 13
    assert splits[0].valid_days[0] == "d_1438" and splits[-1].valid_days[-1] == "d_1801"
    for before, after in zip(splits, splits[1:], strict=False):
        assert int(after.valid_days[0][2:]) == int(before.valid_days[-1][2:]) + 1


def test_bad_offsets_raise():
    with pytest.raises(ValueError):
        rolling_splits(make_sales(120), n_windows=2, horizon=10, end_offset=-1)
    with pytest.raises(ValueError):
        rolling_splits(make_sales(120), n_windows=2, horizon=10, end_offset=100)
