"""Train the LightGBM configurations on the rolling windows and score them with the baselines.

Baselines and models are scored together, so every forecast is judged on the same cells.
The final holdout (d_1914 to d_1941) is never loaded: `rolling_splits` refuses it.
"""

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from stockpilot_ml.baselines import REPO_ROOT, evaluate, make_forecasts
from stockpilot_ml.compare import CALENDAR_COLUMNS
from stockpilot_ml.eda import DEFAULT_RAW_DIR
from stockpilot_ml.metrics import bias
from stockpilot_ml.model import forecast_window
from stockpilot_ml.onsale import on_sale_mask
from stockpilot_ml.rolling import rolling_splits
from stockpilot_ml.split import Split

REFERENCE = "moving_average_28"
METRICS = ("mae", "rmsse", "bias")
FORECAST_DIR = REPO_ROOT / "ml" / "data" / "forecasts"


@dataclass(frozen=True)
class ModelWindow:
    split: Split
    scores: dict[str, dict[str, float]]
    scored_cells: int
    on_sale_cells: int
    seconds: float
    forecasts: dict[str, np.ndarray] | None = None


def score_window(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    calendar: pd.DataFrame,
    prices: pd.DataFrame,
    split: Split,
    history_days: int,
    num_rounds: int,
) -> ModelWindow:
    """MAE, RMSSE and bias for every baseline and model, on the same scored cells."""
    started = time.perf_counter()
    forecasts = make_forecasts(sales, mask, calendar, split)
    learned = forecast_window(sales, mask, prices, calendar, split, history_days, num_rounds)
    forecasts |= {f"lgbm_{name}": values for name, values in learned.items()}
    evaluation = evaluate(sales, mask, forecasts, split)

    actual = sales[split.valid_days].to_numpy(dtype=float)
    cells = mask[split.valid_days].to_numpy(dtype=bool)
    cells = cells & np.logical_and.reduce([~np.isnan(f) for f in forecasts.values()])
    scores = {
        name: {
            "mae": metrics["mae"],
            "rmsse": metrics["rmsse"],
            "bias": bias(actual, forecasts[name], cells),
        }
        for name, metrics in evaluation.metrics.items()
    }
    return ModelWindow(
        split, scores, evaluation.scored_cells, evaluation.on_sale_cells,
        time.perf_counter() - started, forecasts,
    )  # fmt: skip


def summarise_scores(windows: list[ModelWindow], reference: str = REFERENCE) -> pd.DataFrame:
    """Equal-weight means, plus the windows each forecast beats the reference in."""
    tables = {
        metric: pd.DataFrame([{n: s[metric] for n, s in w.scores.items()} for w in windows])
        for metric in METRICS
    }
    columns = {
        "mae_mean": tables["mae"].mean(),
        "rmsse_mean": tables["rmsse"].mean(),
        "bias_mean": tables["bias"].mean(),
        "abs_bias_mean": tables["bias"].abs().mean(),
    }
    for metric in ("mae", "rmsse"):
        better = tables[metric].lt(tables[metric][reference], axis=0)
        columns[f"{metric}_wins"] = better.sum()
    return pd.DataFrame(columns)


