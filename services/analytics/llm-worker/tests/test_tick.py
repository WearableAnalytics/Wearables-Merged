"""The scheduler tick: for each active rule, submit a shift_review for the latest due slot. It only enqueues."""

import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest

from llm_worker.scheduler import repository as rules
from llm_worker.scheduler import tick as ticking
from llm_worker.scheduler.rule import RuleSpec
from llm_worker.tasks import repository as tasks
from llm_worker.tasks.catalog import TaskRejected

from .conftest import patient_id
from .test_rule_spec import spec

pytestmark = pytest.mark.integration

BERLIN = ZoneInfo("Europe/Berlin")
# far enough ahead that real-time expiry in claim() never interferes
ACTIVATED = datetime(2030, 12, 9, 10, 0, tzinfo=BERLIN)
SLOT_1330 = datetime(2030, 12, 9, 13, 30, tzinfo=BERLIN)
SLOT_2130 = datetime(2030, 12, 9, 21, 30, tzinfo=BERLIN)


def make_rule(conn, status: str = "active", at: datetime = ACTIVATED, **changes) -> int:
    cohort = rules.create_cohort(conn, "Ward 3", "dr-a", [patient_id(10)])
    rule_id = rules.create_rule(conn, RuleSpec.model_validate(spec(cohort_id=cohort, **changes)), "dr-a")
    if status != "draft":
        rules.set_status(conn, rule_id, "active", now=at, by="dr-a")
    if status not in ("draft", "active"):
        rules.set_status(conn, rule_id, status, now=at, by="dr-a")
    return rule_id


def reviews(conn) -> list[dict]:
    keys = ("task_id", "state", "params", "dedup_key", "supersede_key", "expires_at", "trigger", "priority")
    rows = conn.execute(
        f"SELECT {', '.join(keys)} FROM tasks.task_runs WHERE template = 'shift_review' ORDER BY task_id"
    ).fetchall()
    return [dict(zip(keys, r, strict=True)) for r in rows]


def slots(conn) -> list[tuple]:
    return conn.execute(
        "SELECT rule_id, version, slot_at, task_id FROM scheduler.rule_slots ORDER BY slot_at, rule_id"
    ).fetchall()


def test_a_due_slot_enqueues_one_scheduled_shift_review(conn):
    rule_id = make_rule(conn)

    result = ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

    [task] = reviews(conn)
    slot = SLOT_1330.astimezone(UTC).isoformat()
    assert result.locked and result.enqueued == [task["task_id"]]
    assert (task["trigger"], task["priority"], task["state"]) == ("schedule", 5, "pending")
    assert task["params"] == {"rule_id": rule_id, "version": 1, "slot_at": slot.replace("+00:00", "Z")}
    assert task["dedup_key"] == f"rule:{rule_id}:v1:{slot}"
    assert task["supersede_key"] == f"rule:{rule_id}"
    assert slots(conn) == [(rule_id, 1, SLOT_1330, task["task_id"])]


def test_the_tick_submits_through_the_catalog(conn, monkeypatch):
    make_rule(conn)

    def refuse(conn, request):
        raise TaskRejected("shift_review cannot be started from schedule")

    monkeypatch.setattr(ticking.service, "submit", refuse)
    result = ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

    assert (
        reviews(conn) == []
        and slots(conn) == []
        and list(result.failed.values()) == ["shift_review cannot be started from schedule"]
    )


def test_nothing_is_due_right_after_activation(conn):
    make_rule(conn)

    assert ticking.tick(conn, now=ACTIVATED + timedelta(minutes=5)).enqueued == []
    assert reviews(conn) == []


def test_ticking_twice_in_the_same_slot_enqueues_once(conn):
    make_rule(conn)
    now = SLOT_1330 + timedelta(seconds=10)

    ticking.tick(conn, now=now)
    second = ticking.tick(conn, now=now + timedelta(seconds=30))

    assert second.enqueued == [] and len(reviews(conn)) == 1


def test_only_the_tick_holding_the_advisory_lock_enqueues(conn, postgres_dsn):
    make_rule(conn)
    with psycopg.connect(postgres_dsn, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (ticking.LOCK_KEY,))

        result = ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

        other.execute("SELECT pg_advisory_unlock(%s)", (ticking.LOCK_KEY,))
    assert not result.locked and reviews(conn) == []


def test_a_new_slot_supersedes_the_pending_review_of_the_same_rule(conn):
    make_rule(conn)
    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

    result = ticking.tick(conn, now=SLOT_2130 + timedelta(seconds=10))

    old, new = reviews(conn)
    assert (old["state"], new["state"], result.superseded) == ("superseded", "pending", 1)


