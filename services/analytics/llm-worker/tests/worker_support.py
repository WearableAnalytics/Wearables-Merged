"""Helpers for the tests of the running side: tasks are put into the queue with the contract's repository, never
through the submitting side's code, so these tests do not depend on it."""

import functools
from collections.abc import Callable
from datetime import UTC, datetime

from psycopg import Connection
from psycopg_pool import ConnectionPool

from llm_worker.context import InMemoryContextReader
from llm_worker.mock.scenario import bundled
from llm_worker.settings import Settings
from llm_worker.tasks import catalog, repository
from llm_worker.tasks.model import Notification, TaskOutcome, TaskRequest, TaskRun
from llm_worker.tasks.registry import Deps
from llm_worker.testing.fakes import FixedClock, InMemoryRuleSource, InMemoryVitalsReader
from llm_worker.worker import Worker

from .conftest import patient_id, task_row

SLOT = datetime(2026, 3, 15, 5, 30, tzinfo=UTC)  # 06:30 Berlin: the early shift of 2026-03-15


def put(
    conn: Connection,
    template: str = "patient_explain",
    trigger: str = "chat",
    params: dict | None = None,
    prompt: str = "How was the last week?",
    **request,
) -> int:
    """Queue a task the way the submitting side would after checking it (priority from the catalog)."""
    if params is None:
        params = (
            {"patient_id": patient_id(1), "start": "2026-03-08", "end": "2026-03-14"}
            if template == "patient_explain"
            else {"rule_id": 1, "version": 1, "slot_at": SLOT.isoformat()}
        )
    spec = catalog.CATALOG.get(template)
    task = TaskRequest(template=template, params=params, prompt=prompt, trigger=trigger, submitted_by="test", **request)
    task_id, _ = repository.enqueue(conn, task, priority=spec.priority if spec else 50)
    return task_id


class StubHandler:
    """A handler whose outcomes the test decides: `answer(run) -> TaskOutcome`."""

    def __init__(self, template: str, answer: Callable[[TaskRun], TaskOutcome] | None = None):
        self.spec = catalog.get(template)
        self.answer = answer or (lambda run: TaskOutcome(answer=f"done {run.task_id}"))
        self.batches: list[list[int]] = []

    def run(self, runs: list[TaskRun]) -> list[TaskOutcome]:
        self.batches.append([r.task_id for r in runs])
        return [self.answer(r) for r in runs]


class RecordingNotifier:
    """Records each notification with the task's state as another connection sees it at that moment."""

    def __init__(self, pool: ConnectionPool):
        self.pool, self.sent = pool, []

    def notify(self, run: TaskRun, notification: Notification) -> None:
        with self.pool.connection() as conn:
            state = task_row(conn, run.task_id)["state"]
        self.sent.append((run.task_id, notification.patient_id, notification.verdict, state))


def make_worker(pool: ConnectionPool, *handlers, **settings) -> tuple[Worker, RecordingNotifier]:
    s = Settings(**({"id": "worker-test", "backoff_seconds": 0, "max_attempts": 3} | settings))
    notifier = RecordingNotifier(pool)
    return Worker(pool, {h.spec.name: h for h in handlers}, notifier, s), notifier


def drain(worker: Worker, limit: int = 20) -> int:
    n = 0
    while n < limit and worker.run_once():
        n += 1
    return n


def deviation(patient: str = patient_id(1), rule_id: int = 1) -> Notification:
    return Notification(patient_id=patient, night_date="2026-03-14", verdict="deviates", rule_id=rule_id, slot_at=SLOT)


# --- the data the handlers read, without a database


@functools.cache
def mock_vitals() -> InMemoryVitalsReader:
    reader = InMemoryVitalsReader()
    reader.load(bundled(), days=31, series_days=14)
    return reader


def mock_patient(scenario: str) -> str:
    return next(s.patient.id for s in bundled() if s.name == scenario)


def deps(pool: ConnectionPool | None = None, rules=None, now: datetime = SLOT, **kw) -> Deps:
    return Deps(
        vitals=kw.pop("vitals", mock_vitals()),
        context=kw.pop("context", InMemoryContextReader(bundled())),
        rules=rules if rules is not None else InMemoryRuleSource(),
        pool=pool,
        clock=FixedClock(now),
        **kw,
    )


def run_of(task_id: int, template: str, params: dict, trigger: str, prompt: str = "p", attempts: int = 1) -> TaskRun:
    return TaskRun(task_id, template, params, prompt, trigger, "test", attempts)
