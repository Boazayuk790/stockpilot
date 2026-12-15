import numpy as np
import pytest

try:
    from tests.test_model import HISTORY, ROUNDS, make_world
except ImportError:  # tests directory is not a package
    from test_model import HISTORY, ROUNDS, make_world

from stockpilot_ml.model import forecast_window
from stockpilot_ml.split import chronological_split


def run(configs=None):
    world = make_world()
    split = chronological_split(world[0])
    kwargs = {} if configs is None else {"configs": configs}
    return forecast_window(*world, split, history_days=HISTORY, num_rounds=ROUNDS, **kwargs)


def test_only_the_requested_config_is_trained():
    assert set(run(("past_only",))) == {"past_only"}


def test_single_config_matches_the_same_config_from_the_full_run():
    full, single = run(), run(("past_only",))
    np.testing.assert_array_equal(single["past_only"], full["past_only"])


def test_default_still_trains_all_three_configs():
    assert set(run()) == {"no_price", "past_only", "planned"}


def test_unknown_or_empty_config_raises():
    with pytest.raises(ValueError, match="config"):
        run(("typo",))
    with pytest.raises(ValueError, match="config"):
        run(())
