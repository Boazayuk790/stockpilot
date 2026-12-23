import math

import pytest

from app.forecasting.reorder import REVIEW_DAYS, Suggestion, suggest


def run(*, forecast, on_hand, incoming=0, lead=7, supplier=True, **extra):
    return suggest(
        has_supplier=supplier,
        lead_time_days=lead,
        daily_forecast=forecast,
        on_hand=on_hand,
        incoming=incoming,
        **extra,
    )


def test_the_review_period_is_seven_days():
    assert REVIEW_DAYS == 7


# --- the six worked cases of decision 0011


def test_case_1_cover_below_the_lead_time_reorders_lead_time_plus_review():
    r = run(forecast=2.0, on_hand=10)  # P=10, C=5, order ceil(2*14 - 10)
    assert (r.status, r.reason, r.quantity) == ("reorder", None, 18)
    assert r.days_of_cover == pytest.approx(5.0)


def test_case_2_incoming_stock_lifts_the_cover_above_the_lead_time():
    r = run(forecast=2.0, on_hand=10, incoming=10)  # P=20, C=10
    assert (r.status, r.reason, r.quantity) == ("ok", None, None)
    assert r.days_of_cover == pytest.approx(10.0)


def test_case_3_cover_exactly_equal_to_the_lead_time_reorders():
    r = run(forecast=2.0, on_hand=10, incoming=4)  # P=14, C=7=L, order 28 - 14
    assert (r.status, r.quantity) == ("reorder", 14)
    assert r.days_of_cover == pytest.approx(7.0)


def test_case_4_no_stock_at_all():
    r = run(forecast=1.5, on_hand=0, lead=3)  # C=0, order ceil(1.5 * 10)
    assert (r.status, r.quantity) == ("reorder", 15)
    assert r.days_of_cover == 0.0


def test_case_5_the_quantity_rounds_up():
    r = run(forecast=5 / 11, on_hand=0)  # 5/11 * 14 = 6.36
    assert (r.status, r.quantity) == ("reorder", 7)


def test_case_6_plenty_of_stock_is_ok():
    r = run(forecast=5 / 11, on_hand=63)  # C = 138.6
    assert (r.status, r.quantity) == ("ok", None)
    assert r.days_of_cover == pytest.approx(138.6)


# --- floating point must not decide a boundary or a rounding


def test_a_zero_lead_time_reorders_only_when_nothing_is_left():
    empty = run(forecast=2.0, on_hand=0, lead=0)
    assert (empty.status, empty.quantity) == ("reorder", 14)  # 2 * (0 + 7)
    assert run(forecast=2.0, on_hand=1, lead=0).status == "ok"


def test_the_review_period_can_be_changed_and_must_be_at_least_one_day():
    r = run(forecast=2.0, on_hand=10, review_days=3)  # ceil(2 * 10 - 10)
    assert (r.status, r.quantity) == ("reorder", 10)
    for bad in (0, -1):
        with pytest.raises(ValueError):
            run(forecast=2.0, on_hand=10, review_days=bad)


# --- missing inputs: the reason, in the order of decision 0011


def test_no_supplier_is_reported_first():
    r = run(forecast=None, on_hand=5, lead=None, supplier=False)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_supplier", None)


def test_an_inactive_supplier_with_a_lead_time_is_still_no_supplier():
    r = run(forecast=2.0, on_hand=1, lead=7, supplier=False)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_supplier", None)


def test_a_missing_lead_time_comes_before_a_missing_forecast():
    r = run(forecast=None, on_hand=5, lead=None)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_lead_time", None)


def test_a_missing_forecast_is_reported_and_cover_is_unknown():
    r = run(forecast=None, on_hand=5)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_forecast", None)
    assert r.days_of_cover is None


def test_a_zero_forecast_is_no_demand_not_a_division():
    r = run(forecast=0.0, on_hand=5)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_demand", None)
    assert r.days_of_cover is None


def test_cover_is_still_reported_when_only_the_lead_time_is_missing():
    r = run(forecast=2.0, on_hand=10, lead=None)
    assert (r.status, r.reason, r.quantity) == ("no_suggestion", "no_lead_time", None)
    assert r.days_of_cover == pytest.approx(5.0)


# --- invalid numbers fail loudly


@pytest.mark.parametrize(
    "bad",
    [
        {"on_hand": -1},
        {"incoming": -1},
        {"forecast": -0.5},
        {"forecast": math.nan},
        {"lead": -1},
    ],
)
def test_negative_or_non_finite_inputs_are_refused(bad):
    args = {"forecast": 2.0, "on_hand": 10, "incoming": 0, "lead": 7} | bad
    with pytest.raises(ValueError):
        run(**args)


def test_the_result_is_an_immutable_suggestion():
    r = run(forecast=2.0, on_hand=10)
    assert isinstance(r, Suggestion)
    with pytest.raises(AttributeError):
        r.status = "ok"


def test_float_noise_cannot_flip_the_boundary():
    # 0.57 * 100 is 56.99999999999999 in floats, but 57 units at 0.57 a day is exactly 100 days.
    r = run(forecast=0.57, on_hand=57, lead=100)
    assert (r.status, r.quantity) == ("reorder", 4)  # ceil(0.57 * 107 - 57) = ceil(3.99)
    assert run(forecast=0.57, on_hand=58, lead=100).status == "ok"


def test_float_noise_cannot_add_a_unit():
    # 1.1 * 100 is 110.00000000000001 in floats, but the quantity is exactly 110.
    r = run(forecast=1.1, on_hand=0, lead=93)
    assert (r.status, r.quantity) == ("reorder", 110)


def test_a_tiny_forecast_still_suggests_at_least_one_unit():
    r = run(forecast=1e-12, on_hand=0, lead=7)
    assert (r.status, r.quantity) == ("reorder", 1)
