import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.direct_rows import (
    ALL_COLUMNS,
    PAST_COLUMNS,
    build_rows,
    eligible_series,
    make_context,
    origin_features,
    stratified_sample,
    training_origins,
)
from stockpilot_ml.onsale import on_sale_mask

N_DAYS, N_CAL = 150, 260


def day_names(first, last):
    return [f"d_{n}" for n in range(first, last + 1)]


def world():
    """Six series. Price in week w is 10 + w. s4 has no price in weeks 5 and 6, s5 starts in
    week 20 (day 134)."""
    rng = np.random.default_rng(0)
    every = np.arange(1, N_CAL + 1)
    week = (every - 1) // 7 + 1
    calendar = pd.DataFrame(
        {
            "d": day_names(1, N_CAL),
            "wm_yr_wk": 11100 + week,
            "wday": (every - 1) % 7 + 1,
            "month": (every - 1) // 30 % 12 + 1,
            "event_name_1": [("Cup" if n % 25 == 0 else None) for n in every],
            "event_name_2": None,
            "snap_CA": every % 2,
            "snap_TX": (every % 3 == 0).astype(int),
        }
    )
    rows, price_rows = [], []
    for i in range(6):
        state = "CA" if i % 2 == 0 else "TX"
        row = {"id": f"s{i}", "item_id": f"i{i}", "dept_id": f"D{i % 2}"}
        row |= {"store_id": f"{state}_1", "state_id": state}
        sold = rng.integers(0, 6, N_DAYS)
        rows.append(row | dict(zip(day_names(1, N_DAYS), sold, strict=True)))
        for w in range(20 if i == 5 else 1, week.max() + 1):
            if i == 4 and w in (5, 6):
                continue
            price_rows.append((f"i{i}", f"{state}_1", 11100 + w, 10.0 + w))
    sales = pd.DataFrame(rows)
    prices = pd.DataFrame(price_rows, columns=["item_id", "store_id", "wm_yr_wk", "sell_price"])
    return sales, on_sale_mask(sales, prices, calendar), prices, calendar


def context(world_=None):
    sales, mask, prices, calendar = world_ or world()
    return make_context(sales, mask, prices, calendar, day_names(1, N_DAYS))


def col(rows, name):
    return rows.features[:, ALL_COLUMNS.index(name)]


# --- origin features, hand computed


def test_origin_features_match_hand_computation():
    hist = np.full((4, 45), np.nan)
    hist[0, :40] = np.arange(1, 41)
    hist[0, 38] = np.nan  # day 39 off sale
    hist[1, :40] = np.arange(1, 41)
    hist[1, 37:40] = 0  # nothing sold on days 38 to 40
    hist[3, :40] = 5.0
    hist[:, 40:] = 777.0  # after the origin: must not be read
    f = origin_features(hist, 40)
    assert f["mean_7"][0] == pytest.approx(220 / 6) and f["count_7"][0] == 6
    assert (
        f["mean_14"][0] == pytest.approx((sum(range(27, 41)) - 39) / 13) and f["count_14"][0] == 13
    )
    assert f["mean_28"][0] == pytest.approx(703 / 27) and f["count_28"][0] == 27
    assert f["last_value"][0] == 40 and f["days_since_sale"][0] == 0
    # target offset 7 shares the origin's weekday: days 40, 33, 26, 19, 12, 5
    assert f["wd_mean_4"][0, 6] == pytest.approx((40 + 33 + 26 + 19) / 4)
    assert f["wd_mean_8"][0, 6] == pytest.approx(135 / 6)
    # target offset 6: days 39 (off sale), 32, 25, 18, 11, 4
    assert f["wd_mean_4"][0, 5] == pytest.approx(25.0)
    assert f["wd_mean_8"][0, 5] == pytest.approx(18.0)
    assert f["last_value"][1] == 0 and f["days_since_sale"][1] == 3
    assert np.isnan(f["mean_7"][2]) and f["count_56"][2] == 0
    assert np.isnan(f["last_value"][2]) and np.isnan(f["days_since_sale"][2])
    assert np.isnan(f["wd_mean_4"][2]).all()
    assert f["mean_56"][3] == 5.0 and f["count_56"][3] == 40


def test_origin_outside_the_history_is_refused():
    with pytest.raises(ValueError):
        origin_features(np.zeros((1, 10)), 11)


# --- no look-ahead


def test_features_never_read_anything_after_the_origin():
    sales, mask, prices, calendar = world()
    origin = 100
    days = day_names(1, N_DAYS)
    base = build_rows(make_context(sales, mask, prices, calendar, days), range(6), [origin], False)
    after = day_names(origin + 1, N_DAYS)
    sales2, mask2, prices2 = sales.copy(), mask.copy(), prices.copy()
    sales2[after] = 999
    mask2[after] = ~mask[after]
    prices2.loc[prices2["wm_yr_wk"] > 11100 + 14, "sell_price"] += 5  # week 14 ends on day 98
    other = build_rows(
        make_context(sales2, mask2, prices2, calendar, days), range(6), [origin], False
    )
    for name in PAST_COLUMNS:
        np.testing.assert_array_equal(col(base, name), col(other, name), err_msg=name)
    assert not np.array_equal(col(base, "price_target"), col(other, "price_target"))
    assert not np.array_equal(base.labels, other.labels, equal_nan=True)


def test_the_context_only_holds_the_training_days_it_was_given():
    sales, mask, prices, calendar = world()
    short = make_context(sales, mask, prices, calendar, day_names(1, 100))
    assert short.n_days == 100
    with pytest.raises(ValueError, match="origin"):
        build_rows(short, range(6), [101], False)


# --- horizon rows and calendar


