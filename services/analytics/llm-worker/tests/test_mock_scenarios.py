"""The bundled mock scenarios: valid, one patient each, spread over the device profiles."""

from collections import Counter
from datetime import date

import pytest

from llm_worker.mock.devices import DEVICES
from llm_worker.mock.scenario import Scenario, bundled, latest_night


def test_bundled_scenarios_are_valid_and_unique():
    scenarios = bundled()

    assert len(scenarios) >= 14
    assert len({s.patient.id for s in scenarios}) == len(scenarios)
    assert len({s.patient.label for s in scenarios}) == len(scenarios)


def test_every_device_profile_is_used():
    assert set(Counter(s.device for s in bundled())) == set(DEVICES)


def test_latest_night():
    assert latest_night(bundled()) == date(2026, 3, 14)


@pytest.mark.parametrize(
    "change",
    [
        {"device": "fitbit"},
        {"baseline": {"rhr": 60, "glucose": 5}},
        {"nights": {"2026-03-14": {"spo2_mean": 93}}},
    ],
    ids=["unknown device", "unknown baseline metric", "unknown night metric"],
)
def test_invalid_scenarios_are_rejected(change):
    data = {
        "name": "x",
        "summary": "x",
        "patient": {"id": "00000000-0000-4000-8000-000000000001", "label": "P-001", "birth_year": 1960, "sex": "F"},
        "device": "garmin",
        "baseline": {"rhr": 60},
    }
    with pytest.raises(ValueError):
        Scenario.model_validate(data | change)


def test_scenarios_can_be_moved_to_end_on_another_night():
    from llm_worker.mock.scenario import shifted

    original = bundled()
    moved = shifted(original, end_night=date(2026, 12, 11))
    delta = date(2026, 12, 11) - latest_night(original)

    assert latest_night(moved) == date(2026, 12, 11)
    flu, flu_moved = original[0], moved[0]
    assert {d + delta: v for d, v in flu.nights.items()} == flu_moved.nights
    assert [e.day + delta for e in flu.exercise] == [e.day for e in flu_moved.exercise]
    assert [c.ts + delta if c.ts else None for c in flu.context] == [c.ts for c in flu_moved.context]
    assert shifted(original, end_night=latest_night(original)) == original
