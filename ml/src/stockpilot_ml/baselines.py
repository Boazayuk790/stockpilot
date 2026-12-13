"""Baseline forecasters and their evaluation on the validation window.

Forecasters read training days only. A NaN forecast means "no on-sale training evidence":
the series is not forecast, and NaN is never replaced by zero. Scoring uses the on-sale
validation cells where every baseline has a forecast, so the baselines are compared fairly.
"""

import platform
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.eda import DEFAULT_RAW_DIR, zero_share
from stockpilot_ml.metrics import count_undefined, mae, mase, mase_per_series, rmse, rmsse, wape
from stockpilot_ml.onsale import on_sale_mask, sales_on_unpriced_days, zero_share_on_sale
from stockpilot_ml.prices import price_vs_first_sale
from stockpilot_ml.split import Split, chronological_split

MA_WINDOW = 28
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REPORT = REPO_ROOT / "experiments" / "baselines.md"


def naive_forecast(train: np.ndarray, train_on_sale: np.ndarray, horizon: int) -> np.ndarray:
    """Repeat each series' last on-sale training value. NaN if it was never on sale."""
    train = np.asarray(train, dtype=float)
    train_on_sale = np.asarray(train_on_sale, dtype=bool)
    n_series, n_days = train.shape
    last = n_days - 1 - np.argmax(train_on_sale[:, ::-1], axis=1)
    values = np.where(train_on_sale.any(axis=1), train[np.arange(n_series), last], np.nan)
    return np.repeat(values[:, None], horizon, axis=1)


def moving_average_forecast(
    train: np.ndarray, train_on_sale: np.ndarray, horizon: int, window: int = MA_WINDOW
) -> np.ndarray:
    """Mean of the on-sale days inside the last `window` training days. NaN if there are none."""
    recent = np.asarray(train, dtype=float)[:, -window:]
    on_sale = np.asarray(train_on_sale, dtype=bool)[:, -window:]
    counts = on_sale.sum(axis=1)
    totals = np.where(on_sale, recent, 0.0).sum(axis=1)
    mean = np.divide(totals, counts, out=np.full(len(counts), np.nan), where=counts > 0)
    return np.repeat(mean[:, None], horizon, axis=1)


def seasonal_naive_forecast(
    train: np.ndarray,
    train_on_sale: np.ndarray,
    train_weekdays: list[int],
    valid_weekdays: list[int],
) -> np.ndarray:
    """For each validation weekday, the value of the most recent training day with that weekday.

    NaN where that day was not on sale, or where no training day has that weekday.
    """
    train = np.asarray(train, dtype=float)
    train_on_sale = np.asarray(train_on_sale, dtype=bool)
    weekdays = np.asarray(train_weekdays)
    result = np.full((train.shape[0], len(valid_weekdays)), np.nan)
    for position, weekday in enumerate(valid_weekdays):
        matches = np.flatnonzero(weekdays == weekday)
        if matches.size:
            column = matches[-1]
            result[:, position] = np.where(train_on_sale[:, column], train[:, column], np.nan)
    return result


def make_forecasts(
    sales: pd.DataFrame, mask: pd.DataFrame, calendar: pd.DataFrame, split: Split
) -> dict[str, np.ndarray]:
    """All baselines. Only the training columns of `sales` and `mask` are read."""
    train = sales[split.train_days].to_numpy(dtype=float)
    train_on_sale = mask[split.train_days].to_numpy(dtype=bool)
    weekday = calendar.set_index("d")["wday"]
    horizon = len(split.valid_days)
    return {
        "naive": naive_forecast(train, train_on_sale, horizon),
        "seasonal_naive": seasonal_naive_forecast(
            train,
            train_on_sale,
            weekday[split.train_days].tolist(),
            weekday[split.valid_days].tolist(),
        ),
        f"moving_average_{MA_WINDOW}": moving_average_forecast(train, train_on_sale, horizon),
    }


@dataclass(frozen=True)
class Evaluation:
    metrics: dict[str, dict[str, float]]
    on_sale_cells: int
    scored_cells: int
    cold_start_series: int


def evaluate(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    forecasts: dict[str, np.ndarray],
    split: Split,
) -> Evaluation:
    """Score every baseline on on-sale validation cells where all baselines have a forecast."""
    actual = sales[split.valid_days].to_numpy(dtype=float)
    valid_on_sale = mask[split.valid_days].to_numpy(dtype=bool)
    train = sales[split.train_days].to_numpy(dtype=float)
    train_on_sale = mask[split.train_days].to_numpy(dtype=bool)
    defined = np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])
    scored = valid_on_sale & defined
    metrics: dict[str, dict[str, float]] = {}
    for name, forecast in forecasts.items():
        filled = np.nan_to_num(forecast, nan=0.0)  # cells outside `scored` are never read
        per_series = mase_per_series(actual, filled, scored, train, train_on_sale)
        metrics[name] = {
            "mae": mae(actual, filled, scored),
            "rmse": rmse(actual, filled, scored),
            "wape": wape(actual, filled, scored),
            "mase": mase(actual, filled, scored, train, train_on_sale),
            "rmsse": rmsse(actual, filled, scored, train, train_on_sale),
            "undefined_mase": float(count_undefined(per_series)),
        }
    return Evaluation(
        metrics=metrics,
        on_sale_cells=int(valid_on_sale.sum()),
        scored_cells=int(scored.sum()),
        cold_start_series=int((~train_on_sale.any(axis=1)).sum()),
    )


