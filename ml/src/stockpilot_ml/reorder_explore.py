"""Exploration after decision 0013: fixed buffer days against a buffer that follows how much
each product's sales swing, compared at equal stock. Days already used, so it cannot pass.
"""

import sys

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.reorder_run import FIRST_LOADED, LAST_SIM, START
from stockpilot_ml.reorder_sim import HISTORY, simulate, summarize

REPORT = REPO_ROOT / "experiments" / "reorder_explore_buffers.md"
GRID = {"fixed days": ("buffer", (0, 1, 2, 3, 4, 6)), "variable": ("k", (0, 0.5, 1, 1.5, 2, 3))}
LEVELS = {"current rule's stock": 265_062, "0013 stock limit": 229_713}


def main() -> int:
    if REPORT.exists():
        raise SystemExit("The exploration report already exists.")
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
        "# Exploration: two kinds of buffer for rule B. Simulated. Not a test with pass marks.",
        "",
        "| buffer | size | lost demand | average stock |",
        "|---|---|---|---|",
    ]
    for name, (argument, sizes) in GRID.items():
        points[name] = []
        for size in sizes:
            m = summarize(simulate(values, mask, "B", **{argument: size}))
            points[name].append((m["average_stock"], m["lost_share"]))
            lines.append(f"| {name} | {size} | {m['lost_share']:.2%} | {m['average_stock']:,.0f} |")
    lines += ["", "## Lost demand at the same stock (interpolated)", ""]
    lines += ["| stock level | fixed days | variable |", "|---|---|---|"]
    for label, level in LEVELS.items():
        cells = []
        for name in GRID:
            stock, lost = zip(*sorted(points[name]), strict=True)
            inside = stock[0] <= level <= stock[-1]
            cells.append(f"{np.interp(level, stock, lost):.2%}" if inside else "not reached")
        lines.append(f"| {label} ({level:,}) | {cells[0]} | {cells[1]} |")
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
