import numpy as np
import pytest

from stockpilot_ml.run_model import ModelWindow, load_forecasts, save_forecasts
from stockpilot_ml.split import Split


def test_forecasts_round_trip_exactly(tmp_path):
    forecasts = {"naive": np.array([[0.1, 2.0]]), "lgbm_x": np.array([[1 / 3, 0.0]])}
    window = ModelWindow(Split(["d_1"], ["d_2", "d_3"]), {}, 1, 1, 0.1, forecasts)
    path = tmp_path / "nested" / "window.npz"
    save_forecasts(window, path)
    loaded = load_forecasts(path)
    assert set(loaded) == set(forecasts)
    for name, values in forecasts.items():
        np.testing.assert_array_equal(loaded[name], values)


def test_saving_a_window_without_forecasts_raises(tmp_path):
    window = ModelWindow(Split(["d_1"], ["d_2"]), {}, 1, 1, 0.1)
    with pytest.raises(ValueError, match="forecasts"):
        save_forecasts(window, tmp_path / "window.npz")
