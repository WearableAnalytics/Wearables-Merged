"""Every entry point (chat, scheduler tick, run now) queues tasks through `service.submit`, which checks them against
the catalog."""

import pytest
from pydantic import ValidationError

from llm_worker.tasks import service
from llm_worker.tasks.catalog import InvalidParams, TriggerNotAllowed, UnknownTemplate
from llm_worker.tasks.model import TaskRequest

from .conftest import chat_request, patient_id, task_row

pytestmark = pytest.mark.integration


def count(conn) -> int:
    return conn.execute("SELECT count(*) FROM tasks.task_runs").fetchone()[0]


def test_a_valid_request_is_queued_with_normalised_params(conn):
    request = chat_request(patient_id=patient_id(1).upper(), start="2026-03-08", end="2026-03-14")

    submitted = service.submit(conn, request)

    row = task_row(conn, submitted.task_id)
    assert submitted.created and (row["state"], row["priority"], row["trigger"]) == ("pending", 10, "chat")
    assert (
        row["params"] == submitted.params == {"patient_id": patient_id(1), "start": "2026-03-08", "end": "2026-03-14"}
    )


@pytest.mark.parametrize(
    ("request_", "error"),
    [
        (chat_request(template="cohort_query"), UnknownTemplate),
        (chat_request().model_copy(update={"trigger": "schedule"}), TriggerNotAllowed),
        (chat_request(patient_id=patient_id(1), start="2026-03-01", end="2026-03-15"), InvalidParams),
    ],
)
def test_rejected_requests_queue_nothing(conn, request_, error):
    with pytest.raises(error):
        service.submit(conn, request_)
    assert count(conn) == 0


def test_the_catalog_sets_the_priority(conn):
    request = TaskRequest(
        template="shift_review",
        params={"rule_id": 1, "version": 1, "slot_at": "2026-03-14T05:30:00+00:00"},
        prompt="Shift review",
        trigger="schedule",
        submitted_by="scheduler",
    )

    assert task_row(conn, service.submit(conn, request).task_id)["priority"] == 5


def test_a_dedup_key_queues_once(conn):
    request = chat_request().model_copy(update={"dedup_key": "same"})

    first, second = service.submit(conn, request), service.submit(conn, request)

    assert (first.created, second.created, second.task_id) == (True, False, first.task_id)


def test_a_task_has_only_the_chat_and_schedule_triggers():
    with pytest.raises(ValidationError):
        chat_request().model_validate({**chat_request().model_dump(), "trigger": "pipeline"})
