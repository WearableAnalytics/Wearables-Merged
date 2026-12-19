"""The scheduler API: cohorts, watch rules, run now, reports and notifications, in the shapes the page is built against.
It writes rules and queues tasks; nothing here writes a notification."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from llm_worker.mock.scenario import bundled
from llm_worker.patients import PatientOut
from llm_worker.scheduler.api import (
    CohortOut,
    NotificationOut,
    RuleDetail,
    RuleEventOut,
    RuleOut,
    create_scheduler_app,
)
from llm_worker.tasks.views import TaskDetail
from llm_worker.testing.fakes import FixedClock, InMemoryVitalsReader

from .conftest import patient_id, task_row
from .test_rule_spec import spec

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)  # 10:00 Berlin


@pytest.fixture
def clock():
    return FixedClock(NOW)


@pytest.fixture
def client(pool, clock, tmp_path):
    return TestClient(create_scheduler_app(pool, InMemoryVitalsReader(), clock=clock))


def cohort(client) -> int:
    body = {"name": "Ward 3", "owner": "dr-a", "patient_ids": [patient_id(10), patient_id(14)]}
    response = client.post("/api/cohorts", json=body)
    assert response.status_code == 201
    return CohortOut.model_validate(response.json()).cohort_id


def rule(client, **changes) -> int:
    response = client.post("/api/rules", json={"spec": spec(cohort_id=cohort(client), **changes), "user": "dr-a"})
    assert response.status_code == 201 and response.json()["status"] == "draft"
    return response.json()["rule_id"]


def test_cohorts(client):
    cohort_id = cohort(client)

    [listed] = [CohortOut.model_validate(c) for c in client.get("/api/cohorts").json()]
    assert listed.cohort_id == cohort_id and listed.patient_ids == [patient_id(10), patient_id(14)]
    assert client.post("/api/cohorts", json={"name": "x", "owner": "y", "patient_ids": []}).status_code == 422


def test_a_rule_is_created_as_a_draft_and_listed(client):
    rule_id = rule(client)

    [listed] = [RuleOut.model_validate(r) for r in client.get("/api/rules").json()]
    detail = RuleDetail.model_validate(client.get(f"/api/rules/{rule_id}").json())
    assert (listed.rule_id, listed.status, listed.current_version, listed.next_slot_at) == (rule_id, "draft", 1, None)
    assert detail.spec["name"] == spec()["name"]


def test_an_invalid_spec_is_422_and_an_unknown_cohort_404(client):
    assert client.post("/api/rules", json={"spec": spec(window_nights=99), "user": "a"}).status_code == 422
    assert client.post("/api/rules", json={"spec": spec(cohort_id=999), "user": "a"}).status_code == 404


def test_a_change_is_a_new_version(client):
    rule_id = rule(client)
    cohort_id = client.get(f"/api/rules/{rule_id}").json()["cohort_id"]

    response = client.put(f"/api/rules/{rule_id}", json={"spec": spec(cohort_id=cohort_id, name="v2"), "user": "b"})

    assert response.json() == {"rule_id": rule_id, "version": 2}
    assert client.get(f"/api/rules/{rule_id}").json()["spec"]["name"] == "v2"


def test_activate_records_the_time_and_shows_the_next_slot(client):
    rule_id = rule(client)

    assert client.post(f"/api/rules/{rule_id}/activate", json={"user": "dr-b"}).json() == {
        "rule_id": rule_id,
        "status": "active",
    }

    listed = RuleOut.model_validate(client.get("/api/rules").json()[0])
    assert listed.activated_at == NOW
    assert listed.next_slot_at == datetime(2026, 12, 7, 12, 30, tzinfo=UTC)  # 13:30 Berlin, before the 14:00 shift


def test_transitions(client):
    rule_id = rule(client)

    assert client.post(f"/api/rules/{rule_id}/pause", json={"user": "dr-b"}).status_code == 409
    client.post(f"/api/rules/{rule_id}/activate", json={"user": "dr-b"})
    assert client.post(f"/api/rules/{rule_id}/pause", json={"user": "dr-b"}).json()["status"] == "paused"
    assert client.post(f"/api/rules/{rule_id}/archive", json={"user": "dr-b"}).json()["status"] == "archived"
    assert client.post(f"/api/rules/{rule_id}/activate", json={"user": "dr-b"}).status_code == 409


def test_mute_and_unmute(client):
    rule_id = rule(client)
    until = "2026-12-08T06:00:00Z"

    assert (
        client.post(f"/api/rules/{rule_id}/mute", json={"until": until, "user": "dr-b"}).json()["muted_until"] == until
    )
    assert client.get("/api/rules").json()[0]["muted_until"] == until
    assert client.post(f"/api/rules/{rule_id}/mute", json={"until": None, "user": "dr-b"}).json()["muted_until"] is None
    assert (
        client.post(f"/api/rules/{rule_id}/mute", json={"until": "2026-12-08T06:00:00", "user": "dr-b"}).status_code
        == 422
    )


@pytest.mark.parametrize("action", ["activate", "pause", "archive", "mute", "run-now"])
def test_a_change_without_a_user_is_refused(client, action):
    response = client.post(f"/api/rules/{rule(client)}/{action}", json={"until": None})

    assert response.status_code == 422


def test_who_changed_a_rule_is_listed(client):
    rule_id = rule(client)
    until = "2026-12-08T06:00:00Z"
    client.post(f"/api/rules/{rule_id}/activate", json={"user": "dr-b"})
    client.post(f"/api/rules/{rule_id}/mute", json={"until": until, "user": "dr-c"})
    task_id = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"}).json()["task_id"]

    events = [RuleEventOut.model_validate(e) for e in client.get(f"/api/rules/{rule_id}/events").json()]

    assert [(e.action, e.actor, e.detail) for e in events] == [
        ("active", "dr-b", {}),
        ("mute", "dr-c", {"until": "2026-12-08T06:00:00+00:00"}),
        ("run_now", "dr-a", {"task_id": task_id}),
    ]
    assert all(e.at == NOW for e in events)


def test_run_now_queues_a_review_that_never_notifies(client, pool):
    rule_id = rule(client)

    response = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"})

    assert response.status_code == 201
    body = response.json()
    assert body["template"] == "shift_review" and body["params"]["rule_id"] == rule_id
    with pool.connection() as conn:
        row = task_row(conn, body["task_id"])
    assert (row["trigger"], row["submitted_by"], row["state"]) == ("chat", "dr-a", "pending")


def test_a_double_click_on_run_now_queues_one_review(client, clock):
    rule_id = rule(client)

    first = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"}).json()
    clock.advance(seconds=20)
    again = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"}).json()
    clock.advance(minutes=1)
    later = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"}).json()["task_id"]

    assert first == again and first["task_id"] != later
    first = first["task_id"]
    runs = [e for e in client.get(f"/api/rules/{rule_id}/events").json() if e["action"] == "run_now"]
    assert [e["detail"]["task_id"] for e in runs] == [first, later]


def test_reports_are_the_rules_shift_reviews(client, pool):
    rule_id = rule(client)
    task_id = client.post(f"/api/rules/{rule_id}/run-now", json={"user": "dr-a"}).json()["task_id"]
    with pool.connection() as conn:
        conn.execute("UPDATE tasks.task_runs SET state = 'finished', result = %s", (Jsonb({"verdicts": []}),))

    [report] = [TaskDetail.model_validate(r) for r in client.get(f"/api/rules/{rule_id}/reports").json()]

    assert (report.task_id, report.status, report.output) == (task_id, "finished", {"verdicts": []})
    assert client.get(f"/api/rules/{rule_id}/reports", params={"limit": 101}).status_code == 422


def test_notifications(client, pool):
    task_id = client.post(f"/api/rules/{rule(client)}/run-now", json={"user": "a"}).json()["task_id"]
    with pool.connection() as conn:
        conn.execute(
            """INSERT INTO tasks.notifications (task_id, patient_id, night_date, verdict, rule_id, slot_at)
               VALUES (%s, %s, '2026-12-06', 'deviates', 1, %s)""",
            (task_id, patient_id(10), NOW),
        )

    [n] = [NotificationOut.model_validate(x) for x in client.get("/api/notifications").json()]

    assert (n.task_id, n.patient_id, n.verdict, n.reasons) == (task_id, patient_id(10), "deviates", [])


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/rules/99"),
        ("put", "/api/rules/99"),
        ("post", "/api/rules/99/activate"),
        ("post", "/api/rules/99/mute"),
        ("post", "/api/rules/99/run-now"),
        ("get", "/api/rules/99/reports"),
        ("get", "/api/rules/99/events"),
    ],
)
def test_an_unknown_rule_is_404(client, method, path):
    body = {"put": {"spec": spec(cohort_id=cohort(client)), "user": "a"}, "post": {"until": None, "user": "a"}}
    response = getattr(client, method)(path, **({"json": body[method]} if method in body else {}))

    assert response.status_code == 404 and isinstance(response.json()["detail"], str)


def test_there_is_no_way_to_write_a_notification(client):
    paths = {route.path for route in client.app.routes}
    assert not any("notif" in p and p != "/api/notifications" for p in paths)
    assert client.post("/api/notifications", json={}).status_code == 405


def test_patients_to_pick_a_cohort_from(pool, tmp_path):
    with pool.connection() as conn:
        from llm_worker.mock.load import load_mock

        load_mock(conn, bundled(), batch_id="s", days=2, series_days=0)
    reader = InMemoryVitalsReader()
    reader.load(bundled(), days=2, series_days=0)
    client = TestClient(create_scheduler_app(pool, reader, clock=FixedClock(NOW)))

    patients = [PatientOut.model_validate(p) for p in client.get("/api/patients").json()]

    assert len(patients) == len(bundled()) and all(p.display_name for p in patients)


def test_the_scheduler_serves_no_pages(pool):  # the pages are in services/web
    client = TestClient(create_scheduler_app(pool, InMemoryVitalsReader(), clock=FixedClock(NOW)))

    assert client.get("/").status_code == 404
    assert client.get("/api/rules").json() == []
