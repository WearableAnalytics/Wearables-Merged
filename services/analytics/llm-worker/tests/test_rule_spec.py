"""A watch rule is what a clinician configures: which patients, what is expected each shift, when to look."""

import copy
import json

import pytest
from pydantic import ValidationError

from llm_worker.scheduler.rule import SCHEMA_PATH, RuleSpec, describe_condition

EXAMPLE = {
    "kind": "watch_rule",
    "schema_version": 1,
    "name": "Ward 3 - post-op vitals",
    "cohort_id": 12,
    "window_nights": 3,
    "metrics": ["rhr", "hrv_sdnn", "resp_rate", "steps"],
    "expect": {
        "match": "any",
        "conditions": [
            {"signal": "rhr", "op": ">=", "z": 2.0, "persistence_nights": 2},
            {"signal": "resp_rate", "op": ">=", "value": 20, "persistence_nights": 1},
        ],
        "min_coverage": 0.6,
    },
    "outputs": {"report": True, "chart": True, "notify": True},
    "schedule": {"timezone": "Europe/Berlin", "shifts": ["06:00", "14:00", "22:00"], "lead_minutes": 30},
    "cooldown_hours": 12,
}


def spec(**changes) -> dict:
    data = copy.deepcopy(EXAMPLE)
    data.update(changes)
    return data


def condition(**changes) -> dict:
    return {"signal": "rhr", "op": ">=", "z": 2.0, "persistence_nights": 1} | changes


def with_conditions(*conditions) -> dict:
    return spec(expect={"match": "any", "conditions": list(conditions)})


def rejected(data: dict) -> str:
    with pytest.raises(ValidationError) as exc:
        RuleSpec.model_validate(data)
    return str(exc.value)


def test_the_documented_example_is_valid():
    rule = RuleSpec.model_validate(EXAMPLE)

    assert rule.cohort_id == 12
    assert [c.signal for c in rule.expect.conditions] == ["rhr", "resp_rate"]
    assert rule.outputs.notify


def test_the_committed_json_schema_matches_the_model():
    committed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    assert committed == RuleSpec.model_json_schema(), "regenerate with: python -m llm_worker.scheduler.rule"


@pytest.mark.parametrize(
    "data",
    [
        spec(metrics=["rhr", "blood_pressure"]),
        with_conditions(condition(signal="glucose")),
        with_conditions(condition(op="==")),
        spec(colour="red"),
        spec(kind="something_else"),
        spec(schema_version=2),
    ],
    ids=["unknown metric", "unknown signal", "unknown op", "unknown field", "wrong kind", "unknown version"],
)
def test_unknown_names_are_rejected(data):
    rejected(data)


def test_a_condition_needs_exactly_one_of_z_and_value():
    both = condition(value=80)
    neither = {k: v for k, v in condition().items() if k != "z"}

    assert "exactly one of z and value" in rejected(with_conditions(both))
    assert "exactly one of z and value" in rejected(with_conditions(neither))


def test_an_absolute_value_condition_is_valid():
    rule = RuleSpec.model_validate(with_conditions({"signal": "resp_rate", "op": ">=", "value": 20}))

    [c] = rule.expect.conditions
    assert (c.value, c.z, c.persistence_nights) == (20, None, 1)


def test_at_most_five_conditions():
    rejected(with_conditions(*[condition() for _ in range(6)]))


@pytest.mark.parametrize("nights", [0, 15])
def test_window_is_one_to_fourteen_nights(nights):
    rejected(spec(window_nights=nights))


def test_persistence_cannot_be_longer_than_the_window():
    data = spec(window_nights=2)
    data["expect"]["conditions"][0]["persistence_nights"] = 3

    assert "persistence_nights" in rejected(data)


@pytest.mark.parametrize("shift", ["6:00", "24:00", "06:60", "morning", ""])
def test_shift_times_are_hh_mm(shift):
    rejected(spec(schedule={"timezone": "Europe/Berlin", "shifts": [shift]}))


def test_the_timezone_must_exist():
    assert "timezone" in rejected(spec(schedule={"timezone": "Europe/Atlantis", "shifts": ["06:00"]}))


@pytest.mark.parametrize("minutes", [-1, 181])
def test_lead_is_zero_to_three_hours(minutes):
    rejected(spec(schedule={"timezone": "Europe/Berlin", "shifts": ["06:00"], "lead_minutes": minutes}))


def test_at_least_one_shift():
    rejected(spec(schedule={"timezone": "Europe/Berlin", "shifts": []}))


def test_a_rule_without_structured_expectations_never_notifies():
    rule = RuleSpec.model_validate(spec(expect=None))

    assert rule.expect is None
    assert rule.outputs.notify is False


def test_a_rule_with_expectations_keeps_its_notify_choice():
    assert (
        RuleSpec.model_validate(spec(outputs={"report": True, "chart": True, "notify": False})).outputs.notify is False
    )


def test_a_semantic_part_is_not_supported_yet():
    # only structured SQL conditions decide; LLM annotations of a review come later as their own template
    assert "semantic" in rejected(spec(semantic={"filter": "unexplained by medication", "explain": True}))


def test_shifts_are_sorted_and_deduplicated():
    rule = RuleSpec.model_validate(spec(schedule={"timezone": "Europe/Berlin", "shifts": ["22:00", "06:00", "22:00"]}))

    assert rule.schedule.shifts == ["06:00", "22:00"]


def test_defaults():
    rule = RuleSpec.model_validate(
        {
            "kind": "watch_rule",
            "schema_version": 1,
            "name": "minimal",
            "cohort_id": 1,
            "metrics": ["rhr"],
            "expect": {"conditions": [{"signal": "rhr", "op": ">=", "z": 2}]},
            "schedule": {"timezone": "Europe/Berlin", "shifts": ["06:00"]},
        }
    )

    assert (rule.window_nights, rule.cooldown_hours, rule.schedule.lead_minutes) == (3, 12, 30)
    assert (rule.expect.match, rule.expect.min_coverage) == ("any", 0.6)
    assert rule.outputs.notify


@pytest.mark.parametrize("old", ["spo2_mean", "wrist_temp_delta"])
def test_the_v1_signal_names_are_gone(old):
    with pytest.raises(ValidationError):
        RuleSpec.model_validate(spec(metrics=[old]))


def test_v2_metrics_are_accepted():
    rule = RuleSpec.model_validate(spec(metrics=["spo2", "skin_temp_delta", "hrv_rmssd"]))

    assert rule.metrics == ["spo2", "skin_temp_delta", "hrv_rmssd"]


def test_conditions_are_described_with_the_catalog_labels():
    rule = RuleSpec.model_validate(with_conditions({"signal": "spo2", "op": "<=", "value": 92}))

    assert describe_condition(rule.expect.conditions[0]) == "SpO2 at most 92 on 1 consecutive night"
