"""One global LightGBM demand model, retrained for each window (see docs/decisions/0005).

Only training days are ever passed to the feature builders, so the validation window cannot
be read. Unavailable features stay NaN, which LightGBM treats as missing. Forecasts are
clipped at zero.
"""

import lightgbm as lgb
import numpy as np
import pandas as pd

from stockpilot_ml.features import build_features
from stockpilot_ml.price_features import build_price_features
from stockpilot_ml.split import Split

ID_COLUMNS = ["id", "item_id", "dept_id", "store_id", "state_id"]
NO_PRICE = [
    "lag_28", "lag_35", "lag_42",
    "rolling_mean_7", "rolling_count_7", "rolling_mean_28", "rolling_count_28",
    "wday", "month", "has_event", "snap", "dept", "store",
]  # fmt: skip
PAST_ONLY = [*NO_PRICE, "price_asof_28", "price_change_past"]
CONFIGS = {
    "no_price": NO_PRICE,
    "past_only": PAST_ONLY,
    "planned": [*PAST_ONLY, "price_target", "price_change_planned"],
}
FEATURE_COLUMNS = CONFIGS["planned"]
CATEGORICAL = ("dept", "store")
CHUNK_DAYS = 28
PARAMS = {
    "objective": "tweedie",
    "tweedie_variance_power": 1.1,
    "learning_rate": 0.05,
    "num_leaves": 63,
    "min_data_in_leaf": 100,
    "seed": 42,
    "deterministic": True,
    "force_row_wise": True,
    "verbosity": -1,
}


def _train_view(sales: pd.DataFrame, mask: pd.DataFrame, split: Split):
    """Sales and mask with the validation days removed."""
    train_days = list(split.train_days)
    return sales[ID_COLUMNS + train_days], mask[train_days]


def _codes(values: pd.Series) -> np.ndarray:
    return pd.Index(sorted(values.unique())).get_indexer(values)


def _feature_matrix(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: pd.DataFrame,
    target_days: list[str],
) -> np.ndarray:
    """Rows are series, then days. Columns follow FEATURE_COLUMNS. float32, NaN kept."""
    base = build_features(sales, mask, calendar, target_days)
    price = build_price_features(sales, prices, calendar, target_days, "planned")
    repeat = len(target_days)
    extra = {
        "dept": np.repeat(_codes(sales["dept_id"]), repeat),
        "store": np.repeat(_codes(sales["store_id"]), repeat),
    }
    columns = []
    for name in FEATURE_COLUMNS:
        if name in extra:
            values = extra[name]
        elif name in base.columns:
            values = base[name].to_numpy()
        else:
            values = price[name].to_numpy()
        columns.append(values.astype(np.float32))
    return np.column_stack(columns)


def _training_rows(sales, mask, prices, calendar, split, history_days):
    if not 1 <= history_days <= len(split.train_days):
        raise ValueError(
            f"history_days={history_days} must be between 1 and {len(split.train_days)}"
        )
    days = list(split.train_days[-history_days:])
    rows = int(mask[days].to_numpy(dtype=bool).sum())
    features = np.empty((rows, len(FEATURE_COLUMNS)), dtype=np.float32)
    labels = np.empty(rows, dtype=np.float32)
    position = 0
    for start in range(0, len(days), CHUNK_DAYS):
        chunk = days[start : start + CHUNK_DAYS]
        on_sale = mask[chunk].to_numpy(dtype=bool).ravel()
        matrix = _feature_matrix(sales, mask, prices, calendar, chunk)[on_sale]
        stop = position + len(matrix)
        features[position:stop] = matrix
        labels[position:stop] = sales[chunk].to_numpy(dtype=float).ravel()[on_sale]
        position = stop
    return features, labels


def training_data(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: pd.DataFrame,
    split: Split,
    history_days: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Features and labels for the on-sale cells of the last `history_days` training days."""
    train_sales, train_mask = _train_view(sales, mask, split)
    return _training_rows(train_sales, train_mask, prices, calendar, split, history_days)


def forecast_window(
    sales: pd.DataFrame,
    mask: pd.DataFrame,
    prices: pd.DataFrame,
    calendar: pd.DataFrame,
    split: Split,
    history_days: int = 365,
    num_rounds: int = 300,
    configs: tuple[str, ...] | None = None,
) -> dict[str, np.ndarray]:
    """Train the chosen configurations on the window's history and forecast its validation days.

    `configs` defaults to all of them. Returns {config: series x validation days}, all finite
    and non-negative.
    """
    configs = tuple(CONFIGS) if configs is None else tuple(configs)
    if not configs or any(name not in CONFIGS for name in configs):
        raise ValueError(
            f"configs must be a non-empty subset of {list(CONFIGS)}, got {list(configs)}"
        )
    train_sales, train_mask = _train_view(sales, mask, split)
    features, labels = _training_rows(
        train_sales, train_mask, prices, calendar, split, history_days
    )
    valid_days = list(split.valid_days)
    future = _feature_matrix(train_sales, train_mask, prices, calendar, valid_days)
    forecasts = {}
    for name in configs:
        columns = CONFIGS[name]
        keep = [FEATURE_COLUMNS.index(column) for column in columns]
        categorical = [columns.index(column) for column in CATEGORICAL]
        dataset = lgb.Dataset(
            features[:, keep], label=labels, categorical_feature=categorical, params=PARAMS
        )
        booster = lgb.train(PARAMS, dataset, num_boost_round=num_rounds)
        predicted = np.maximum(booster.predict(future[:, keep]), 0.0)
        forecasts[name] = predicted.reshape(len(sales), len(valid_days))
    return forecasts
