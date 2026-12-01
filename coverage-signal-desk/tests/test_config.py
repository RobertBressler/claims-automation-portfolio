import copy

import pytest

from coverage_desk import config


def test_shipped_config_is_valid():
    cfg = config.load()
    assert cfg.cohort["target"] <= cfg.cohort["hard_max"] <= config.SCHEMA_HARD_MAX


@pytest.mark.parametrize("mutate, message", [
    (lambda r: r["jurisdictions"]["NB"].update(eligibility_window_days=5), "must exceed the filing grace"),
    (lambda r: r["jurisdictions"]["NB"]["lanes"].update(XX="welding"), "unknown trade"),
    (lambda r: r["cohort"].update(target=25, hard_max=25), "hard_max"),
    (lambda r: r["jurisdictions"]["EM"].update(freshness="GUESSED"), "freshness"),
])
def test_invalid_config_is_refused(mutate, message):
    raw = copy.deepcopy(config.load().raw)
    mutate(raw)
    with pytest.raises(config.ConfigError, match=message):
        config.validate(raw)
