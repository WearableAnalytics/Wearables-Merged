"""The chat API (web app): the response shapes the pages are built against, and what a submission queues."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled
from llm_worker.patients import PatientOut
from llm_worker.tasks.views import TaskDetail, TaskSummary
from llm_worker.testing.fakes import FixedClock, InMemoryPatientLookup
from llm_worker.vitals.pg import PgVitalsReader
from llm_worker.web.app import ChatOut, StatusOut, create_app

from .conftest import patient_id, task_row

pytestmark = pytest.mark.integration

NOW = datetime(2026, 3, 15, 7, 0, tzinfo=UTC)
P = bundled()[0].patient.id


@pytest.fixture
def client(pool, tmp_path):
    with pool.connection() as conn:
        load_mock(conn, bundled(), batch_id="web", days=20, series_days=0)
    return TestClient(create_app(pool, PgVitalsReader(pool), clock=FixedClock(NOW)))


def chat(client, **body):
    return client.post("/api/chat", json={"text": "How were the nights?", "submitted_by": "doctor"} | body)


def test_status(client):
    status = StatusOut.model_validate(client.get("/api/status").json())

    assert status.today.isoformat() == "2026-03-15"
    assert status.templates == ["patient_explain", "shift_review"]
    assert {"signal": "spo2", "label": "SpO2", "unit": "%"} in [s.model_dump() for s in status.signals]


def test_patients(client):
    patients = [PatientOut.model_validate(p) for p in client.get("/api/patients").json()]

    assert len(patients) == len(bundled()) and all(p.display_name and p.last_night for p in patients)


def test_chat_queues_a_pending_patient_explain(client, pool):
    response = chat(client, patient_id=P)

    assert response.status_code == 201
    out = ChatOut.model_validate(response.json())
    assert out.template == "patient_explain" and out.notice is None
    assert out.params == {"patient_id": P, "start": "2026-03-08", "end": "2026-03-14"}
    with pool.connection() as conn:
        assert task_row(conn, out.task_id)["state"] == "pending"


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"patient_id": patient_id(999)}, "no data"),
        ({"patient_id": P, "start": "2026-03-20"}, "2026-03-14"),
        ({"patient_id": P, "start": "2026-02-28", "end": "2026-03-14"}, "at most 14"),
        ({}, "select a patient"),
        ({"patient_id": P, "text": "watch cohort 3 every shift"}, "scheduler page"),
    ],
)
def test_chat_errors_are_400_with_a_detail(client, body, detail):
    response = chat(client, **body)

    assert response.status_code == 400 and detail in response.json()["detail"]


def test_unknown_patient_with_a_fake_lookup(pool, tmp_path):
    app = create_app(pool, PgVitalsReader(pool), clock=FixedClock(NOW), lookup=InMemoryPatientLookup())

    assert (
        TestClient(app).post("/api/chat", json={"text": "q", "patient_id": P, "submitted_by": "d"}).status_code == 400
    )


def test_tasks_list_filter_and_detail(client):
    task_id = chat(client, patient_id=P).json()["task_id"]

    listed = [TaskSummary.model_validate(t) for t in client.get("/api/tasks", params={"trigger": "chat"}).json()]
    assert [t.task_id for t in listed] == [task_id] and listed[0].status == "pending"
    assert client.get("/api/tasks", params={"template": "shift_review"}).json() == []

    detail = TaskDetail.model_validate(client.get(f"/api/tasks/{task_id}").json())
    assert (detail.prompt, detail.output) == ("How were the nights?", None)
    assert client.get("/api/tasks/999999").status_code == 404


def test_tasks_can_be_limited_to_who_submitted_them(client):
    mine = client.post(
        "/api/chat", json={"text": "How were the nights?", "patient_id": P, "submitted_by": "dr-a"}
    ).json()["task_id"]
    client.post("/api/chat", json={"text": "And now?", "patient_id": P, "submitted_by": "dr-b"})

    listed = client.get("/api/tasks", params={"submitted_by": "dr-a"}).json()

    assert [t["task_id"] for t in listed] == [mine]


def test_tasks_limit_is_bounded(client):
    assert client.get("/api/tasks", params={"limit": 0}).status_code == 422
    assert client.get("/api/tasks", params={"limit": 501}).status_code == 422


def test_the_api_serves_no_pages(client):  # the pages are in services/web
    assert client.get("/api/status").status_code == 200
    assert client.get("/").status_code == 404
