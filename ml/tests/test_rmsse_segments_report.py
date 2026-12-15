import numpy as np

from stockpilot_ml.rmsse_segments_report import render_segment_report, window_forecasts


def world():
    base = np.arange(60)
    train = np.vstack([3 + base % 3, np.where(base % 4 == 0, 8, 0), np.zeros(60)])
    mask = np.ones(train.shape, dtype=bool)
    rng = np.random.default_rng(0)
    saved = {
        "lgbm_planned": rng.uniform(0, 5, (3, 10)),
        "lgbm_past_only": rng.uniform(0, 5, (3, 10)),
    }
    return train.astype(float), mask, saved


def test_the_hybrids_use_the_model_where_routed_and_the_fallback_elsewhere():
    train, mask, saved = world()
    f = window_forecasts(saved, train, mask)
    assert len(f) == 8
    np.testing.assert_array_equal(f["hybrid_a_planned"][0], saved["lgbm_planned"][0])
    np.testing.assert_array_equal(f["hybrid_a_planned"][1], f["moving_average_28"][1])
    np.testing.assert_array_equal(f["hybrid_b_past_only"][0], saved["lgbm_past_only"][0])
    np.testing.assert_array_equal(f["hybrid_b_past_only"][1], f["moving_average_14"][1])


def test_the_report_is_labelled_exploratory_and_shows_differences():
    means = {"all series": {"moving_average_28": 0.7, "lgbm_planned": 0.72}}
    text = render_segment_report(means, {"all series": 30490})
    assert "exploratory" in text and "cannot change" in text
    assert "| all series | 30490 | 0.7000 | 0.7200 |" in text
    assert "| all series | +0.0000 | +0.0200 |" in text
