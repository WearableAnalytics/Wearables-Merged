"""shift_review: a rule's expectations for its cohort before a shift. No model; rules from an in-memory RuleSource,
data from the in-memory VitalsReader, time from a FixedClock."""

from datetime import UTC, datetime, timedelta

import pytest

from llm_worker.scheduler.rule import RuleSpec
from llm_worker.tasks.handlers.shift_review import ShiftReview
from llm_worker.tasks.output import ShiftReviewOutput
from llm_worker.testing.fakes import InMemoryRuleSource

from .worker_support import SLOT, deps, mock_patient, put, run_of

FLU = mock_patient("progressive_flu")  # Apple Watch, resting HR up
STABLE = mock_patient("stable_control")  # Polar, nothing happens
MISSING = mock_patient("missing_coverage")  # Apple Watch, SpO2 missing on 03-14
WHOOP = mock_patient("alcohol_documented")  # no steps
GARMIN = mock_patient("altitude_documented")  # no skin temperature


def spec(cohort_id: int = 1, **overrides) -> RuleSpec:
    data = {
        "kind": "watch_rule",
        "schema_version": 1,
        "name": "Resting HR up",
        "cohort_id": cohort_id,
        "window_nights": 3,
        "metrics": ["rhr", "spo2"],
        "expect": {"match": "any", "conditions": [{"signal": "rhr", "op": ">=", "z": 2.0}]},
        "schedule": {"timezone": "Europe/Berlin", "shifts": ["07:00"], "lead_minutes": 30},
        "cooldown_hours": 12,
    }
    return RuleSpec.model_validate(data | overrides)


def source(patients: list[str], rule: RuleSpec | None = None, status: str = "active") -> InMemoryRuleSource:
    rules = InMemoryRuleSource()
    cohort = rules.add_cohort(patients)
    rules.add_rule(rule or spec(cohort), status=status)
    return rules


def review(rules, trigger: str = "schedule", now: datetime = SLOT, pool=None, rule_id: int = 1, version: int = 1):
    params = {"rule_id": rule_id, "version": version, "slot_at": SLOT.isoformat()}
    [outcome] = ShiftReview(deps(pool, rules=rules, now=now)).run([run_of(7, "shift_review", params, trigger)])
    return outcome


def output(outcome) -> ShiftReviewOutput:
    return ShiftReviewOutput.model_validate(outcome.result)


def test_a_deviating_patient_is_reported_and_notified():
    outcome = review(source([FLU, STABLE]))

    out = output(outcome)
    assert out.counts == {"deviates": 1, "as_expected": 1, "no_data": 0, "not_evaluable": 0}
    assert [p.patient_id for p in out.patients] == [FLU, STABLE]  # most urgent first
    [n] = outcome.notifications
    assert (n.patient_id, n.verdict, n.rule_id, n.slot_at) == (FLU, "deviates", 1, SLOT)
    assert n.night_date == "2026-03-14" and n.reasons and "Resting heart rate" in n.explanation
    assert out.patients[0].notified is True
    assert (out.as_of.isoformat(), out.stale) == ("2026-03-14", False)
    assert "Resting HR up" in outcome.answer


def test_missing_and_not_offered_metrics_get_their_own_verdicts_and_never_notify():
    rule = spec(
        metrics=["spo2", "steps", "skin_temp_delta"],
        expect={
            "match": "any",
            "conditions": [
                {"signal": "spo2", "op": "<=", "value": 90.0},
                {"signal": "steps", "op": "<=", "z": -3.0},
                {"signal": "skin_temp_delta", "op": ">=", "value": 2.0},
            ],
        },
    )
    rule_no_temp = spec(
        metrics=["steps", "skin_temp_delta"],
        expect={"match": "any", "conditions": [{"signal": "skin_temp_delta", "op": ">=", "value": 2.0}]},
    )

    mixed = output(review(source([MISSING, STABLE], rule)))
    garmin = review(source([GARMIN], rule_no_temp))

    verdicts = {p.patient_id: p.verdict for p in mixed.patients}
    assert verdicts[MISSING] == "no_data"
    assert output(garmin).patients[0].verdict == "not_evaluable"
    assert output(garmin).counts["not_evaluable"] == 1
    assert garmin.notifications == []
    missing = next(p for p in mixed.patients if p.patient_id == MISSING)
    assert missing.missing == {"spo2": [SLOT.date() - timedelta(days=1)]}


def test_a_review_run_from_chat_reports_but_does_not_notify():
    outcome = review(source([FLU]), trigger="chat")

    assert outcome.notifications == []
    assert output(outcome).patients[0].not_notified == "chat"