def test_a_review_already_processing_is_not_interrupted(conn):
    make_rule(conn)
    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))
    assert tasks.claim(conn, "w1", lease_seconds=300, batch_size=lambda _: 1)

    ticking.tick(conn, now=SLOT_2130 + timedelta(seconds=10))

    old, new = reviews(conn)
    assert (old["state"], new["state"]) == ("processing", "pending")


def test_other_rules_are_not_superseded(conn):
    make_rule(conn)
    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))
    make_rule(conn, at=SLOT_1330 + timedelta(minutes=1))

    ticking.tick(conn, now=SLOT_2130 + timedelta(seconds=10))

    assert [r["state"] for r in reviews(conn)] == ["superseded", "pending", "pending"]


def test_a_review_expires_at_the_next_slot(conn):
    make_rule(conn)

    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

    assert reviews(conn)[0]["expires_at"] == SLOT_2130


def test_after_downtime_only_the_latest_slot_is_enqueued(conn):
    make_rule(conn)

    ticking.tick(conn, now=SLOT_2130 + timedelta(hours=1))

    [task] = reviews(conn)
    assert task["params"]["slot_at"].startswith(SLOT_2130.astimezone(UTC).isoformat()[:19])


@pytest.mark.parametrize("status", ["draft", "paused", "archived"])
def test_rules_that_are_not_active_get_no_slot(conn, status):
    make_rule(conn, status=status)

    assert ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10)).enqueued == []


def test_a_paused_rule_resumed_later_does_not_catch_up(conn):
    rule_id = make_rule(conn, status="paused")
    rules.set_status(conn, rule_id, "active", now=SLOT_2130 - timedelta(hours=1), by="dr-a")

    ticking.tick(conn, now=SLOT_2130 + timedelta(seconds=10))

    [task] = reviews(conn)
    assert task["params"]["slot_at"].startswith(SLOT_2130.astimezone(UTC).isoformat()[:19])


def test_a_new_version_is_used_from_the_next_slot_and_enqueued_slots_stay(conn):
    rule_id = make_rule(conn)
    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))
    cohort = rules.get_rule(conn, rule_id)["cohort_id"]

    rules.add_version(conn, rule_id, RuleSpec.model_validate(spec(cohort_id=cohort, window_nights=5)), "dr-a")
    ticking.tick(conn, now=SLOT_1330 + timedelta(minutes=1))
    ticking.tick(conn, now=SLOT_2130 + timedelta(seconds=10))

    assert [v for _, v, _, _ in slots(conn)] == [1, 2]
    assert [r["params"]["version"] for r in reviews(conn)] == [1, 2]


def test_each_rule_slots_in_its_own_time_zone(conn):
    make_rule(conn, schedule={"timezone": "America/New_York", "shifts": ["06:00"], "lead_minutes": 30})
    ny_slot = datetime(2030, 12, 9, 5, 30, tzinfo=ZoneInfo("America/New_York"))  # activated 04:00 New York time

    ticking.tick(conn, now=ny_slot - timedelta(seconds=10))
    assert reviews(conn) == []
    ticking.tick(conn, now=ny_slot + timedelta(seconds=10))
    assert len(reviews(conn)) == 1


def test_a_failed_submit_writes_no_slot_and_does_not_stop_the_other_rules(conn, monkeypatch):
    broken, fine = make_rule(conn), make_rule(conn)
    submit = ticking.service.submit

    def flaky(conn, request):
        if request.params["rule_id"] == broken:
            raise psycopg.errors.CheckViolation("boom")
        return submit(conn, request)

    monkeypatch.setattr(ticking.service, "submit", flaky)
    result = ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))

    assert [r for r, *_ in slots(conn)] == [fine]
    assert result.failed == {broken: "boom"}
    monkeypatch.setattr(ticking.service, "submit", submit)
    assert ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=40)).enqueued  # retried on the next tick


def test_the_background_job_never_overlaps_and_coalesces_missed_runs():
    scheduler = ticking.build_scheduler(lambda: None, interval_seconds=30)

    [job] = scheduler.get_jobs()
    assert job.max_instances == 1 and job.coalesce is True and job.misfire_grace_time == 30
    assert job.trigger.interval == timedelta(seconds=30)


@pytest.mark.slow
def test_a_tick_over_a_thousand_rules_takes_under_a_second(conn):
    cohort = rules.create_cohort(conn, "Ward 3", "dr-a", [patient_id(10)])
    one = RuleSpec.model_validate(spec(cohort_id=cohort))
    for _ in range(1000):
        rules.set_status(conn, rules.create_rule(conn, one, "dr-a"), "active", now=ACTIVATED, by="dr-a")
    ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=10))  # all due: 1000 reviews

    started = time.perf_counter()
    result = ticking.tick(conn, now=SLOT_1330 + timedelta(seconds=40))  # steady state: nothing due
    elapsed = time.perf_counter() - started

    assert result.enqueued == [] and elapsed < 1.0
