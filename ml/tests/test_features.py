import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from stockpilot_ml.baselines import moving_average_forecast, seasonal_naive_forecast
from stockpilot_ml.features import build_features

SALES_DAYS = 80
CALENDAR_DAYS = 120


def names(first: int, last: int) -> list[str]:
    return [f"d_{n}" for n in range(first, last + 1)]


def make_world():
    """a (CA) and c (WI) are always on sale. b (TX) launches on day 30."""
    numbers = np.arange(1, SALES_DAYS + 1)
    days = names(1, SALES_DAYS)
    values = np.vstack([numbers, np.where(numbers >= 30, 100 + numbers, 0), 200 + numbers])
    on_sale = np.vstack([numbers >= 1, numbers >= 30, numbers >= 1])
    sales = pd.DataFrame(values, columns=days)
    sales.insert(0, "id", ["a", "b", "c"])
    sales.insert(1, "state_id", ["CA", "TX", "WI"])
    mask = pd.DataFrame(on_sale, index=["a", "b", "c"], columns=days)
    every = np.arange(1, CALENDAR_DAYS + 1)
    calendar = pd.DataFrame(
        {
            "d": names(1, CALENDAR_DAYS),
            "wday": (every - 1) % 7 + 1,
            "month": (every - 1) // 30 + 1,
            "event_name_1": np.where(every == 70, "SuperBowl", None),
            "event_name_2": np.where(every == 71, "Easter", None),
            "snap_CA": (every % 2 == 0).astype(int),
            "snap_TX": (every % 3 == 0).astype(int),
            "snap_WI": (every % 5 == 0).astype(int),
        }
    )
    return sales, mask, calendar


def row(features: pd.DataFrame, series: str, day: int) -> pd.Series:
    return features.set_index(["id", "d"]).loc[(series, f"d_{day}")]


# --- lags


def test_lags_read_28_35_and_42_days_back():
    result = build_features(*make_world(), ["d_75"])
    a, b = row(result, "a", 75), row(result, "b", 75)
    assert [a["lag_28"], a["lag_35"], a["lag_42"]] == [47, 40, 33]
    assert [b["lag_28"], b["lag_35"], b["lag_42"]] == [147, 140, 133]


def test_lags_before_launch_or_before_day_one_are_nan():
    result = build_features(*make_world(), ["d_30", "d_60"])
    b60 = row(result, "b", 60)
    assert b60["lag_28"] == 132
    assert np.isnan(b60["lag_35"]) and np.isnan(b60["lag_42"])
    a30 = row(result, "a", 30)
    assert a30["lag_28"] == 2
    assert np.isnan(a30["lag_35"]) and np.isnan(a30["lag_42"])


def test_zero_sales_on_an_on_sale_day_stays_zero():
    sales, mask, calendar = make_world()
    sales.loc[0, "d_47"] = 0
    result = build_features(sales, mask, calendar, ["d_75"])
    assert row(result, "a", 75)["lag_28"] == 0


# --- rolling windows


def test_rolling_windows_are_calendar_days_ending_28_days_back():
    result = build_features(*make_world(), ["d_75"])
    a, b = row(result, "a", 75), row(result, "b", 75)
    assert (a["rolling_mean_7"], a["rolling_count_7"]) == (44.0, 7)  # days 41..47
    assert (a["rolling_mean_28"], a["rolling_count_28"]) == (33.5, 28)  # days 20..47
    assert (b["rolling_mean_7"], b["rolling_count_7"]) == (144.0, 7)
    assert (b["rolling_mean_28"], b["rolling_count_28"]) == (138.5, 18)  # days 30..47


def test_unpriced_days_are_excluded_without_extending_the_window():
    sales, mask, calendar = make_world()
    mask.loc["a", ["d_45", "d_46"]] = False
    sales.loc[0, ["d_45", "d_46"]] = 0
    a = row(build_features(sales, mask, calendar, ["d_75"]), "a", 75)
    assert a["rolling_count_7"] == 5
    assert a["rolling_mean_7"] == pytest.approx(217 / 5)  # days 41..44 and 47


def test_insufficient_history_is_explicit():
    result = build_features(*make_world(), ["d_28", "d_32", "d_57", "d_58"])
    none = row(result, "a", 28)  # the window ends before day 1
    assert np.isnan(none["rolling_mean_7"]) and none["rolling_count_7"] == 0
    partial = row(result, "a", 32)  # only days 1..4 exist
    assert (partial["rolling_mean_7"], partial["rolling_count_7"]) == (2.5, 4)
    unlaunched = row(result, "b", 57)  # the window ends on day 29
    assert np.isnan(unlaunched["rolling_mean_28"]) and unlaunched["rolling_count_28"] == 0
    launched = row(result, "b", 58)  # exactly one on-sale day
    assert (launched["rolling_mean_28"], launched["rolling_count_28"]) == (130.0, 1)


# --- calendar and SNAP