@pytest.mark.parametrize("status", ["paused", "archived", "draft"])
def test_a_rule_that_is_not_active_does_not_notify(status):
    outcome = review(source([FLU], status=status))

    assert outcome.notifications == []
    assert output(outcome).patients[0].not_notified == f"rule_{status}"


def test_a_muted_rule_does_not_notify_until_the_mute_ends():
    rules = source([FLU])
    rules.mute(1, SLOT + timedelta(hours=1))

    assert review(rules).notifications == []
    assert output(review(rules)).patients[0].not_notified == "muted"
    assert len(review(rules, now=SLOT + timedelta(hours=2)).notifications) == 1


def test_a_rule_with_notifications_off_does_not_notify():
    outcome = review(source([FLU], spec(outputs={"report": True, "chart": True, "notify": False})))

    assert outcome.notifications == []
    assert output(outcome).patients[0].not_notified == "notify_off"


@pytest.mark.integration
def test_a_patient_notified_within_the_cooldown_is_not_notified_again(pool, conn):
    earlier = put(conn, "shift_review", trigger="schedule")

    def notified(hours_ago: float) -> None:
        conn.execute("TRUNCATE tasks.notifications")
        conn.execute(
            "INSERT INTO tasks.notifications (task_id, patient_id, night_date, verdict, rule_id, slot_at, created_at)"
            " VALUES (%s, %s, '2026-03-13', 'deviates', 1, %s, %s)",
            (earlier, FLU, SLOT - timedelta(hours=8), SLOT - timedelta(hours=hours_ago)),
        )

    notified(hours_ago=8)
    recent = review(source([FLU]), pool=pool)
    notified(hours_ago=13)
    old = review(source([FLU]), pool=pool)

    assert recent.notifications == [] and output(recent).patients[0].not_notified == "cooldown"
    assert len(old.notifications) == 1


def test_before_the_slot_a_review_waits_for_the_night_before_the_shift():
    late_slot = datetime(2026, 3, 16, 5, 30, tzinfo=UTC)  # needs the night of 03-15; the data ends on 03-14
    rules = source([FLU])
    params = {"rule_id": 1, "version": 1, "slot_at": late_slot.isoformat()}

    def at(now):
        return ShiftReview(deps(rules=rules, now=now)).run([run_of(7, "shift_review", params, "schedule")])[0]

    waiting = at(late_slot - timedelta(minutes=30))
    reported = at(late_slot)

    assert waiting.retry_after_seconds and waiting.result == {}
    out = output(reported)
    assert out.stale is True and out.as_of.isoformat() == "2026-03-14" and out.data_as_of.isoformat() == "2026-03-14"
    assert "latest" in reported.answer.lower()


def test_a_review_on_old_data_reports_but_never_notifies():
    late_slot = datetime(2026, 3, 16, 5, 30, tzinfo=UTC)  # needs the night of 03-15; the data ends on 03-14
    params = {"rule_id": 1, "version": 1, "slot_at": late_slot.isoformat()}

    [outcome] = ShiftReview(deps(rules=source([FLU]), now=late_slot)).run(
        [run_of(7, "shift_review", params, "schedule")]
    )

    out = output(outcome)
    assert out.stale is True and out.counts["deviates"] == 1
    assert outcome.notifications == []
    assert (out.patients[0].notified, out.patients[0].not_notified) == (False, "stale_data")


def test_a_patient_is_notified_once_per_night_even_after_the_cooldown(pool, conn):
    earlier = put(conn, "shift_review", trigger="schedule")
    conn.execute(
        "INSERT INTO tasks.notifications (task_id, patient_id, night_date, verdict, rule_id, slot_at, created_at)"
        " VALUES (%s, %s, '2026-03-14', 'deviates', 1, %s, %s)",
        (earlier, FLU, SLOT - timedelta(hours=16), SLOT - timedelta(hours=16)),
    )

    outcome = review(source([FLU]), pool=pool)

    assert outcome.notifications == []
    assert output(outcome).patients[0].not_notified == "already_notified"


def test_an_unknown_rule_or_version_fails_for_good():
    rules = source([FLU])

    for rule_id, version in [(9, 1), (1, 2)]:
        outcome = review(rules, rule_id=rule_id, version=version)
        assert outcome.error and outcome.final


def test_invalid_params_fail_for_good():
    [outcome] = ShiftReview(deps(rules=source([FLU]))).run([run_of(7, "shift_review", {"rule_id": 1}, "schedule")])

    assert outcome.error and outcome.final


def test_a_rule_without_expectations_is_a_report_without_verdicts():
    outcome = review(source([FLU, WHOOP], spec(expect=None)))

    out = output(outcome)
    assert [p.verdict for p in out.patients] == [None, None]
    assert outcome.notifications == []
    assert {m.metric for m in out.patients[0].metrics} == {"rhr", "spo2"}
