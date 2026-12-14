"""Controlled hybrid forecasting experiment using saved LightGBM forecasts."""

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import (
    REPO_ROOT,
    evaluate,
    moving_average_forecast,
)
from stockpilot_ml.compare import CALENDAR_COLUMNS
from stockpilot_ml.diagnostics import series_profile
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.metrics import bias
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.run_model import FORECAST_DIR, load_forecasts

HISTORIES = (365, 730)
MODEL = "lgbm_planned"
REFERENCE = "moving_average_28"


def run_window(sales, mask, split, history, number):
    path = FORECAST_DIR / f"model_{history}d_{split.valid_days[0]}.npz"
    saved = load_forecasts(path)

    required = {REFERENCE, MODEL}
    if not required.issubset(saved):
        raise ValueError(f"{path.name} is missing: {required - saved.keys()}")
    return score_window(sales, mask, split, saved, number)


def route_mask(train, train_mask) -> np.ndarray:
    """Series sent to the model: regular and high volume, judged on training days only."""
    profile = series_profile(train, train_mask, days=365)
    return (profile["demand"].to_numpy() == "regular") & (profile["volume"].to_numpy() == "high")


def hybrid_forecast(route, model, fallback) -> np.ndarray:
    return np.where(route[:, None], model, fallback)


def score_window(sales, mask, split, saved, number):
    train = sales[split.train_days].to_numpy(dtype=float)
    train_mask = mask[split.train_days].to_numpy(dtype=bool)
    horizon = len(split.valid_days)

    ma14 = moving_average_forecast(train, train_mask, horizon, window=14)
    route = route_mask(train, train_mask)
    hybrid = hybrid_forecast(route, saved[MODEL], ma14)

    forecasts = {
        "moving_average_14": ma14,
        REFERENCE: saved[REFERENCE],
        MODEL: saved[MODEL],
        "hybrid": hybrid,
    }

    evaluation = evaluate(sales, mask, forecasts, split)
    actual = sales[split.valid_days].to_numpy(dtype=float)
    valid = mask[split.valid_days].to_numpy(dtype=bool)
    common = valid & np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])

    scores = {
        name: {
            "mae": values["mae"],
            "rmsse": values["rmsse"],
            "bias": bias(actual, forecasts[name], common),
        }
        for name, values in evaluation.metrics.items()
    }

    return {
        "window": number,
        "days": f"{split.valid_days[0]} to {split.valid_days[-1]}",
        "scored": evaluation.scored_cells,
        "on_sale": evaluation.on_sale_cells,
        "routed": int(route.sum()),
        "scores": scores,
    }


def render_report(results, history):
    names = ["moving_average_14", REFERENCE, MODEL, "hybrid"]
    lines = [
        f"# Controlled hybrid forecasting experiment ({history}d)",
        "",
        "## Method",
        "",
        "- MA14 and MA28 are moving-average baselines.",
        "- Hybrid uses LightGBM planned-price forecasts for regular/high-demand",
        "  series and MA14 for all other series.",
        "- Routing profiles use the last 365 training days only.",
        "- Every forecast is evaluated on exactly the same scored cells.",
        "- RMSSE is the existing unweighted per-series metric.",
        "- Four chronological 28-day windows; no tuning.",
        "- Final holdout d_1914 to d_1941 remains untouched.",
        "- Caution: MA14, the routing rule and the planned-price configuration were chosen",
        "  after reading diagnostics on these same four windows. Results here are",
        "  optimistic and are not a clean out-of-sample test.",
        "- Scored cells are those where all four forecasts exist, so MA28 scores can differ",
        "  slightly from model_365d.md, which also required seasonal naive and every",
        "  LightGBM configuration.",
        "",
        "## Results by window",
        "",
        "| Window | Days | Scored cells | Routed series | Forecast | MAE | RMSSE | Bias |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]

    for result in results:
        for name in names:
            score = result["scores"][name]
            lines.append(
                f"| {result['window']} | {result['days']} | "
                f"{result['scored']:,} | {result['routed']:,} | {name} | "
                f"{score['mae']:.4f} | {score['rmsse']:.4f} | "
                f"{score['bias']:+.4f} |"
            )

    lines += [
        "",
        "## Equal-weight summary across windows",
        "",
        "| Forecast | Mean MAE | Mean RMSSE | Mean bias | Mean absolute bias | "
        "MAE wins vs MA28 | RMSSE wins vs MA28 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for name in names:
        mae_values = [r["scores"][name]["mae"] for r in results]
        rmsse_values = [r["scores"][name]["rmsse"] for r in results]
        bias_values = [r["scores"][name]["bias"] for r in results]
        reference_mae = [r["scores"][REFERENCE]["mae"] for r in results]
        reference_rmsse = [r["scores"][REFERENCE]["rmsse"] for r in results]

        lines.append(
            f"| {name} | {np.mean(mae_values):.4f} | "
            f"{np.mean(rmsse_values):.4f} | {np.mean(bias_values):+.4f} | "
            f"{np.mean(np.abs(bias_values)):.4f} | "
            f"{sum(a < b for a, b in zip(mae_values, reference_mae, strict=True))} / 4 | "
            f"{sum(a < b for a, b in zip(rmsse_values, reference_rmsse, strict=True))} / 4 |"
        )

    return "\n".join(lines) + "\n"


def main():
    sales = pd.read_csv(DEFAULT_RAW_DIR / "sales_train_validation.csv")
    calendar = pd.read_csv(
        DEFAULT_RAW_DIR / "calendar.csv",
        usecols=CALENDAR_COLUMNS,
    )
    prices = pd.read_csv(
        DEFAULT_RAW_DIR / "sell_prices.csv",
        usecols=["item_id", "store_id", "wm_yr_wk"],
    )
    mask = on_sale_mask(sales, prices, calendar)
    splits = rolling_splits(sales)

    for history in HISTORIES:
        results = []
        for number, split in enumerate(splits, start=1):
            result = run_window(sales, mask, split, history, number)
            results.append(result)
            print(
                f"{history}d | window {number} | {result['days']} | {result['scored']:,} cells",
                flush=True,
            )

        report = render_report(results, history)
        path = REPO_ROOT / "experiments" / f"hybrid_{history}d.md"
        path.write_text(report, encoding="utf-8", newline="\n")
        print(f"\n{report}\nReport saved: {path}")


if __name__ == "__main__":
    main()