def render_report(
    evaluation: Evaluation,
    evidence: dict[str, float],
    setup: dict[str, str],
) -> str:
    table = [
        "| baseline | MAE | RMSE | WAPE | MASE | RMSSE | series without MASE |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, values in evaluation.metrics.items():
        cells = [f"{values[key]:.4f}" for key in ("mae", "rmse", "wape", "mase", "rmsse")]
        table.append(f"| {name} | " + " | ".join(cells) + f" | {int(values['undefined_mase'])} |")
    excluded = evaluation.on_sale_cells - evaluation.scored_cells
    coverage = evaluation.scored_cells / evaluation.on_sale_cells
    lines = [
        "# Baseline forecasts on the M5 validation window",
        "",
        "Generated by `python -m stockpilot_ml.baselines`. The same data and library versions",
        "give the same numbers.",
        "",
        "## Setup",
        "",
        "- Data: M5 Forecasting - Accuracy, `sales_train_validation.csv` from",
        "  `m5-forecasting-accuracy.zip` (MD5 86f57416a314197f40a17cc6fc60cbb4).",
        f"- Training days: {setup['train_range']}.",
        f"- Validation days: {setup['valid_range']} (the 28-day competition horizon).",
        f"- Environment: {setup['versions']}.",
        "",
        "## Decision: only on-sale days count as demand",
        "",
        "A day is on sale when the series has a price in that week of `sell_prices.csv`.",
        "A zero before a series' first price is not a demand observation: the item was not",
        "offered, so nothing could have been sold.",
        "",
        f"- {evidence['unpriced_leading_share']:.1%} of the zeros before a series' first sale",
        "  fall on unpriced days.",
        f"- Sales recorded on unpriced days: {int(evidence['sales_on_unpriced_days'])}.",
        f"- Zero share: {evidence['zero_share_all']:.1%} over all cells,",
        f"  {evidence['zero_share_on_sale']:.1%} over on-sale cells only.",
        "",
        "Counting pre-launch zeros as demand would pull the moving average of a recently",
        "launched item toward zero and forecast it too low.",
        "",
        "## How missing evidence is handled (NaN rules)",
        "",
        "- Naive: the last on-sale training value. NaN if the series was never on sale in",
        "  training.",
        "- Seasonal naive: the value from the most recent training day with the same weekday,",
        "  only if that day was on sale. Otherwise NaN.",
        f"- Moving average ({MA_WINDOW} days): the mean of the on-sale days inside the last",
        f"  {MA_WINDOW} training days. NaN if there are none.",
        "- NaN is never filled with zero. Cold-start series (no on-sale training day) are not",
        f"  forecast by these baselines: {evaluation.cold_start_series} series.",
        "- Forecasts read training days only. The on-sale mask of the validation days only",
        "  chooses which cells are scored. Tests change the validation sales and mask and",
        "  assert the forecasts do not move.",
        "",
        "## Scoring",
        "",
        "- Cells scored: on-sale validation cells where every baseline has a forecast, so the",
        "  baselines are compared on the same cells.",
        f"- On-sale validation cells: {evaluation.on_sale_cells}.",
        f"  Scored: {evaluation.scored_cells} ({coverage:.1%}).",
        f"  Excluded because a baseline had no forecast: {excluded}.",
        "- MAE, RMSE and WAPE pool all scored cells. MASE and RMSSE are computed per series and",
        "  averaged over series where they are defined. The scale uses training on-sale pairs",
        "  only. Series with an undefined scale or no scored cell are skipped and counted.",
        "- RMSSE here is unweighted. The official M5 score weights series by recent dollar",
        "  sales, so these numbers are not comparable with the leaderboard.",
        "",
        "## Results",
        "",
        *table,
        "",
        "## Limitations",
        "",
        "- One 28-day window. It may sit on an unusual period. Rolling-origin evaluation is",
        "  not done yet.",
        "- Only simple baselines. They set the bar a learned model has to beat.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    raw_dir = Path(argv[0]) if argv else DEFAULT_RAW_DIR
    report_path = Path(argv[1]) if len(argv) > 1 else DEFAULT_REPORT
    sales = pd.read_csv(raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(raw_dir / "calendar.csv", usecols=["d", "date", "wm_yr_wk", "wday"])
    prices = pd.read_csv(raw_dir / "sell_prices.csv", usecols=["item_id", "store_id", "wm_yr_wk"])
    mask = on_sale_mask(sales, prices, calendar)
    split = chronological_split(sales)
    forecasts = make_forecasts(sales, mask, calendar, split)
    evaluation = evaluate(sales, mask, forecasts, split)

    dates = calendar.set_index("d")["date"]
    train_first, train_last = split.train_days[0], split.train_days[-1]
    valid_first, valid_last = split.valid_days[0], split.valid_days[-1]
    setup = {
        "train_range": f"{train_first} to {train_last} "
        f"({dates[train_first]} to {dates[train_last]})",
        "valid_range": f"{valid_first} to {valid_last} "
        f"({dates[valid_first]} to {dates[valid_last]})",
        "versions": f"Python {platform.python_version()}, pandas {pd.__version__}, "
        f"numpy {np.__version__}",
    }
    evidence = {
        "zero_share_all": zero_share(sales),
        "zero_share_on_sale": zero_share_on_sale(sales, mask),
        "unpriced_leading_share": price_vs_first_sale(sales, prices, calendar)["unpriced_share"],
        "sales_on_unpriced_days": float(sales_on_unpriced_days(sales, mask)),
    }
    report = render_report(evaluation, evidence, setup)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    print(f"Report written to {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
