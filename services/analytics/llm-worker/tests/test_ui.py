"""What the clinician pages (services/web/src/features/clinical) are built against: API fixtures with the agreed field
names, task outputs that pass the output models, a stub API answering from the fixtures, and the calls the pages make.
The web tests load the same fixtures."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_worker.tasks.output import PatientExplainOutput, ShiftReviewOutput

from .ui_stub import chat_app, scheduler_app

SERVICE = Path(__file__).parents[1]
PAGES = SERVICE.parents[1] / "web" / "src" / "features" / "clinical"
FIXTURES = Path(__file__).parent / "fixtures" / "api"

TASK_SUMMARY = {
    "task_id", "template", "trigger", "status", "priority", "params", "submitted_by", "created_at", "started_at",
    "finished_at", "error",
}  # fmt: skip
PATIENT = {"patient_id", "display_name", "last_night"}
RULE = {"rule_id", "name", "status", "current_version", "cohort_id", "muted_until", "activated_at", "next_slot_at"}
NOTIFICATION = {
    "notification_id", "task_id", "rule_id", "patient_id", "night_date", "verdict", "explanation", "slot_at",
    "reasons", "created_at",
}  # fmt: skip
CONTRACT: dict[str, set[str] | tuple[str, set[str]]] = {
    "web/status.json": {"today", "templates", "signals"},
    "web/patients.json": ("list", PATIENT),
    "web/chat_created.json": {"task_id", "template", "params", "notice"},
    "web/chat_created_notice.json": {"task_id", "template", "params", "notice"},
    "web/chat_rejected.json": {"detail"},
    "web/tasks.json": ("list", TASK_SUMMARY),
    "web/task_pending.json": TASK_SUMMARY | {"prompt", "output"},
    "web/task_failed.json": TASK_SUMMARY | {"prompt", "output"},
    "web/task_explain_progressive_flu.json": TASK_SUMMARY | {"prompt", "output"},
    "web/task_explain_missing_coverage.json": TASK_SUMMARY | {"prompt", "output"},
    "web/task_explain_stable_control.json": TASK_SUMMARY | {"prompt", "output"},
    "scheduler/patients.json": ("list", PATIENT),
    "scheduler/cohorts.json": ("list", {"cohort_id", "name", "owner", "patient_ids"}),
    "scheduler/cohort_created.json": {"cohort_id", "name", "owner", "patient_ids"},
    "scheduler/rules.json": ("list", RULE),
    "scheduler/rule.json": RULE | {"spec"},
    "scheduler/rule_created.json": {"rule_id", "status"},
    "scheduler/rule_version.json": {"rule_id", "version"},
    "scheduler/rule_status.json": {"rule_id", "status"},
    "scheduler/rule_muted.json": {"rule_id", "muted_until"},
    "scheduler/run_now.json": {"task_id", "template", "params"},
    "scheduler/rule_events.json": ("list", {"action", "actor", "detail", "at"}),
    "scheduler/reports.json": ("list", TASK_SUMMARY | {"output"}),
    "scheduler/notifications.json": ("list", NOTIFICATION),
}
# every API path the pages may call, as agreed with the submitting side (the BFF maps /clinical/<api>/x to /api/x)
API = {
    "chat": [r"/patients", r"/chat", r"/tasks", r"/tasks/\$\{[^}]+\}"],
    "scheduler": [
        r"/patients",
        r"/cohorts",
        r"/rules",
        r"/rules/\$\{[^}]+\}",
        r"/rules/\$\{[^}]+\}/(mute|run-now|reports|events)",
        r"/rules/\$\{[^}]+\}/\$\{[^}]+\}",  # activate | pause | archive chosen at run time
        r"/notifications",
    ],
}


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(CONTRACT))
def test_fixtures_have_exactly_the_agreed_fields(name):
    body, expected = load(name), CONTRACT[name]
    if isinstance(expected, tuple):
        assert isinstance(body, list) and body
        for item in body:
            assert set(item) == expected[1]
    else:
        assert set(body) == expected


def test_every_fixture_file_is_in_the_contract():
    files = {str(p.relative_to(FIXTURES)) for p in FIXTURES.rglob("*.json")}

    assert files == set(CONTRACT)


def test_task_outputs_in_the_fixtures_pass_the_output_models():
    for name in ("progressive_flu", "missing_coverage", "stable_control"):
        PatientExplainOutput.model_validate(load(f"web/task_explain_{name}.json")["output"])
    for report in load("scheduler/reports.json"):
        ShiftReviewOutput.model_validate(report["output"])


def test_the_ai_summary_cites_only_listed_evidence():
    out = PatientExplainOutput.model_validate(load("web/task_explain_progressive_flu.json")["output"])

    assert out.summary is not None and out.summary.cited_ids
    assert set(out.summary.cited_ids) <= {e.id for e in out.evidence}


def test_the_output_fixtures_are_up_to_date():
    from .fixtures.api.generate import generate

    for name, body in generate().items():
        assert json.loads(json.dumps(body)) == load(name), f"{name} is stale: python -m tests.fixtures.api.generate"


# --- the pages and the stub


def test_pages_only_call_the_agreed_api():
    client = (PAGES / "api.ts").read_text(encoding="utf-8")
    calls = re.findall(r"request<[^>]*>\(\s*'(chat|scheduler)',\s*[`']([^`'?]*)", client)

    assert calls
    unknown = [(api, path) for api, path in calls if not any(re.fullmatch(a, path) for a in API[api])]
    assert unknown == []


@pytest.mark.parametrize("app", [chat_app, scheduler_app])
def test_the_stub_answers_from_the_fixtures(app):
    client = TestClient(app())

    assert client.get("/api/patients").json() == load("web/patients.json")


def test_the_chat_stub_runs_a_question_to_a_result():
    client = TestClient(chat_app())
    flu = next(p for p in load("web/patients.json") if p["display_name"] == "P-010")["patient_id"]

    created = client.post("/api/chat", json={"text": "How is it going?", "patient_id": flu, "submitted_by": "t"})
    assert created.status_code == 201
    task_id = created.json()["task_id"]
    first = client.get(f"/api/tasks/{task_id}").json()
    later = client.get(f"/api/tasks/{task_id}").json()

    assert first["status"] in {"pending", "processing"}
    assert later["status"] == "finished" and later["output"]["patient_id"] == flu


def test_the_chat_stub_rejects_a_patient_without_data():
    client = TestClient(chat_app())

    response = client.post(
        "/api/chat",
        json={"text": "Why?", "patient_id": "00000000-0000-4000-8000-000000000099", "submitted_by": "t"},
    )
    assert response.status_code == 400 and "detail" in response.json()


def test_the_scheduler_stub_changes_a_rule_and_returns_reports():
    client = TestClient(scheduler_app())

    assert client.post("/api/rules/1/pause").json() == {"rule_id": 1, "status": "paused"}
    assert client.get("/api/rules").json()[0]["status"] == "paused"
    assert client.post("/api/rules/1/run-now", json={"user": "t"}).status_code == 201
    assert client.get("/api/rules/1/reports").json()[0]["output"]["kind"] == "shift_review"
    assert client.get("/api/notifications").json() == load("scheduler/notifications.json")
    assert client.get("/api/rules/1/events").json() == load("scheduler/rule_events.json")


def test_the_metrics_the_pages_offer_are_the_catalog_metrics():
    from llm_worker.vitals.catalog import catalog

    listed = json.loads((PAGES / "metrics.json").read_text(encoding="utf-8"))

    assert listed == [{"metric": name, "label": m.label, "unit": m.unit} for name, m in catalog().metrics.items()]
