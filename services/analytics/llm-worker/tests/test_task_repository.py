"""The task queue in PostgreSQL: one table for every kind of task, claimed with FOR UPDATE SKIP LOCKED."""

import threading
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from llm_worker.tasks import repository
from llm_worker.tasks.model import Notification, TaskOutcome, TaskRequest

from .conftest import chat_request, notifications, patient_id, queue_request, task_row

pytestmark = pytest.mark.integration

LEASE = 60


def one(conn, worker_id="w1", **kwargs):
    return repository.claim(conn, worker_id, LEASE, batch_size=lambda template: 1, **kwargs)


def test_claim_returns_nothing_when_the_queue_is_empty(conn):
    assert one(conn) == []


def test_enqueue_stores_the_request_and_its_priority(conn):
    task_id, created = repository.enqueue(conn, chat_request(), priority=10)

    row = task_row(conn, task_id)
    assert created
    assert (row["template"], row["trigger"], row["submitted_by"], row["priority"]) == (
        "patient_explain",
        "chat",
        "doctor",
        10,
    )
    assert row["params"] == {"patient_id": patient_id(1), "start": "2026-03-08", "end": "2026-03-14"}
    assert row["state"] == "pending"


def test_the_same_dedup_key_is_enqueued_only_once(conn):
    first, created = repository.enqueue(conn, queue_request(), priority=0)
    again, created_again = repository.enqueue(conn, queue_request(), priority=0)

    assert created and not created_again
    assert first == again


def test_chat_tasks_have_no_dedup_key_and_are_never_merged(conn):
    a, _ = repository.enqueue(conn, chat_request(), priority=10)
    b, _ = repository.enqueue(conn, chat_request(), priority=10)

    assert a != b


def test_higher_priority_is_claimed_first_even_if_it_arrived_later(conn):
    repository.enqueue(conn, chat_request(), priority=10)
    alert, _ = repository.enqueue(conn, queue_request(), priority=0)

    [run] = one(conn)

    assert run.task_id == alert and run.template == "alert_triage" and run.attempts == 1
    assert task_row(conn, alert)["state"] == "processing"


def test_a_batch_only_contains_tasks_of_the_same_template(conn):
    for night in ("2026-03-12", "2026-03-13"):
        repository.enqueue(conn, queue_request(night=night), priority=0)
    repository.enqueue(conn, chat_request(), priority=10)

    runs = repository.claim(conn, "w1", LEASE, batch_size=lambda template: 8)

    assert [r.template for r in runs] == ["alert_triage", "alert_triage"]


def test_batch_size_comes_from_the_template_of_the_first_task(conn):
    for night in ("2026-03-11", "2026-03-12", "2026-03-13"):
        repository.enqueue(conn, queue_request(night=night), priority=0)

    runs = repository.claim(conn, "w1", LEASE, batch_size=lambda template: 2 if template == "alert_triage" else 1)

    assert len(runs) == 2


def test_a_worker_can_be_limited_to_some_templates(conn):
    repository.enqueue(conn, queue_request(), priority=0)
    chat, _ = repository.enqueue(conn, chat_request(), priority=10)

    [run] = one(conn, templates=["patient_explain", "cohort_query"])

    assert run.task_id == chat


