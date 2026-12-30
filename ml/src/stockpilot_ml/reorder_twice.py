"""Exploration after decision 0013: rule B checked weekly against twice a week, compared at
equal stock. Days already used, so it cannot pass anything.
"""

import sys

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.reorder_run import FIRST_LOADED, LAST_SIM, START
from stockpilot_ml.reorder_sim import HISTORY, simulate, summarize

REPORT = REPO_ROOT / "experiments" / "reorder_explore_twice_weekly.md"
SCHEDULES = {"weekly": (0,), "twice a week": (0, 3)}
BUFFERS = (0, 1, 2, 3, 4, 6, 8, 10)
LEVELS = {"current rule's stock": 265_062, "0013 stock limit": 229_713}
BAR = 0.08


def main() -> int:
    if REPORT.exists():
        raise SystemExit("The report already exists.")
    days = [f"d_{i}" for i in range(FIRST_LOADED, LAST_SIM + 1)]
    ids = ["id", "item_id", "store_id"]
    raw = DEFAULT_RAW_DIR
    sales = pd.read_csv(raw / "sales_train_validation.csv", usecols=ids + days)
    calendar = pd.read_csv(raw / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)[days].to_numpy(bool)
    values = sales[days].to_numpy(np.int64)
    used = np.where(mask, values, 0)[:, START : START + HISTORY].sum(axis=1) > 0
    values, mask = values[used][:, START:], mask[used][:, START:]

    points = {}
    lines = [
        "# Exploration: weekly against twice a week (rule B). Simulated. Not a pass/fail test.",
        "",
        "| checks | buffer days | lost demand | average stock | orders |",
        "|---|---|---|---|---|",
    ]
    for name, checks in SCHEDULES.items():
        points[name] = []
        for buffer in BUFFERS:
            m = summarize(simulate(values, mask, "B", buffer=buffer, checks=checks))
            points[name].append((m["average_stock"], m["lost_share"], m["orders"]))
            lines.append(
                f"| {name} | {buffer} | {m['lost_share']:.2%} | "
                f"{m['average_stock']:,.0f} | {m['orders']:,} |"
            )
    lines += ["", "## At the same stock (interpolated)", ""]
    lines += ["| stock level | checks | lost demand | orders |", "|---|---|---|---|"]
    at_current = float("nan")
    for label, level in LEVELS.items():
        for name in SCHEDULES:
            stock, lost, orders = zip(*sorted(points[name]), strict=True)
            if not stock[0] <= level <= stock[-1]:
                lines.append(f"| {label} ({level:,}) | {name} | not reached | |")
                continue
            share = float(np.interp(level, stock, lost))
            if name == "twice a week" and label == "current rule's stock":
                at_current = share
            count = np.interp(level, stock, orders)
            lines.append(f"| {label} ({level:,}) | {name} | {share:.2%} | {count:,.0f} |")
    met = "MET" if at_current <= BAR else "NOT MET"
    lines += ["", f"Bar set beforehand (8% or less at current stock): {met}."]
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
