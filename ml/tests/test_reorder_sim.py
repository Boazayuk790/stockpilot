import numpy as np

from stockpilot_ml.reorder_run import FIRST_SIM, LAST_SIM, render, run
from stockpilot_ml.reorder_sim import simulate, summarize, verdicts


def steady(days, later=1):
    """28 days of history at 1 a day, then `days` simulated days at `later` a day."""
    demand = np.array([[1] * 28 + [later] * days])
    return demand, np.ones_like(demand, dtype=bool)


def figures(rule, days, later=1, **kwargs):
    m = summarize(simulate(*steady(days, later), rule, warmup=0, **kwargs))
    return (m["lost"], m["orders"], m["lost_days"], round(m["average_stock"] * days))


def test_the_original_rule_orders_too_late_for_a_weekly_check():
    # 17 units. At day 15 there are 3: it orders 11, which arrive a week later.
    assert figures("A", 21) == (4, 1, 4, 136)


def test_the_weekly_target_rule_does_not_run_out_on_steady_sales():
    assert figures("B", 14) == (0, 1, 0, 133)
    assert figures("B", 21) == (0, 2, 0, 175)
    assert figures("C", 21) == figures("B", 21)  # no warning when sales are steady


def test_the_fixed_point_and_daily_rules():
    assert figures("D", 21)[:3] == (4, 1, 4)
    assert figures("E", 21)[:3] == (0, 14, 0)


def test_the_warning_orders_early_in_a_rush():
    # 5 a day after a history of 1 a day. C is warned on day 3 and that order lands on day 10.
    assert figures("B", 10, later=5)[:2] == (33, 1)
    assert figures("C", 10, later=5)[:2] == (28, 2)


def test_a_shorter_lead_time_shifts_every_cover_period():
    assert figures("B", 14, lead=3) == (0, 1, 0, 105)


def test_warm_up_days_are_not_measured():
    m = summarize(simulate(*steady(21), "A", warmup=14))
    assert (m["demand"], m["lost"], m["orders"]) == (7, 4, 1)


def test_off_sale_days_have_no_demand():
    demand, on_sale = steady(14)
    on_sale[0, 30:35] = False
    assert summarize(simulate(demand, on_sale, "B", warmup=0))["demand"] == 9


def test_pass_marks():
    def m(lost, stock):
        return {"lost_share": lost, "average_stock": stock}

    good = verdicts({"A": m(0.08, 100), "B": m(0.04, 130), "C": m(0.03, 134), "D": m(0.09, 90)})
    assert all(good.values())
    bad = verdicts({"A": m(0.08, 100), "B": m(0.07, 140), "C": m(0.069, 150), "D": m(0.06, 90)})
    assert not any(bad.values())


def test_the_runner_reports_every_rule_and_never_reaches_the_holdout():
    assert (FIRST_SIM, LAST_SIM) == (710, 1073)
    values = np.ones((3, 729), dtype=np.int64)
    results = run(values, np.ones_like(values, dtype=bool))
    assert sorted(results["overall"]) == [3, 7, 14]
    text = render(results, "abc123")
    assert "abc123" in text and "| E |" in text


def test_seeing_true_demand_stops_stockouts_shrinking_the_forecast():
    # 5 a day after a history of 1 a day: 17 units are gone on day 4.
    # From sales, day 8 orders 26. From true demand it orders 34.
    assert figures("B", 21, later=5)[:2] == (62, 2)
    assert figures("B", 21, later=5, see_demand=True)[:2] == (54, 2)


def test_the_variable_buffer_is_zero_when_sales_never_vary():
    assert figures("B", 21, k=1.0) == figures("B", 21, buffer=0)


def test_the_variable_buffer_grows_when_sales_swing():
    # History 0, 2, 0, 2: mean 1, standard deviation 1. Start 17 units.
    # k=1 targets ceil(14 + sqrt(14)) = 18, so day 1 orders. k=0 targets 14 and does not.
    demand = np.array([[0, 2] * 17 + [0]])
    on_sale = np.ones_like(demand, dtype=bool)
    orders = [
        summarize(simulate(demand, on_sale, "B", warmup=0, k=k))["orders"] for k in (0.0, 1.0)
    ]
    assert orders == [0, 1]


def test_twice_weekly_orders_smaller_amounts_more_often():
    # 1 a day, checks on days 1, 4, 8, 11. Longest gap 4, so the target is 14.
    # Day 8 orders 4 and day 11 orders 3.
    assert figures("B", 14, checks=(0, 3)) == (0, 2, 0, 133)
