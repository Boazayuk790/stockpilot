"""Run the simulation of decision 0013 on M5 and write the report once.

Only d_345 to d_1073 are loaded, so the holdout is never read.
"""

import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT
from stockpilot_ml.direct_benchmark import segment_labels
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.reorder_sim import HISTORY, RULES, simulate, summarize, verdicts

FIRST_SIM, LAST_SIM = 710, 1073
FIRST_LOADED = 345  # 365 days before the simulation, for the product groups
LEADS = (7, 3, 14)
REPORT = REPO_ROOT / "experiments" / "reorder_sim_0013.md"
START = FIRST_SIM - HISTORY - FIRST_LOADED


def run(values: np.ndarray, mask: np.ndarray) -> dict:
    """values and mask: series x days d_345 to d_1073."""
    if values.shape != mask.shape or values.shape[1] != LAST_SIM - FIRST_LOADED + 1:
        raise ValueError("Expected days d_345 to d_1073")
    used = np.where(mask, values, 0)[:, START : START + HISTORY].sum(axis=1) > 0
    values, mask = values[used], mask[used]
    before = FIRST_SIM - FIRST_LOADED
    labels = segment_labels(values[:, :before], mask[:, :before])
    results = {"series": int(used.sum()), "overall": {}, "segments": {}}
    for lead in LEADS:
        sims = {r: simulate(values[:, START:], mask[:, START:], r, lead) for r in RULES}
        results["overall"][lead] = {r: summarize(s) for r, s in sims.items()}
        if lead == 7:
            for label in sorted(set(labels)):
                rows = labels == label
                results["segments"][label] = {r: summarize(s, rows) for r, s in sims.items()}
    return results


def _table(metrics: dict) -> list[str]:
    lines = [
        "| rule | lost demand | average stock (units) | orders | days with lost demand |",
        "|---|---|---|---|---|",
    ]
    for rule, m in metrics.items():
        lines.append(
            f"| {rule} | {m['lost_share']:.2%} | {m['average_stock']:,.0f} | "
            f"{m['orders']:,} | {m['lost_days']:,} |"
        )
    return lines


def render(results: dict, commit: str) -> str:
    lines = [
        "# Simulated reorder rules on M5 (protocol: decision 0013)",
        "",
        f"Code at commit {commit}. Days d_{FIRST_SIM} to d_{LAST_SIM}, first 28 not measured.",
        f"Series: {results['series']:,}. Every figure is simulated, not observed in a shop.",
        "",
        "A original, B weekly target, C B plus warning, D fixed point, E daily (reported only).",
        "",
        "## Verdicts (lead time 7)",
        "",
    ]
    for name, passed in verdicts(results["overall"][7]).items():
        lines.append(f"- {'PASS' if passed else 'FAIL'}: {name}")
    for lead, metrics in results["overall"].items():
        lines += ["", f"## Lead time {lead} days", "", *_table(metrics)]
    for label, metrics in results["segments"].items():
        lines += ["", f"## Group {label}, lead time 7", "", *_table(metrics)]
    return "\n".join(lines) + "\n"


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def main(argv: list[str]) -> int:
    if REPORT.exists():
        raise SystemExit("The report already exists. The protocol allows one run.")
    if _git("status", "--porcelain"):
        raise SystemExit("Commit the code first, so the result is tied to it.")
    raw = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    days = [f"d_{i}" for i in range(FIRST_LOADED, LAST_SIM + 1)]
    ids = ["id", "item_id", "store_id"]
    sales = pd.read_csv(raw / "sales_train_validation.csv", usecols=ids + days)
    calendar = pd.read_csv(raw / "calendar.csv", usecols=["d", "wm_yr_wk"])
    prices = pd.read_csv(raw / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)
    results = run(sales[days].to_numpy(np.int64), mask[days].to_numpy(bool))
    report = render(results, _git("rev-parse", "--short", "HEAD"))
    REPORT.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
