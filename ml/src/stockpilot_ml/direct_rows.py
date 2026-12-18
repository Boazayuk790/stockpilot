"""Rows for the direct model of decision 0008: one row per series, origin and horizon day.

Every feature reads days up to the origin only. The exceptions are the calendar fields of the
target day, which are published in advance, and (for `direct_planned`) the target week's
price. Labels are the only other thing read after the origin. Unavailable values stay NaN.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

HORIZON = 28
MEAN_WINDOWS = (7, 14, 28, 56)
SAME_WEEKDAY = (4, 8)
ORIGIN_SPACING = 7
HISTORY_DAYS = 365
PAST_COLUMNS = [
    "mean_7", "count_7", "mean_14", "count_14", "mean_28", "count_28", "mean_56", "count_56",
    "wd_mean_4", "wd_mean_8", "last_value", "days_since_sale", "h",
    "wday", "month", "has_event", "snap", "dept", "store", "price_asof", "price_change_past",
]  # fmt: skip
ALL_COLUMNS = [*PAST_COLUMNS, "price_target", "price_change_planned"]
CONFIGS = {"direct_past": PAST_COLUMNS, "direct_planned": ALL_COLUMNS}
CATEGORICAL = ("dept", "store")


@dataclass(frozen=True)
class Context:
    ids: np.ndarray
    hist: np.ndarray  # series x training days, sales where on sale, NaN where not
    dept: np.ndarray
    store: np.ndarray
    state: np.ndarray
    wday: np.ndarray  # calendar arrays are indexed by day number - 1
    month: np.ndarray
    has_event: np.ndarray
    snap: np.ndarray  # states x calendar days
    day_week: np.ndarray
    week_end: np.ndarray
    price: np.ndarray  # series x weeks, NaN where no price

    @property
    def n_days(self) -> int:
        return self.hist.shape[1]


@dataclass(frozen=True)
class Rows:
    features: np.ndarray  # float32, columns follow ALL_COLUMNS
    labels: np.ndarray  # NaN where the target is off sale or beyond the history
    series: np.ndarray
    origin: np.ndarray
    horizon: np.ndarray


def _codes(values: pd.Series) -> np.ndarray:
    return pd.Index(sorted(values.unique())).get_indexer(values)


def make_context(sales, mask, prices, calendar, days) -> Context:
    """Context over the given training days. Sales after them are never loaded."""
    days = list(days)
    if days != [f"d_{n}" for n in range(1, len(days) + 1)]:
        raise ValueError("Days must be contiguous from d_1")
    if list(mask.index) != list(sales["id"]):
        raise ValueError("mask must have the same series order as sales")
    if not (prices["sell_price"] > 0).all():
        raise ValueError("Prices must be positive; a missing price is a missing row")
    if prices.duplicated(["item_id", "store_id", "wm_yr_wk"]).any():
        raise ValueError("Duplicate price rows")
    cal = calendar.assign(num=calendar["d"].str[2:].astype(int)).sort_values("num")
    if cal["num"].tolist() != list(range(1, len(cal) + 1)):
        raise ValueError("Calendar days must be contiguous from d_1")
    states = sorted(sales["state_id"].unique())
    missing = [s for s in states if f"snap_{s}" not in cal.columns]
    if missing:
        raise ValueError(f"Calendar has no snap_{missing[0]}")

    on_sale = mask[days].to_numpy(dtype=bool)
    hist = np.where(on_sale, sales[days].to_numpy(dtype=float), np.nan)
    weeks, day_week = np.unique(cal["wm_yr_wk"].to_numpy(), return_inverse=True)
    week_end = np.zeros(len(weeks), dtype=int)
    np.maximum.at(week_end, day_week, cal["num"].to_numpy())
    series = pd.MultiIndex.from_frame(sales[["item_id", "store_id"]])
    rows = series.get_indexer(pd.MultiIndex.from_frame(prices[["item_id", "store_id"]]))
    cols = pd.Index(weeks).get_indexer(prices["wm_yr_wk"])
    keep = (rows >= 0) & (cols >= 0)
    price = np.full((len(sales), len(weeks)), np.nan)
    price[rows[keep], cols[keep]] = prices["sell_price"].to_numpy(dtype=float)[keep]
    event = cal["event_name_1"].notna() | cal["event_name_2"].notna()
    return Context(
        ids=sales["id"].to_numpy(),
        hist=hist,
        dept=_codes(sales["dept_id"]),
        store=_codes(sales["store_id"]),
        state=pd.Index(states).get_indexer(sales["state_id"]),
        wday=cal["wday"].to_numpy(dtype=float),
        month=cal["month"].to_numpy(dtype=float),
        has_event=event.to_numpy(dtype=float),
        snap=np.stack([cal[f"snap_{s}"].to_numpy(dtype=float) for s in states]),
        day_week=day_week,
        week_end=week_end,
        price=price,
    )


def _mean_count(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ok = ~np.isnan(values)
    count = ok.sum(axis=1)
    total = np.where(ok, values, 0.0).sum(axis=1)
    mean = np.full(len(values), np.nan)
    np.divide(total, count, out=mean, where=count > 0)
    return mean, count


def origin_features(hist: np.ndarray, origin: int) -> dict[str, np.ndarray]:
    """Sales features as of the origin (1-based day number). Reads hist[:, :origin] only.

    wd_mean_k is series x 7: column r-1 serves target offsets h with (h - 1) % 7 == r - 1,
    the mean of the last k days that share the weekday of day origin + r, up to the origin.
    """
    if not 1 <= origin <= hist.shape[1]:
        raise ValueError(f"origin {origin} is outside the {hist.shape[1]} days of history")
    past = hist[:, :origin]
    n = len(past)
    out: dict[str, np.ndarray] = {}
    for window in MEAN_WINDOWS:
        out[f"mean_{window}"], out[f"count_{window}"] = _mean_count(past[:, -window:])
    for k in SAME_WEEKDAY:
        out[f"wd_mean_{k}"] = np.full((n, 7), np.nan)
    for r in range(1, 8):
        idx = np.array([origin + r - 7 * j - 1 for j in range(1, max(SAME_WEEKDAY) + 1)])
        values = past[:, idx[idx >= 0]]
        for k in SAME_WEEKDAY:
            out[f"wd_mean_{k}"][:, r - 1] = _mean_count(values[:, :k])[0]
    valid = ~np.isnan(past)
    rows = np.arange(n)
    last = past.shape[1] - 1 - np.argmax(valid[:, ::-1], axis=1)
    out["last_value"] = np.where(valid.any(axis=1), past[rows, last], np.nan)
    sold = past > 0
    last_sold = past.shape[1] - 1 - np.argmax(sold[:, ::-1], axis=1)
    out["days_since_sale"] = np.where(sold.any(axis=1), origin - 1 - last_sold, np.nan)
    return out


def training_origins(last_train_day: int) -> list[int]:
    """Origins every 7 days from L-28 back to L-364, so every target is a training day."""
    first = last_train_day - HISTORY_DAYS + 1
    origins = range(last_train_day - HORIZON, first - 1, -ORIGIN_SPACING)
    return sorted(o for o in origins if o >= 1)


def build_rows(ctx: Context, series, origins, on_sale_only: bool) -> Rows:
    """Rows for the given series indices and origins, series first, then horizon day.

    on_sale_only=True keeps training cells (target on sale, inside the history).
    on_sale_only=False keeps every cell, for forecasting.
    """
    series = np.asarray(series, dtype=int)
    n, n_cal = len(series), len(ctx.wday)
    hist, price = ctx.hist[series], ctx.price[series]
    h = np.arange(1, HORIZON + 1)
    parts = []
    for origin in origins:
        if origin + HORIZON > n_cal:
            raise ValueError(f"The calendar ends before d_{origin + HORIZON}")
        t = origin + h
        cols = {}
        for name, values in origin_features(hist, origin).items():
            cols[name] = values[:, (h - 1) % 7] if name.startswith("wd_") else values[:, None]
        cols["h"] = h[None, :]
        cols["wday"], cols["month"] = ctx.wday[t - 1][None, :], ctx.month[t - 1][None, :]
        cols["has_event"] = ctx.has_event[t - 1][None, :]
        cols["snap"] = ctx.snap[ctx.state[series]][:, t - 1]
        cols["dept"], cols["store"] = ctx.dept[series][:, None], ctx.store[series][:, None]
        finished = int(np.searchsorted(ctx.week_end, origin, side="right")) - 1
        asof = price[:, finished] if finished >= 0 else np.full(n, np.nan)
        before = price[:, finished - 4] if finished >= 4 else np.full(n, np.nan)
        cols["price_asof"] = asof[:, None]
        cols["price_change_past"] = (asof / before - 1)[:, None]
        target = price[:, ctx.day_week[t - 1]]
        earlier = price[:, ctx.day_week[np.clip(t - 29, 0, None)]]
        earlier = np.where((t - 28 >= 1)[None, :], earlier, np.nan)
        cols["price_target"], cols["price_change_planned"] = target, target / earlier - 1
        matrix = np.stack(
            [np.broadcast_to(cols[c], (n, HORIZON)) for c in ALL_COLUMNS], axis=-1
        ).astype(np.float32)
        labels = np.full((n, HORIZON), np.nan)
        inside = t <= ctx.n_days
        labels[:, inside] = hist[:, t[inside] - 1]
        keep = ~np.isnan(labels) if on_sale_only else np.ones((n, HORIZON), dtype=bool)
        parts.append(
            (
                matrix[keep],
                labels[keep].astype(np.float32),
                np.broadcast_to(series[:, None], (n, HORIZON))[keep],
                np.full(int(keep.sum()), origin),
                np.broadcast_to(h[None, :], (n, HORIZON))[keep],
            )
        )
    if not parts:
        raise ValueError("No origins given")
    return Rows(*[np.concatenate([p[i] for p in parts]) for i in range(5)])


def eligible_series(train_mask, days: int = HISTORY_DAYS) -> np.ndarray:
    """Series with at least one on-sale day in the last `days` training days."""
    return np.flatnonzero(np.asarray(train_mask, dtype=bool)[:, -days:].any(axis=1))


def stratified_sample(labels, eligible, size: int, seed: int = 42) -> np.ndarray:
    """Seeded sample, proportional to segment size (largest remainder), sorted."""
    labels = np.asarray(labels).astype(str)
    eligible = np.asarray(eligible, dtype=int)
    if size < 1:
        raise ValueError("size must be at least 1")
    if size >= len(eligible):
        return np.sort(eligible)
    inside = labels[eligible]
    segments, counts = np.unique(inside, return_counts=True)
    exact = counts * size / counts.sum()
    take = np.floor(exact).astype(int)
    order = np.argsort(-(exact - take), kind="stable")
    take[order[: size - take.sum()]] += 1
    rng = np.random.default_rng(seed)
    chosen = [
        rng.choice(eligible[inside == s], size=k, replace=False)
        for s, k in zip(segments, take, strict=True)
        if k > 0
    ]
    return np.sort(np.concatenate(chosen))
