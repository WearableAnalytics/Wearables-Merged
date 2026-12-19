"""Cohorts and watch rules in PostgreSQL (`scheduler` schema). A rule version is never changed after it is written."""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from llm_worker.ports import RuleSource
from llm_worker.scheduler import repository as rules
from llm_worker.scheduler.rule import RuleSpec
from llm_worker.testing.contracts import RuleSourceContract

from .conftest import patient_id
from .test_rule_spec import EXAMPLE, spec

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


@pytest.fixture
def cohort(conn) -> int:
    return rules.create_cohort(conn, name="Ward 3", owner="dr-a", patient_ids=[patient_id(10), patient_id(14)])


def rule_spec(cohort_id: int, **changes) -> RuleSpec:
    return RuleSpec.model_validate(spec(cohort_id=cohort_id, **changes))


def test_a_cohort_keeps_its_patients(conn, cohort):
    assert rules.get_cohort(conn, cohort)["patient_ids"] == [patient_id(10), patient_id(14)]
    assert [c["cohort_id"] for c in rules.list_cohorts(conn)] == [cohort]


def test_a_new_rule_is_a_draft_at_version_one(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    rule = rules.get_rule(conn, rule_id)
    assert (rule["status"], rule["current_version"], rule["name"]) == ("draft", 1, EXAMPLE["name"])
    assert RuleSpec.model_validate(rule["spec"]) == rule_spec(cohort)


def test_a_change_is_a_new_version_and_the_old_one_stays(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    version = rules.add_version(conn, rule_id, rule_spec(cohort, name="renamed", window_nights=5), created_by="dr-b")

    rule = rules.get_rule(conn, rule_id)
    assert (version, rule["current_version"], rule["name"]) == (2, 2, "renamed")
    assert [v["version"] for v in rule["versions"]] == [1, 2]
    assert rules.get_version(conn, rule_id, 1) == rule_spec(cohort)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE scheduler.rule_versions SET created_by = 'x'", "DELETE FROM scheduler.rule_versions"],
)
def test_rule_versions_cannot_be_changed_or_deleted(conn, cohort, statement):
    rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute(statement)


def test_unknown_rule_and_cohort(conn):
    assert rules.get_rule(conn, 99) is None and rules.get_cohort(conn, 99) is None
    with pytest.raises(LookupError):
        rules.add_version(conn, 99, rule_spec(1), created_by="dr-a")
    assert rules.mute(conn, 99, None, by="dr-a") is False


def test_activation_is_recorded_and_only_valid_transitions_are_allowed(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    rules.set_status(conn, rule_id, "active", now=NOW, by="dr-a")
    assert rules.get_rule(conn, rule_id)["activated_at"] == NOW
    rules.set_status(conn, rule_id, "paused", now=NOW, by="dr-a")
    rules.set_status(conn, rule_id, "archived", now=NOW, by="dr-a")
    with pytest.raises(rules.InvalidTransition, match="archived -> active"):
        rules.set_status(conn, rule_id, "active", now=NOW, by="dr-a")


def test_status_changes_mutes_and_runs_are_recorded_with_who_and_when(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")
    until = NOW + timedelta(hours=8)

    rules.set_status(conn, rule_id, "active", now=NOW, by="dr-b")
    rules.mute(conn, rule_id, until, by="dr-c", now=NOW)
    rules.mute(conn, rule_id, None, by="dr-b", now=NOW)
    rules.record_event(conn, rule_id, "run_now", by="dr-a", now=NOW, detail={"task_id": 7})

    events = [(e["action"], e["actor"], e["detail"]) for e in rules.rule_events(conn, rule_id)]
    assert events == [
        ("active", "dr-b", {}),
        ("mute", "dr-c", {"until": until.isoformat()}),
        ("unmute", "dr-b", {}),
        ("run_now", "dr-a", {"task_id": 7}),
    ]
    assert {e["at"] for e in rules.rule_events(conn, rule_id)} == {NOW}


def test_a_refused_transition_is_not_recorded(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    with pytest.raises(rules.InvalidTransition):
        rules.set_status(conn, rule_id, "paused", now=NOW, by="dr-a")
    assert rules.rule_events(conn, rule_id) == []


@pytest.mark.parametrize(
    "statement", ["UPDATE scheduler.rule_events SET actor = 'x'", "DELETE FROM scheduler.rule_events"]
)
def test_rule_events_cannot_be_changed_or_deleted(conn, cohort, statement):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")
    rules.set_status(conn, rule_id, "active", now=NOW, by="dr-a")

    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute(statement)


def test_a_draft_cannot_be_paused(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    with pytest.raises(rules.InvalidTransition):
        rules.set_status(conn, rule_id, "paused", now=NOW, by="dr-a")


def test_list_rules_has_the_current_spec_and_the_next_slot(conn, cohort):
    rule_id = rules.create_rule(conn, rule_spec(cohort), owner="dr-a")
    rules.set_status(conn, rule_id, "active", now=NOW, by="dr-a")  # 10:00 Berlin; next slot 13:30

    [row] = rules.list_rules(conn, now=NOW)

    assert (row["rule_id"], row["status"], row["cohort_id"]) == (rule_id, "active", cohort)
    assert row["next_slot_at"] == datetime(2026, 12, 7, 12, 30, tzinfo=UTC)


def test_only_active_rules_have_a_next_slot(conn, cohort):
    rules.create_rule(conn, rule_spec(cohort), owner="dr-a")

    assert rules.list_rules(conn, now=NOW)[0]["next_slot_at"] is None


class PgRuleSourceBuilder:
    """Writes cohorts and rules through the repository, as the rules API does."""

    def __init__(self, pool):
        self.pool = pool
        self.source = rules.PgRuleSource(pool)

    def add_cohort(self, patient_ids):
        with self.pool.connection() as conn:
            return rules.create_cohort(conn, "Ward", "dr-a", patient_ids)

    def add_rule(self, spec, status="active"):
        with self.pool.connection() as conn:
            rule_id = rules.create_rule(conn, spec, "dr-a")
        if status != "draft":
            self.set_status(rule_id, status)
        return rule_id

    def add_version(self, rule_id, spec):
        with self.pool.connection() as conn:
            return rules.add_version(conn, rule_id, spec, "dr-a")

    def set_status(self, rule_id, status):
        with self.pool.connection() as conn:
            if status == "paused" and rules.get_rule(conn, rule_id)["status"] == "draft":
                rules.set_status(conn, rule_id, "active", now=NOW, by="dr-a")
            rules.set_status(conn, rule_id, status, now=NOW, by="dr-a")

    def mute(self, rule_id, until):
        with self.pool.connection() as conn:
            rules.mute(conn, rule_id, until, by="dr-a")


class TestPgRuleSource(RuleSourceContract):
    @pytest.fixture
    def builder(self, pool):
        return PgRuleSourceBuilder(pool)


def test_pg_rule_source_is_a_rule_source(pool):
    assert isinstance(rules.PgRuleSource(pool), RuleSource)