def test_each_series_and_origin_gets_28_horizon_rows_with_target_day_calendar():
    sales, _, _, calendar = world()
    rows = build_rows(context(), range(6), [100], False)
    assert len(rows.features) == 6 * 28
    assert rows.series.tolist() == np.repeat(np.arange(6), 28).tolist()
    assert rows.horizon.tolist() == list(range(1, 29)) * 6
    assert col(rows, "h").tolist() == list(range(1, 29)) * 6
    by_day = calendar.set_index("d")
    target = [f"d_{100 + h}" for h in rows.horizon]
    assert col(rows, "wday").tolist() == by_day.loc[target, "wday"].tolist()
    assert col(rows, "month").tolist() == by_day.loc[target, "month"].tolist()
    assert (
        col(rows, "has_event").tolist()
        == by_day.loc[target, "event_name_1"].notna().astype(int).tolist()
    )
    state = np.where(rows.series % 2 == 0, "snap_CA", "snap_TX")
    expected = [by_day.loc[d, s] for d, s in zip(target, state, strict=True)]
    assert col(rows, "snap").tolist() == expected
    assert col(rows, "dept").tolist() == (rows.series % 2).tolist()
    assert set(col(rows, "store").tolist()) == {0.0, 1.0}


def test_same_weekday_feature_follows_the_target_weekday():
    rows = build_rows(context(), [0], [100], False)
    sales = world()[0]
    values = sales.loc[0, day_names(1, N_DAYS)].to_numpy(dtype=float)
    on_sale = world()[1].iloc[0].to_numpy()
    for h in (1, 7, 8, 15):
        r = (h - 1) % 7 + 1
        days = [100 + r - 7 * j for j in range(1, 5)]
        kept = [values[d - 1] for d in days if on_sale[d - 1]]
        assert col(rows, "wd_mean_4")[h - 1] == pytest.approx(np.mean(kept))


def test_past_and_planned_prices_follow_the_week_rules():
    rows = build_rows(context(), [0], [100], False)
    # origin 100: week 14 (days 92 to 98) is the last finished week, price 24, week 10 is 20
    assert set(col(rows, "price_asof").tolist()) == {24.0}
    np.testing.assert_allclose(col(rows, "price_change_past"), 24 / 20 - 1)
    # h = 1: day 101 is in week 15 (price 25), day 73 is in week 11 (price 21)
    assert col(rows, "price_target")[0] == 25.0
    assert col(rows, "price_change_planned")[0] == pytest.approx(25 / 21 - 1)


# --- on-sale cells and NaN


def test_training_rows_are_the_on_sale_cells_only():
    _, mask, _, _ = world()
    origins = [60, 67]
    rows = build_rows(context(), range(6), origins, True)
    expected = sum(
        int(mask.iloc[:, o + h - 1].sum()) for o in origins for h in range(1, 29) if o + h <= N_DAYS
    )
    assert len(rows.features) == expected and not np.isnan(rows.labels).any()
    target = rows.origin + rows.horizon
    assert mask.to_numpy()[rows.series, target - 1].all()
    assert (target <= N_DAYS).all()


def test_missing_evidence_stays_nan_and_is_never_zero():
    rows = build_rows(context(), range(6), [100], False)
    new = rows.series == 5  # first priced on day 134
    for name in ("mean_7", "mean_56", "wd_mean_4", "wd_mean_8", "last_value", "days_since_sale"):
        assert np.isnan(col(rows, name)[new]).all(), name
    assert (col(rows, "count_56")[new] == 0).all()
    assert np.isnan(col(rows, "price_asof")[new]).all()
    assert not np.isnan(col(rows, "mean_56")[~new]).any()


# --- sampling and origins


def test_sample_is_seeded_proportional_and_only_from_eligible_series():
    labels = np.array(["A"] * 600 + ["B"] * 300 + ["C"] * 100)
    eligible = np.arange(1000)[np.arange(1000) % 10 != 3]  # 900 eligible: 540 / 270 / 90
    first = stratified_sample(labels, eligible, 100)
    again = stratified_sample(labels, eligible, 100)
    assert first.tolist() == again.tolist() and len(first) == len(set(first.tolist())) == 100
    assert set(first.tolist()) <= set(eligible.tolist())
    assert [int((labels[first] == s).sum()) for s in "ABC"] == [60, 30, 10]
    assert first.tolist() == sorted(first.tolist())
    assert stratified_sample(labels, eligible, 100, seed=7).tolist() != first.tolist()


def test_sample_size_uses_largest_remainders_and_small_pools_return_everything():
    labels = np.array(["A"] * 5 + ["B"] * 3 + ["C"] * 2)
    assert len(stratified_sample(labels, np.arange(10), 4)) == 4
    assert stratified_sample(labels, np.arange(10), 10).tolist() == list(range(10))
    assert stratified_sample(labels, np.arange(4), 50).tolist() == [0, 1, 2, 3]
    with pytest.raises(ValueError):
        stratified_sample(labels, np.arange(10), 0)


def test_eligible_series_need_an_on_sale_day_in_the_last_365_days():
    mask = np.zeros((5, 400), dtype=bool)
    mask[0, 34] = True  # day 35: just older than the last 365 days (days 36 to 400)
    mask[1, 399] = True  # day 400
    mask[2, 35] = True  # day 36: the first day inside
    mask[3, 0:20] = True  # long ago
    assert eligible_series(mask).tolist() == [1, 2]


def test_training_origins_are_weekly_and_every_target_is_a_training_day():
    last = 1073
    origins = training_origins(last)
    assert origins[-1] == last - 28 and len(origins) == 49
    assert all(b - a == 7 for a, b in zip(origins, origins[1:], strict=False))
    assert origins[0] >= last - 364 and max(origins) + 28 <= last
    assert max(training_origins(500)) + 28 <= 500