def test_two_workers_never_claim_the_same_task(pool):
    with pool.connection() as conn:
        for night in range(1, 21):
            repository.enqueue(conn, queue_request(night=f"2026-03-{night:02d}"), priority=0)

    claimed: list[int] = []
    lock = threading.Lock()

    def drain(worker_id: str) -> None:
        with pool.connection() as conn:
            while runs := repository.claim(conn, worker_id, LEASE, batch_size=lambda t: 3):
                with lock:
                    claimed.extend(r.task_id for r in runs)

    threads = [threading.Thread(target=drain, args=(f"w{i}",)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(claimed) == list(range(1, 21))


def test_an_expired_lease_can_be_claimed_by_someone_else(conn):
    task_id, _ = repository.enqueue(conn, chat_request(), priority=10)
    repository.claim(conn, "w1", -1, batch_size=lambda t: 1)  # lease already over

    [run] = one(conn, worker_id="w2")

    assert run.task_id == task_id and run.attempts == 2


def test_finish_writes_the_answer_and_result(conn):
    task_id, _ = repository.enqueue(conn, chat_request(), priority=10)
    [run] = one(conn)
    outcome = TaskOutcome(answer="Stable.", result={"nights": 7}, model="fake", spec_versions={"x": "x@1"})

    assert repository.finish(conn, run, "w1", outcome, notifications=[])

    row = task_row(conn, task_id)
    assert (row["state"], row["answer"], row["result"], row["model"]) == ("finished", "Stable.", {"nights": 7}, "fake")
    assert row["spec_versions"] == {"x": "x@1"} and row["finished_at"] is not None
    assert notifications(conn) == []


def test_finish_writes_the_notification_in_the_same_step(conn):
    task_id, _ = repository.enqueue(conn, queue_request(), priority=0)
    [run] = one(conn)
    notification = Notification(patient_id=patient_id(1), night_date="2026-03-14", verdict="notify", explanation="x")

    repository.finish(conn, run, "w1", TaskOutcome(answer="x"), notifications=[notification])

    [sent] = notifications(conn)
    assert (sent["task_id"], sent["patient_id"], sent["verdict"]) == (task_id, patient_id(1), "notify")


def test_a_worker_that_lost_its_lease_cannot_write_back(conn):
    task_id, _ = repository.enqueue(conn, queue_request(), priority=0)
    [run] = repository.claim(conn, "w1", -1, batch_size=lambda t: 1)
    one(conn, worker_id="w2")
    notification = Notification(patient_id=patient_id(1), night_date="2026-03-14", verdict="notify", explanation="x")

    assert not repository.finish(conn, run, "w1", TaskOutcome(answer="late"), notifications=[notification])
    assert task_row(conn, task_id)["state"] == "processing"
    assert notifications(conn) == []


def test_fail_puts_the_task_back_with_a_backoff(conn):
    task_id, _ = repository.enqueue(conn, chat_request(), priority=10)
    [run] = one(conn)

    state = repository.fail(conn, run, "w1", "model down", max_attempts=3, backoff_seconds=30)

    row = task_row(conn, task_id)
    assert state == "pending" and row["error"] == "model down"
    assert one(conn) == []  # not due yet


def test_fail_gives_up_after_the_last_attempt(conn):
    task_id, _ = repository.enqueue(conn, chat_request(), priority=10)
    [run] = one(conn)

    assert repository.fail(conn, run, "w1", "broken", max_attempts=1, backoff_seconds=0) == "failed"
    assert task_row(conn, task_id)["state"] == "failed"


def test_tasks_and_notifications_can_be_listed_newest_first(conn):
    a, _ = repository.enqueue(conn, chat_request(), priority=10)
    b, _ = repository.enqueue(conn, queue_request(), priority=0)

    assert [t["task_id"] for t in repository.list_tasks(conn)] == [b, a]
    assert [t["task_id"] for t in repository.list_tasks(conn, trigger="chat")] == [a]
    assert repository.get_task(conn, a)["template"] == "patient_explain"
    assert repository.get_task(conn, 999) is None
    assert repository.list_notifications(conn) == []


def schedule_request(rule_id: int = 1, slot: str = "2026-12-07T05:30:00+01:00", expires_at=None) -> TaskRequest:
    return TaskRequest(
        template="shift_review",
        params={"rule_id": rule_id, "version": 1, "slot_at": slot},
        prompt="Shift review",
        trigger="schedule",
        submitted_by="scheduler",
        dedup_key=f"rule:{rule_id}:v1:{slot}",
        supersede_key=f"rule:{rule_id}",
        expires_at=expires_at,
    )


def test_a_scheduled_task_stores_its_supersede_key_and_deadline(conn):
    deadline = datetime(2026, 12, 7, 13, 30, tzinfo=UTC)

    task_id, _ = repository.enqueue(conn, schedule_request(expires_at=deadline), priority=5)

    row = task_row(conn, task_id)
    assert (row["trigger"], row["supersede_key"], row["expires_at"]) == ("schedule", "rule:1", deadline)


@pytest.mark.parametrize("state", ["superseded", "expired"])
def test_superseded_and_expired_tasks_are_never_claimed(conn, state):
    task_id, _ = repository.enqueue(conn, schedule_request(), priority=5)
    conn.execute("UPDATE tasks.task_runs SET state = %s WHERE task_id = %s", (state, task_id))

    assert one(conn) == []


def test_a_task_past_its_deadline_is_expired_instead_of_claimed(conn):
    past = datetime.now(UTC) - timedelta(minutes=1)
    stale, _ = repository.enqueue(conn, schedule_request(slot="a", expires_at=past), priority=5)
    fresh, _ = repository.enqueue(
        conn, schedule_request(rule_id=2, slot="b", expires_at=past + timedelta(hours=2)), priority=5
    )

    [run] = one(conn)

    assert run.task_id == fresh
    row = task_row(conn, stale)
    assert row["state"] == "expired" and row["finished_at"] is not None


def test_a_task_can_notify_several_patients_but_each_only_once(conn):
    task_id, _ = repository.enqueue(conn, schedule_request(), priority=5)
    insert = """INSERT INTO tasks.notifications (task_id, patient_id, night_date, verdict, rule_id, slot_at, reasons)
                VALUES (%s, %s, '2026-12-06', 'deviates', 1, '2026-12-07T05:30:00+01:00', %s)"""

    conn.execute(insert, (task_id, patient_id(10), Jsonb([{"signal": "rhr", "nights": ["2026-12-05", "2026-12-06"]}])))
    conn.execute(insert, (task_id, patient_id(11), Jsonb([])))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insert, (task_id, patient_id(10), Jsonb([])))

    assert [n["patient_id"] for n in notifications(conn)] == [patient_id(10), patient_id(11)]
    assert notifications(conn)[0]["reasons"][0]["signal"] == "rhr"


def test_a_newer_task_supersedes_the_pending_ones_with_the_same_key(conn):
    older, _ = repository.enqueue(conn, schedule_request(slot="a"), priority=5)
    running, _ = repository.enqueue(conn, schedule_request(slot="b"), priority=5)
    conn.execute("UPDATE tasks.task_runs SET state = 'processing' WHERE task_id = %s", (running,))
    other_rule, _ = repository.enqueue(conn, schedule_request(rule_id=2, slot="a"), priority=5)
    newest, _ = repository.enqueue(conn, schedule_request(slot="c"), priority=5)

    assert repository.supersede_pending(conn, "rule:1", keep=newest) == 1

    assert task_row(conn, older)["state"] == "superseded"
    assert task_row(conn, older)["error"] == f"superseded by task {newest}"
    assert task_row(conn, running)["state"] == "processing"  # already running: left alone
    assert task_row(conn, other_rule)["state"] == "pending"
    assert task_row(conn, newest)["state"] == "pending"


def test_defer_puts_the_task_back_without_using_an_attempt(conn):
    task_id, _ = repository.enqueue(conn, chat_request(), priority=10)
    [run] = one(conn)

    assert repository.defer(conn, run, "w1", seconds=300)

    row = task_row(conn, task_id)
    assert (row["state"], row["attempts"], row["locked_by"]) == ("pending", 0, None)
    assert one(conn) == []  # not due for 5 minutes


def test_only_the_lease_holder_can_defer(conn):
    repository.enqueue(conn, chat_request(), priority=10)
    [run] = repository.claim(conn, "w1", -1, batch_size=lambda t: 1)
    one(conn, worker_id="w2")

    assert not repository.defer(conn, run, "w1", seconds=300)
