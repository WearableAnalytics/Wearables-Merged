"""The in-memory fakes of the ports satisfy the same contract tests as the PostgreSQL implementations."""

from datetime import UTC, date, datetime

import pytest
import yaml

from llm_worker.ports import PatientLookup, RuleSource
from llm_worker.testing.contracts import PatientLookupContract, RuleSourceContract
from llm_worker.testing.fakes import FixedClock, InMemoryPatientLookup, InMemoryRuleSource

from .test_rule_spec import EXAMPLE


class TestInMemoryRuleSource(RuleSourceContract):
    @pytest.fixture
    def builder(self):
        return InMemoryRuleSource()


class TestInMemoryPatientLookup(PatientLookupContract):
    @pytest.fixture
    def builder(self):
        return InMemoryPatientLookup()


def test_the_fakes_are_ports():
    assert isinstance(InMemoryRuleSource(), RuleSource)
    assert isinstance(InMemoryPatientLookup(), PatientLookup)


def test_rule_source_from_yaml(tmp_path):
    path = tmp_path / "rules.yaml"
    data = {
        "cohorts": {12: ["00000000-0000-4000-8000-000000000010"]},
        "rules": [{"rule_id": 3, "status": "active", "versions": [EXAMPLE]}],
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    source = InMemoryRuleSource.from_yaml(path)

    assert source.rule(3).status == "active" and source.rule(3).current_version == 1
    assert source.version(3, 1).name == EXAMPLE["name"]
    assert source.cohort_patients(12) == ["00000000-0000-4000-8000-000000000010"]


def test_fixed_clock():
    clock = FixedClock(datetime(2026, 12, 7, 5, 30, tzinfo=UTC))

    assert clock() == datetime(2026, 12, 7, 5, 30, tzinfo=UTC)
    clock.advance(minutes=30)
    assert clock() == datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def test_fixed_clock_needs_a_time_zone():
    with pytest.raises(ValueError, match="time zone"):
        FixedClock(datetime(2026, 12, 7))


def test_patient_lookup_fake_takes_nights_directly():
    lookup = InMemoryPatientLookup({"a": [date(2026, 3, 1), date(2026, 3, 3)]})

    assert lookup.last_night("a") == date(2026, 3, 3)