def test_snap_comes_from_each_series_own_state():
    result = build_features(*make_world(), ["d_74", "d_75", "d_70"])
    snap = {series: group["snap"].tolist() for series, group in result.groupby("id")}
    assert snap == {"a": [1, 0, 1], "b": [0, 1, 0], "c": [0, 1, 1]}


def test_calendar_fields_describe_the_target_day():
    result = build_features(*make_world(), ["d_69", "d_70", "d_71"])
    a = result[result["id"] == "a"]
    assert a["wday"].tolist() == [6, 7, 1]
    assert a["month"].tolist() == [3, 3, 3]
    assert a["has_event"].tolist() == [0, 1, 1]


def test_only_requested_rows_are_built_in_the_requested_order():
    result = build_features(*make_world(), ["d_75", "d_60"])
    assert result["id"].tolist() == ["a", "a", "b", "b", "c", "c"]
    assert result["d"].tolist() == ["d_75", "d_60"] * 3


# --- leakage


@pytest.mark.parametrize("origin", [35, 45, 58, 66, 79])
def test_no_feature_reads_data_after_the_forecast_origin(origin):
    sales, mask, calendar = make_world()
    targets = names(origin + 1, origin + 28)
    before = build_features(sales, mask, calendar, targets)
    later = names(origin + 1, SALES_DAYS)

    changed_sales, changed_mask = sales.copy(), mask.copy()
    changed_sales[later] = 999
    changed_mask[later] = ~changed_mask[later]
    assert_frame_equal(before, build_features(changed_sales, changed_mask, calendar, targets))

    cut = build_features(sales.drop(columns=later), mask.drop(columns=later), calendar, targets)
    assert_frame_equal(before, cut)
    assert before["lag_28"].notna().any()


@pytest.mark.parametrize("target", [57, 64, 75, 90])
def test_boundary_is_exactly_28_days_before_the_target(target):
    sales, mask, calendar = make_world()
    source = target - 28
    before = build_features(sales, mask, calendar, [f"d_{target}"])

    changed = sales.copy()
    changed[names(source + 1, SALES_DAYS)] = 999
    assert_frame_equal(before, build_features(changed, mask, calendar, [f"d_{target}"]))

    changed = sales.copy()
    changed.loc[0, f"d_{source}"] = 500  # positive control: this day must be read
    after = build_features(changed, mask, calendar, [f"d_{target}"])
    assert row(after, "a", target)["lag_28"] == 500


def test_column_order_does_not_matter():
    sales, mask, calendar = make_world()
    shuffled = sales[["id", "state_id"] + names(1, SALES_DAYS)[::-1]]
    assert_frame_equal(
        build_features(sales, mask, calendar, ["d_75"]),
        build_features(shuffled, mask[mask.columns[::-1]], calendar, ["d_75"]),
    )


# --- agreement with the established baselines


def test_features_agree_with_baselines_where_they_see_the_same_data():
    sales, mask, calendar = make_world()
    origin = 60
    days = names(1, origin)
    train = sales[days].to_numpy(dtype=float)
    on_sale = mask[days].to_numpy(dtype=bool)
    targets = names(origin + 22, origin + 28)
    result = build_features(sales, mask, calendar, targets)

    last = result[result["d"] == f"d_{origin + 28}"]
    moving = moving_average_forecast(train, on_sale, horizon=1)[:, 0]
    np.testing.assert_allclose(last["rolling_mean_28"].to_numpy(), moving)

    weekday = calendar.set_index("d")["wday"]
    seasonal = seasonal_naive_forecast(
        train, on_sale, weekday[days].tolist(), weekday[targets].tolist()
    )
    np.testing.assert_array_equal(result["lag_28"].to_numpy().reshape(3, 7), seasonal)


# --- bad requests


def test_target_more_than_28_days_past_the_sales_raises():
    build_features(*make_world(), ["d_108"])  # the furthest day allowed
    with pytest.raises(ValueError, match="d_109"):
        build_features(*make_world(), ["d_109"])


def test_target_missing_from_the_calendar_raises():
    sales, mask, calendar = make_world()
    with pytest.raises(ValueError, match="calendar"):
        build_features(sales, mask, calendar.iloc[:70], ["d_75"])


def test_unknown_state_raises():
    sales, mask, calendar = make_world()
    sales.loc[0, "state_id"] = "NY"
    with pytest.raises(ValueError, match="state"):
        build_features(sales, mask, calendar, ["d_75"])


def test_mask_in_a_different_series_order_raises():
    sales, mask, calendar = make_world()
    with pytest.raises(ValueError, match="mask"):
        build_features(sales, mask.iloc[::-1], calendar, ["d_75"])


def test_missing_day_column_raises():
    sales, mask, calendar = make_world()
    with pytest.raises(ValueError, match="contiguous"):
        build_features(
            sales.drop(columns=["d_10"]), mask.drop(columns=["d_10"]), calendar, ["d_75"]
        )
