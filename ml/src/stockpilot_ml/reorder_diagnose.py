"""Diagnosis after decision 0013: how much of rule B's lost demand comes from the forecast
seeing only sales? Same days as the protocol run. It explains, it cannot pass anything.
"""

import sys

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT
from stockpilot_ml.direct_benchmark import segment_labels
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.reorder_run import FIRST_LOADED, FIRST_SIM, LAST_SIM, START
from stockpilot_ml.reorder_sim import HISTORY, simulate, summarize

REPORT = REPO_ROOT / "experiments" / "reorder_diagnosis_0013.md"


def main() -> int:
    if REPORT.exists():
        raise SystemExit("The diagnosis report already exists.")
    days = [f"d_{i}" for i in range(FIRST_LOADED, LAST_SIM + 1)]
    ids = ["id", "item_id", "store_id"]
    raw = DEFAULT_RAW_DIR
    sales = pd.read_csv(raw / "sales_train_validation.csv", usecols=ids + days)
    calendar = pd.read_csv(raw / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)[days].to_numpy(bool)
    values = sales[days].to_numpy(np.int64)

    used = np.where(mask, values, 0)[:, START : START + HISTORY].sum(axis=1) > 0
    values, mask = values[used], mask[used]
    before = FIRST_SIM - FIRST_LOADED
    labels = segment_labels(values[:, :before], mask[:, :before])
    runs = {
        name: simulate(values[:, START:], mask[:, START:], "B", see_demand=see)
        for name, see in (("as run (sales)", False), ("true demand visible", True))
    }
    lines = [
        "# Diagnosis of rule B (decision 0013). Simulated. Not a test with pass marks.",
        "",
        "| group | forecast sees | lost demand | average stock | orders |",
        "|---|---|---|---|---|",
    ]
    for label in ["all", *sorted(set(labels))]:
        rows = slice(None) if label == "all" else labels == label
        for name, result in runs.items():
            m = summarize(result, rows)
            lines.append(
                f"| {label} | {name} | {m['lost_share']:.2%} | "
                f"{m['average_stock']:,.0f} | {m['orders']:,} |"
            )
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
