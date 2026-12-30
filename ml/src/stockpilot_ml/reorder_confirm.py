"""The single run of decision 0014: weekly against twice-weekly ordering on d_346 to d_709."""

import sys

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.reorder_sim import HISTORY, simulate, summarize

HISTORY_START, FIRST_SIM, LAST_SIM = 318, 346, 709
REPORT = REPO_ROOT / "experiments" / "reorder_confirm_0014.md"


def run(values: np.ndarray, mask: np.ndarray) -> dict:
    """values and mask: series x days d_318 to d_709."""
    if values.shape != mask.shape or values.shape[1] != LAST_SIM - HISTORY_START + 1:
        raise ValueError("Expected days d_318 to d_709")
    used = np.where(mask, values, 0)[:, :HISTORY].sum(axis=1) > 0
    values, mask = values[used], mask[used]
    weekly = simulate(values, mask, "B", buffer=3, checks=(0,))
    twice = simulate(values, mask, "B", buffer=4, checks=(0, 3))
    return {"series": int(used.sum()), "weekly": summarize(weekly), "twice": summarize(twice)}


def marks(weekly: dict, twice: dict) -> dict[str, bool]:
    return {
        "at least 15% less lost demand": twice["lost_share"] <= 0.85 * weekly["lost_share"],
        "no more average stock": twice["average_stock"] <= weekly["average_stock"],
    }


def main() -> int:
    if REPORT.exists():
        raise SystemExit("The report already exists. The protocol allows one run.")
    days = [f"d_{i}" for i in range(HISTORY_START, LAST_SIM + 1)]
    ids = ["id", "item_id", "store_id"]
    raw = DEFAULT_RAW_DIR
    sales = pd.read_csv(raw / "sales_train_validation.csv", usecols=ids + days)
    calendar = pd.read_csv(raw / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)[days].to_numpy(bool)
    results = run(sales[days].to_numpy(np.int64), mask)

    passed = marks(results["weekly"], results["twice"])
    lines = [
        "# Twice-weekly ordering, single run of decision 0014. Every figure is simulated.",
        "",
        f"Series: {results['series']:,}. Days d_{FIRST_SIM} to d_{LAST_SIM}.",
        "",
        "| setting | lost demand | average stock | orders |",
        "|---|---|---|---|",
    ]
    for name in ("weekly", "twice"):
        m = results[name]
        lines.append(
            f"| {name} | {m['lost_share']:.2%} | {m['average_stock']:,.0f} | {m['orders']:,} |"
        )
    lines.append("")
    lines += [f"- {'PASS' if ok else 'FAIL'}: {name}" for name, ok in passed.items()]
    lines += ["", f"Overall: {'PASS' if all(passed.values()) else 'FAIL'}"]
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
