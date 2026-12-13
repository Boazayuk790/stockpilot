import pandas as pd
import pytest

from stockpilot_ml.split import chronological_split


def make_sales(n_days: int) -> pd.DataFrame:
    data: dict[str, list] = {"id": ["a"]}
    for day in range(1, n_days + 1):
        data[f"d_{day}"] = [day]
    return pd.DataFrame(data)


def test_last_horizon_days_become_validation():
    split = chronological_split(make_sales(10), horizon=3)
    assert split.train_days == [f"d_{day}" for day in range(1, 8)]
    assert split.valid_days == ["d_8", "d_9", "d_10"]


def test_windows_are_disjoint_contiguous_and_in_time_order():
    split = chronological_split(make_sales(40), horizon=7)
    train = [int(day[2:]) for day in split.train_days]
    valid = [int(day[2:]) for day in split.valid_days]
    assert not set(train) & set(valid)
    assert max(train) < min(valid)
    assert train + valid == list(range(1, 41))


def test_order_comes_from_day_numbers_not_column_position():
    frame = make_sales(12)[["id"] + [f"d_{day}" for day in range(12, 0, -1)]]
    split = chronological_split(frame, horizon=2)
    assert split.valid_days == ["d_11", "d_12"]
    assert "d_11" not in split.train_days
    assert split.train_days[-1] == "d_10"


def test_m5_sized_frame_uses_the_competition_horizon():
    split = chronological_split(make_sales(1913))
    assert split.valid_days[0] == "d_1886"
    assert split.valid_days[-1] == "d_1913"
    assert split.train_days[-1] == "d_1885"
    assert len(split.valid_days) == 28


@pytest.mark.parametrize("horizon", [0, -1, 10, 11])
def test_invalid_horizon_raises(horizon):
    with pytest.raises(ValueError, match="horizon"):
        chronological_split(make_sales(10), horizon=horizon)
