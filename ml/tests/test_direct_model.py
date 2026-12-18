import numpy as np
import pytest

try:
    from tests.test_direct_rows import day_names, world
except ImportError:  # tests directory is not a package
    from test_direct_rows import day_names, world

from stockpilot_ml.direct_model import direct_window, peak_memory_bytes
from stockpilot_ml.split import Split

SPLIT = Split(day_names(1, 120), day_names(121, 148))
ROUNDS = 20


def run(world_=None, config="direct_past", **kwargs):
    sales, mask, prices, calendar = world_ or world()
    return direct_window(sales, mask, prices, calendar, SPLIT, config, rounds=ROUNDS, **kwargs)


def test_forecast_shapes_nan_for_ineligible_series_and_finite_non_negative_otherwise():
    result = run()
    for key in ("forecast", "backcast"):
        values = result[key]
        assert values.shape == (6, 28)
        assert np.isnan(values[5]).all()  # s5 is first priced on day 134
        assert np.isfinite(values[:5]).all() and (values[:5] >= 0).all()


def test_planned_prices_run_too():
    result = run(config="direct_planned")
    assert np.isfinite(result["forecast"][:5]).all()


def test_unknown_config_is_refused():
    with pytest.raises(ValueError, match="config"):
        run(config="lgbm_past_only")


def test_the_run_is_deterministic():
    first, second = run(), run()
    for key in ("forecast", "backcast"):
        np.testing.assert_array_equal(first[key], second[key])


def test_nothing_from_the_validation_days_is_read():
    sales, mask, prices, calendar = world()
    base = run((sales, mask, prices, calendar))
    sales2, mask2 = sales.copy(), mask.copy()
    valid = day_names(121, 148)
    sales2[valid] = 999
    mask2[valid] = ~mask[valid]
    other = run((sales2, mask2, prices, calendar))
    for key in ("forecast", "backcast"):
        np.testing.assert_array_equal(base[key], other[key])


def test_the_backcast_never_reads_the_last_28_training_days():
    sales, mask, prices, calendar = world()
    base = run((sales, mask, prices, calendar))
    sales2, mask2 = sales.copy(), mask.copy()
    last = day_names(93, 120)
    sales2[last] = 999
    mask2[last] = ~mask[last]
    other = run((sales2, mask2, prices, calendar))
    np.testing.assert_array_equal(base["backcast"], other["backcast"])
    assert not np.array_equal(base["forecast"], other["forecast"], equal_nan=True)


def test_sample_size_limits_the_training_series_not_the_forecast():
    full = run()
    small = run(sample_size=3)
    assert small["fits"]["main"]["sampled_series"] == 3
    assert full["fits"]["main"]["sampled_series"] == 5
    assert small["fits"]["main"]["rows"] < full["fits"]["main"]["rows"]
    assert np.isfinite(small["forecast"][:5]).all()


def test_fit_info_records_time_rows_and_memory():
    info = run()["fits"]
    assert info["main"]["last_day"] == 120 and info["backcast"]["last_day"] == 92
    for fit in info.values():
        assert fit["rows"] > 0 and fit["seconds"] > 0 and fit["rounds"] == ROUNDS
    assert peak_memory_bytes() is None or peak_memory_bytes() > 0


def test_short_training_history_is_refused():
    sales, mask, prices, calendar = world()
    with pytest.raises(ValueError):
        direct_window(
            sales, mask, prices, calendar, Split(day_names(1, 20), day_names(21, 48)),
            "direct_past", rounds=ROUNDS,
        )  # fmt: skip
