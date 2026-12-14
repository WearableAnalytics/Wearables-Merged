"""The worker loop: claim -> handler of the template -> finish / fail / defer -> notify after the commit.

Handlers are stubs here; the templates have their own tests."""

import logging
import threading

import pytest
from psycopg_pool import ConnectionPool

from llm_worker.notify import LogNotifier
from llm_worker.tasks import repository
from llm_worker.tasks.model import TaskOutcome

from .conftest import notifications, patient_id, task_row
from .worker_support import StubHandler, deviation, drain, make_worker, put

pytestmark = pytest.mark.integration


def test_a_task_is_run_by_the_handler_of_its_template_and_finished(pool, conn):
    explain = StubHandler("patient_explain", lambda run: TaskOutcome(answer="fine", result={"kind": "x"}, model="m"))
    worker, _ = make_worker(pool, explain, StubHandler("shift_review"))
    task_id = put(conn)

    assert worker.run_once() is True
    row = task_row(conn, task_id)
    assert (row["state"], row["answer"], row["result"], row["model"]) == ("finished", "fine", {"kind": "x"}, "m")
    assert explain.batches == [[task_id]]
    assert worker.run_once() is False


def test_the_most_urgent_template_runs_first(pool, conn):
    review, explain = StubHandler("shift_review"), StubHandler("patient_explain")
    worker, _ = make_worker(pool, review, explain)
    first = put(conn, "patient_explain")
    second = put(conn, "shift_review", trigger="schedule")

    drain(worker)

    assert review.batches == [[second]] and explain.batches == [[first]]  # shift_review has the lower priority


def test_a_template_without_a_handler_fails_at_once(pool, conn):
    worker, _ = make_worker(pool, StubHandler("patient_explain"))
    task_id = put(conn, "drop_tables")

    drain(worker)

    row = task_row(conn, task_id)
    assert row["state"] == "failed" and row["attempts"] == 1
    assert "no handler" in row["error"]


def test_a_handler_exception_fails_the_whole_batch_and_it_is_retried(pool, conn):
    calls = []

    def flaky(run):
        calls.append(run.task_id)
        if len(calls) == 1:
            raise ConnectionError("model is down")
        return TaskOutcome(answer="ok")

    worker, _ = make_worker(pool, StubHandler("patient_explain", flaky))
    task_id = put(conn)

    worker.run_once()
    row = task_row(conn, task_id)
    assert (row["state"], row["attempts"]) == ("pending", 1)
    assert "ConnectionError: model is down" in row["error"]

    worker.run_once()
    assert task_row(conn, task_id)["state"] == "finished"


def test_an_error_outcome_is_retried_until_max_attempts(pool, conn):
    worker, _ = make_worker(pool, StubHandler("patient_explain", lambda run: TaskOutcome.failed("bad answer")))
    task_id = put(conn)

    assert drain(worker) == 3
    row = task_row(conn, task_id)
    assert (row["state"], row["attempts"], row["error"]) == ("failed", 3, "bad answer")


def test_a_final_error_is_not_retried(pool, conn):
    final = StubHandler("shift_review", lambda run: TaskOutcome.failed("unknown rule 9", final=True))
    worker, _ = make_worker(pool, final)
    task_id = put(conn, "shift_review", trigger="schedule")

    assert drain(worker) == 1
    assert (task_row(conn, task_id)["state"], task_row(conn, task_id)["attempts"]) == ("failed", 1)


def test_retry_after_puts_the_task_back_without_using_an_attempt(pool, conn):
    worker, _ = make_worker(pool, StubHandler("shift_review", lambda run: TaskOutcome(retry_after_seconds=300)))
    task_id = put(conn, "shift_review", trigger="schedule")

    assert worker.run_once() is True
    row = task_row(conn, task_id)
    assert (row["state"], row["attempts"]) == ("pending", 0)
    assert worker.run_once() is False  # not due before run_after


