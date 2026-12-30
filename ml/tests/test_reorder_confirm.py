import numpy as np

from stockpilot_ml.reorder_confirm import FIRST_SIM, HISTORY_START, LAST_SIM, marks, run


def test_the_days_are_the_frozen_ones():
    assert (HISTORY_START, FIRST_SIM, LAST_SIM) == (318, 346, 709)


def test_pass_marks():
    def m(lost, stock):
        return {"lost_share": lost, "average_stock": stock}

    assert all(marks(m(0.10, 100), m(0.085, 100)).values())
    assert not any(marks(m(0.10, 100), m(0.086, 101)).values())


def test_run_compares_both_settings():
    values = np.ones((3, 392), dtype=np.int64)
    results = run(values, np.ones_like(values, dtype=bool))
    assert results["series"] == 3
    assert results["twice"]["orders"] > results["weekly"]["orders"]
