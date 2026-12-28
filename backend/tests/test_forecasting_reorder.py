import math

import pytest

from app.forecasting.reorder import BUFFER_DAYS, REVIEW_DAYS, Suggestion, suggest


def run(*, forecast, on_hand, incoming=0, lead=7, supplier=True, **extra):
    return suggest(
        has_supplier=supplier,
        lead_time_days=lead,
        daily_forecast=forecast,
        on_hand=on_hand,
        incoming=incoming,
        **extra,
    )


def result(r):
    return (r.status, r.target_stock, r.quantity)


def test_the_review_and_buffer_days():
    assert (REVIEW_DAYS, BUFFER_DAYS) == (7, 3)


# --- the worked cases of amendment 2 to decision 0011


@pytest.mark.parametrize(
    ("forecast", "lead", "position", "expected"),
    [
        (1.0, 7, 8, ("reorder", 17, 9)),
        (1.0, 7, 16, ("reorder", 17, 1)),
        (1.0, 7, 17, ("ok", 17, None)),
        (2.0, 7, 10, ("reorder", 34, 24)),
        (2.0, 7, 20, ("reorder", 34, 14)),
        (2.0, 7, 34, ("ok", 34, None)),
        (1.5, 3, 0, ("reorder", 20, 20)),
        (5 / 11, 7, 0, ("reorder", 8, 8)),
        (5 / 11, 7, 63, ("ok", 8, None)),
        (2.0, 0, 19, ("reorder", 20, 1)),
    ],
)
def test_stock_is_topped_up_to_the_target(forecast, lead, position, expected):
    assert result(run(forecast=forecast, lead=lead, on_hand=position)) == expected


def test_incoming_stock_counts_toward_the_target():
    r = run(forecast=1.0, on_hand=8, incoming=9)
    assert result(r) == ("ok", 17, None)
    assert r.days_of_cover == pytest.approx(17.0)


def test_the_periods_can_be_changed_and_are_validated():
    assert run(forecast=2.0, on_hand=10, review_days=3).quantity == 16  # 2 * 13 - 10
    assert run(forecast=2.0, on_hand=10, buffer_days=0).quantity == 18  # 2 * 14 - 10
    for bad in ({"review_days": 0}, {"buffer_days": -1}):
        with pytest.raises(ValueError):
            run(forecast=2.0, on_hand=10, **bad)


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
    assert r.target_stock is None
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


def test_float_noise_cannot_add_a_unit():
    # 1.1 * 100 is 110.00000000000001 in floats, but the target is exactly 110.
    assert result(run(forecast=1.1, on_hand=0, lead=90)) == ("reorder", 110, 110)
    assert result(run(forecast=1.1, on_hand=110, lead=90)) == ("ok", 110, None)
