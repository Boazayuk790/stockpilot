import numpy as np
import pandas as pd
import pytest

from stockpilot_ml.baselines import Evaluation
from stockpilot_ml.compare import feature_forecasts, render_comparison


def make_features() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": ["a", "a", "b", "b"],
            "d": ["d_5", "d_6", "d_5", "d_6"],
            "lag_28": [1.0, 2.0, 3.0, np.nan],
            "rolling_mean_28": [5.0, 6.0, 7.0, 8.0],
        }
    )


def test_feature_columns_become_series_by_days_arrays():
    result = feature_forecasts(make_features(), ["a", "b"], ["d_5", "d_6"])
    np.testing.assert_array_equal(result["lag_28"], [[1.0, 2.0], [3.0, np.nan]])
    np.testing.assert_array_equal(result["rolling_mean_28"], [[5.0, 6.0], [7.0, 8.0]])


def test_rows_in_the_wrong_order_raise():
    with pytest.raises(ValueError, match="order"):
        feature_forecasts(make_features().iloc[::-1], ["a", "b"], ["d_5", "d_6"])


def test_report_shows_scores_coverage_and_missing_values():
    scores = {"mae": 1.0, "rmse": 2.0, "wape": 0.5, "mase": 1.25, "rmsse": 0.75}
    evaluation = Evaluation(
        metrics={"lag_28": scores}, on_sale_cells=100, scored_cells=90, cold_start_series=0
    )
    text = render_comparison(evaluation, {"lag_42": 3}, rows=120)
    assert "| lag_28 | 1.0000 | 2.0000 | 0.5000 | 1.2500 | 0.7500 |" in text
    assert "90 of 100" in text
    assert "| lag_42 | 3 |" in text
    assert "120" in text
