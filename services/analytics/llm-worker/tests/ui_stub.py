"""A stand-in for the chat and scheduler APIs, answering from tests/fixtures/api, for working on the clinician pages
(services/web) without a database, a model or the real APIs. Not part of the service.

    uv run python -m tests.ui_stub chat --port 8100        # BFF: CLINICAL_CHAT_API_URL=http://127.0.0.1:8100
    uv run python -m tests.ui_stub scheduler --port 8101   # BFF: CLINICAL_SCHEDULER_API_URL=http://127.0.0.1:8101
"""

import argparse
import copy
import itertools
import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

FIXTURES = Path(__file__).parent / "fixtures" / "api"
MAX_NIGHTS = 14


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def chat_app() -> FastAPI:
    app = FastAPI(title="chat stub")
    patients = load("web/patients.json")
    outputs = {}
    for name in ("progressive_flu", "missing_coverage", "stable_control"):
        task = load(f"web/task_explain_{name}.json")
        outputs[task["output"]["patient_id"]] = task
    tasks = {t["task_id"]: t for t in load("web/tasks.json")}
    details = {
        t["task_id"]: t for t in (load("web/task_pending.json"), load("web/task_failed.json"), *outputs.values())
    }
    polls: dict[int, int] = {}
    ids = itertools.count(300)

    @app.get("/api/status")
    def status():
        return load("web/status.json")

    @app.get("/api/patients")
    def list_patients():
        return patients

    @app.post("/api/chat", status_code=201)
    def chat(body: dict):
        patient = next((p for p in patients if p["patient_id"] == body.get("patient_id")), None)
        if patient is None:
            raise HTTPException(400, "Unknown patient.")
        if patient["last_night"] is None:
            raise HTTPException(400, "There is no data for this patient yet.")
        start, end = body.get("start"), body.get("end") or patient["last_night"]
        if start is None:
            start = datetime.fromisoformat(end).date().toordinal() - 6
            start = datetime.fromordinal(start).date().isoformat()
        if datetime.fromisoformat(end).toordinal() - datetime.fromisoformat(start).toordinal() + 1 > MAX_NIGHTS:
            raise HTTPException(400, f"A range covers at most {MAX_NIGHTS} nights.")
        task_id = next(ids)
        params = {"patient_id": patient["patient_id"], "start": start, "end": end}
        now = datetime.now(UTC).isoformat()
        summary = {
            "task_id": task_id,
            "template": "patient_explain",
            "trigger": "chat",
            "status": "pending",
            "priority": 10,
            "params": params,
            "submitted_by": body.get("submitted_by", "stub"),
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "error": None,
        }
        done = outputs.get(patient["patient_id"])
        if done is None:
            final = summary | {
                "status": "failed",
                "error": "The stub has results for P-010, P-007 and P-014 only.",
                "finished_at": now,
            }
            output = None
        else:
            final = summary | {"status": "finished", "started_at": now, "finished_at": now}
            output = copy.deepcopy(done["output"])
        tasks[task_id] = summary
        details[task_id] = summary | {"prompt": body.get("text", ""), "output": None}
        details[task_id]["_final"] = final | {"prompt": body.get("text", ""), "output": output}
        return {"task_id": task_id, "template": "patient_explain", "params": params, "notice": None}

    @app.get("/api/tasks")
    def list_tasks(trigger: str | None = None, template: str | None = None, limit: int = 50):
        found = [t for t in tasks.values() if (not trigger or t["trigger"] == trigger)]
        found = [t for t in found if not template or t["template"] == template]
        return sorted(found, key=lambda t: t["task_id"], reverse=True)[:limit]

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: int):
        task = details.get(task_id)
        if task is None:
            raise HTTPException(404, "No such task.")
        polls[task_id] = polls.get(task_id, 0) + 1
        if "_final" in task and polls[task_id] > 1:  # pending on the first poll, done on the next
            details[task_id] = task = task["_final"]
            tasks[task_id] = {k: v for k, v in task.items() if k not in {"prompt", "output"}}
        return {k: v for k, v in task.items() if k != "_final"}

    return app