def test_a_wrong_number_of_outcomes_fails_the_batch(pool, conn):
    class Broken(StubHandler):
        def run(self, runs):
            return []

    worker, _ = make_worker(pool, Broken("patient_explain"))
    task_id = put(conn)

    worker.run_once()
    row = task_row(conn, task_id)
    assert row["state"] == "pending" and "0 outcomes for 1 tasks" in row["error"]


def test_a_lost_lease_writes_nothing(pool, conn):
    def steal(run):
        conn.execute("UPDATE tasks.task_runs SET locked_by = 'someone-else' WHERE task_id = %s", (run.task_id,))
        return TaskOutcome(answer="late", notifications=[deviation()])

    worker, notifier = make_worker(pool, StubHandler("shift_review", steal))
    task_id = put(conn, "shift_review", trigger="schedule")

    worker.run_once()

    assert task_row(conn, task_id)["answer"] is None
    assert notifications(conn) == [] and notifier.sent == []


def test_the_worker_holds_no_connection_while_the_handler_runs(pool, postgres_dsn):
    with pool.connection() as conn:
        task_id = put(conn)
    seen = []

    with ConnectionPool(postgres_dsn, min_size=1, max_size=1, kwargs={"autocommit": True}) as single:

        def uses_the_pool(run):
            with single.connection(timeout=2) as c:  # PoolTimeout if the worker still held the only connection
                seen.append(c.execute("SELECT 1").fetchone()[0])
            return TaskOutcome(answer="ok")

        worker, _ = make_worker(single, StubHandler("patient_explain", uses_the_pool))
        worker.run_once()

    assert seen == [1]
    with pool.connection() as conn:
        assert task_row(conn, task_id)["state"] == "finished"


# --- notifications: only a scheduled shift_review may notify, and only after the commit


def test_a_scheduled_shift_review_writes_and_sends_its_notifications_after_the_commit(pool, conn):
    worker, notifier = make_worker(
        pool, StubHandler("shift_review", lambda run: TaskOutcome(answer="r", notifications=[deviation()]))
    )
    task_id = put(conn, "shift_review", trigger="schedule")

    worker.run_once()

    [row] = notifications(conn)
    assert (row["task_id"], row["patient_id"], row["verdict"]) == (task_id, patient_id(1), "deviates")
    assert notifier.sent == [(task_id, patient_id(1), "deviates", "finished")]


def test_a_shift_review_run_from_chat_never_notifies(pool, conn):
    worker, notifier = make_worker(
        pool, StubHandler("shift_review", lambda run: TaskOutcome(answer="r", notifications=[deviation()]))
    )
    task_id = put(conn, "shift_review", trigger="chat")

    worker.run_once()

    assert task_row(conn, task_id)["state"] == "finished"
    assert notifications(conn) == [] and notifier.sent == []


def test_patient_explain_never_notifies(pool, conn):
    worker, notifier = make_worker(
        pool, StubHandler("patient_explain", lambda run: TaskOutcome(answer="a", notifications=[deviation()]))
    )
    put(conn)

    worker.run_once()

    assert notifications(conn) == [] and notifier.sent == []


def test_nothing_is_sent_when_the_commit_fails(pool, conn, monkeypatch):
    def broken_finish(*args, **kwargs):
        raise RuntimeError("connection lost during commit")

    monkeypatch.setattr(repository, "finish", broken_finish)
    worker, notifier = make_worker(
        pool, StubHandler("shift_review", lambda run: TaskOutcome(answer="r", notifications=[deviation()]))
    )
    put(conn, "shift_review", trigger="schedule")

    with pytest.raises(RuntimeError):
        worker.run_once()

    assert notifier.sent == []


def test_run_stops_when_told(pool):
    worker, _ = make_worker(pool, StubHandler("patient_explain"), poll_interval_seconds=0.01)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    stop.set()
    thread.join(timeout=5)

    assert not thread.is_alive()


def test_the_log_notifier_does_not_fail(caplog):
    caplog.set_level(logging.INFO)
    run = repository.TaskRun(1, "shift_review", {}, "p", "schedule", "t", 1)

    LogNotifier().notify(run, deviation())

    assert "deviates" in caplog.text