def peak_memory_gb() -> float:
    """Peak memory of this process in GB (Windows working set, or Linux max RSS)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD,
        ]  # fmt: skip
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
        return counters.PeakWorkingSetSize / 1024**3
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2


def save_forecasts(window: ModelWindow, path: Path) -> None:
    """Save every forecast of a window (float64, exactly as scored) for offline analysis."""
    if window.forecasts is None:
        raise ValueError("This window has no forecasts to save")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **window.forecasts)


def load_forecasts(path: Path) -> dict[str, np.ndarray]:
    with np.load(path) as stored:
        return {name: stored[name] for name in stored.files}


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def render_model_report(
    windows: list[ModelWindow], history_days: int, num_rounds: int, peak_gb: float
) -> str:
    window_rows, score_rows = [], []
    for number, window in enumerate(windows, start=1):
        days = window.split.valid_days
        window_rows.append(
            [
                str(number),
                f"{days[0]} to {days[-1]}",
                f"{window.scored_cells} / {window.on_sale_cells}",
                f"{window.seconds:.0f}",
            ]
        )
        for name, values in window.scores.items():
            score_rows.append(
                [str(number), name, f"{values['mae']:.4f}", f"{values['rmsse']:.4f}"]
                + [f"{values['bias']:+.4f}"]
            )
    summary_rows = [
        [
            name,
            f"{row['mae_mean']:.4f}",
            f"{row['rmsse_mean']:.4f}",
            f"{row['bias_mean']:+.4f}",
            f"{row['abs_bias_mean']:.4f}",
            str(int(row["mae_wins"])),
            str(int(row["rmsse_wins"])),
        ]
        for name, row in summarise_scores(windows).iterrows()
    ]
    lines = [
        f"# LightGBM against the baselines ({history_days} days of training history)",
        "",
        "Generated by `python -m stockpilot_ml.run_model`. Configuration: docs/decisions/0005.",
        "",
        "## Method",
        "",
        f"- One global model per configuration, retrained per window. {num_rounds} rounds,",
        "  Tweedie variance power 1.1, fixed settings, no tuning on these windows.",
        f"- Training rows: on-sale days in the {history_days} days before each window.",
        "- Models and baselines are scored together on the same cells (on sale, every forecast",
        "  available), so no forecast gets an easier set of cells.",
        "- Bias = sum(forecast - actual) / sum(actual) on those cells. Positive means",
        "  over-forecasting. Errors of opposite sign can cancel, so the mean absolute bias",
        "  across windows is shown too.",
        "- Wins count windows where a forecast beats the 28-day moving average (lower is better).",
        "- Final holdout: d_1914 to d_1941. Not used.",
        f"- Peak memory of the run: {peak_gb:.2f} GB.",
        "",
        "## Windows",
        "",
        *_table(["window", "days", "scored / on-sale", "seconds"], window_rows),
        "## Scores by window",
        "",
        *_table(["window", "forecast", "MAE", "RMSSE", "bias"], score_rows),
        "## Across windows (equal weight)",
        "",
        *_table(
            ["forecast", "mean MAE", "mean RMSSE", "mean bias", "mean abs bias"]
            + ["MAE wins vs moving average", "RMSSE wins vs moving average"],
            summary_rows,
        ),
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Score LightGBM against the baselines.")
    parser.add_argument("--history", type=int, default=365, help="training days before a window")
    parser.add_argument("--rounds", type=int, default=300)
    parser.add_argument("--only", type=int, help="run only this window number; writes no report")
    parser.add_argument("--save-forecasts", action="store_true", help="keep forecasts in ml/data")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    args = parser.parse_args(argv)

    sales = pd.read_csv(args.raw_dir / "sales_train_validation.csv")
    calendar = pd.read_csv(args.raw_dir / "calendar.csv", usecols=CALENDAR_COLUMNS)
    prices = pd.read_csv(args.raw_dir / "sell_prices.csv")
    mask = on_sale_mask(sales, prices, calendar)
    splits = rolling_splits(sales)
    if args.only is not None:
        if not 1 <= args.only <= len(splits):
            raise SystemExit(f"--only must be between 1 and {len(splits)}")
        splits = [splits[args.only - 1]]

    windows = []
    for split in splits:
        window = score_window(sales, mask, calendar, prices, split, args.history, args.rounds)
        print(
            f"{split.valid_days[0]} to {split.valid_days[-1]}: {window.seconds:.0f} s", flush=True
        )
        windows.append(window)
        if args.save_forecasts:
            name = f"model_{args.history}d_{split.valid_days[0]}.npz"
            save_forecasts(window, FORECAST_DIR / name)
    report = render_model_report(windows, args.history, args.rounds, peak_memory_gb())
    print(report)
    if args.only is None:
        path = REPO_ROOT / "experiments" / f"model_{args.history}d.md"
        if path.exists():
            print(f"{path.name} already exists and was left unchanged")
        else:
            path.write_text(report, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