def scheduler_app() -> FastAPI:
    app = FastAPI(title="scheduler stub")
    cohorts = load("scheduler/cohorts.json")
    rules = {r["rule_id"]: r for r in load("scheduler/rules.json")}
    specs = {1: load("scheduler/rule.json")["spec"]}
    specs[2] = specs[1] | {"name": "Activity drop", "metrics": ["steps"], "expect": None}
    reports = load("scheduler/reports.json")
    ids = itertools.count(400)

    @app.get("/api/patients")
    def list_patients():
        return load("scheduler/patients.json")

    @app.get("/api/cohorts")
    def list_cohorts():
        return cohorts

    @app.post("/api/cohorts", status_code=201)
    def create_cohort(body: dict):
        cohort = {
            "cohort_id": len(cohorts) + 1,
            "name": body["name"],
            "owner": body.get("owner", "stub"),
            "patient_ids": body["patient_ids"],
        }
        cohorts.append(cohort)
        return cohort

    @app.get("/api/rules")
    def list_rules():
        return list(rules.values())

    @app.post("/api/rules", status_code=201)
    def create_rule(body: dict):
        rule_id = max(rules) + 1
        spec = body["spec"]
        rules[rule_id] = {
            "rule_id": rule_id,
            "name": spec.get("name", "Rule"),
            "status": "draft",
            "current_version": 1,
            "cohort_id": spec.get("cohort_id"),
            "muted_until": None,
            "activated_at": None,
            "next_slot_at": None,
        }
        specs[rule_id] = spec
        return {"rule_id": rule_id, "status": "draft"}

    def rule_or_404(rule_id: int) -> dict:
        if rule_id not in rules:
            raise HTTPException(404, "No such rule.")
        return rules[rule_id]

    @app.get("/api/rules/{rule_id}")
    def get_rule(rule_id: int):
        return rule_or_404(rule_id) | {"spec": specs[rule_id]}

    @app.put("/api/rules/{rule_id}")
    def new_version(rule_id: int, body: dict):
        rule = rule_or_404(rule_id)
        rule["current_version"] += 1
        rule["name"] = body["spec"].get("name", rule["name"])
        specs[rule_id] = body["spec"]
        return {"rule_id": rule_id, "version": rule["current_version"]}

    @app.post("/api/rules/{rule_id}/{action}")
    def change(rule_id: int, action: str, body: dict | None = None):
        rule = rule_or_404(rule_id)
        if action in {"activate", "pause", "archive"}:
            rule["status"] = {"activate": "active", "pause": "paused", "archive": "archived"}[action]
            if action == "activate" and rule["activated_at"] is None:
                rule["activated_at"] = datetime.now(UTC).isoformat()
            return {"rule_id": rule_id, "status": rule["status"]}
        if action == "mute":
            rule["muted_until"] = (body or {}).get("until")
            return {"rule_id": rule_id, "muted_until": rule["muted_until"]}
        if action == "run-now":
            task_id = next(ids)
            report = copy.deepcopy(reports[0]) | {"task_id": task_id, "trigger": "chat"}
            report["created_at"] = datetime.now(UTC).isoformat()
            reports.insert(0, report)
            params = report["params"]
            return JSONResponse({"task_id": task_id, "template": "shift_review", "params": params}, status_code=201)
        raise HTTPException(404, f"Unknown action {action}.")

    @app.get("/api/rules/{rule_id}/events")
    def rule_events(rule_id: int):
        rule_or_404(rule_id)
        return load("scheduler/rule_events.json")

    @app.get("/api/rules/{rule_id}/reports")
    def rule_reports(rule_id: int, limit: int = 20):
        rule_or_404(rule_id)
        return [r for r in reports if r["params"]["rule_id"] == rule_id][: min(limit, 100)]

    @app.get("/api/notifications")
    def notifications(limit: int = 50):
        return load("scheduler/notifications.json")[:limit]

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(prog="python -m tests.ui_stub")
    parser.add_argument("page", choices=["chat", "scheduler"])
    parser.add_argument("--port", type=int, default=8100)
    ns = parser.parse_args()
    uvicorn.run(chat_app() if ns.page == "chat" else scheduler_app(), host="127.0.0.1", port=ns.port)


if __name__ == "__main__":
    main()
