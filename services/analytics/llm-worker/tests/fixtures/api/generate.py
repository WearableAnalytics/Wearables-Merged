"""Writes the API fixtures the pages are built and tested against: the responses of the chat and scheduler APIs,
with field names as agreed for both sides. Task outputs are made by the real handlers (mock data, fake model), so
they always match the output models.

    uv run python -m tests.fixtures.api.generate     # after changing an output model or a handler
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from llm_worker.context import InMemoryContextReader
from llm_worker.fake_llm import FakeLLM
from llm_worker.mock.scenario import bundled
from llm_worker.scheduler.api import RuleEventOut
from llm_worker.semantic import LotusModel
from llm_worker.tasks.handlers.patient_explain import PatientExplain
from llm_worker.tasks.handlers.shift_review import ShiftReview
from llm_worker.tasks.model import TaskRun
from llm_worker.tasks.registry import Deps
from llm_worker.testing.fakes import FixedClock, InMemoryRuleSource, InMemoryVitalsReader
from llm_worker.vitals.catalog import catalog

HERE = Path(__file__).parent
SERVICE = HERE.parents[2]
SLOT = datetime(2026, 3, 15, 5, 30, tzinfo=UTC)
NEXT_SLOT = datetime(2026, 3, 15, 13, 30, tzinfo=UTC)
T0 = datetime(2026, 3, 15, 8, 12, 4, tzinfo=UTC)
EXPLAINED = ("progressive_flu", "missing_coverage", "stable_control")  # deviates + AI, no_data + AI, nothing differs


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat()


def task_summary(
    task_id: int,
    template: str,
    trigger: str,
    status: str,
    params: dict,
    by: str,
    created: datetime,
    started: bool = True,
    finished: bool = True,
    error: str | None = None,
    priority: int | None = None,
):
    return {
        "task_id": task_id,
        "template": template,
        "trigger": trigger,
        "status": status,
        "priority": priority if priority is not None else (10 if template == "patient_explain" else 5),
        "params": params,
        "submitted_by": by,
        "created_at": _iso(created),
        "started_at": _iso(created + timedelta(seconds=2)) if started else None,
        "finished_at": _iso(created + timedelta(seconds=14)) if finished else None,
        "error": error,
    }


def generate() -> dict[str, object]:
    scenarios = bundled()
    by_name = {s.name: s.patient for s in scenarios}
    vitals = InMemoryVitalsReader()
    vitals.load(scenarios, days=31, series_days=14)
    context = InMemoryContextReader(scenarios)
    rules = InMemoryRuleSource.from_yaml(SERVICE / "rules.local.yaml")
    rule_spec = rules.version(1, 1)
    files: dict[str, object] = {}

    # --- web (chat)
    files["web/status.json"] = {
        "today": "2026-03-14",
        "templates": ["patient_explain", "shift_review"],
        "signals": [{"signal": n, "label": m.label, "unit": m.unit} for n, m in catalog().metrics.items()],
    }
    patients = [
        {"patient_id": s.patient.id, "display_name": s.patient.label, "last_night": "2026-03-14"} for s in scenarios
    ]
    patients.append({"patient_id": "00000000-0000-4000-8000-000000000099", "display_name": None, "last_night": None})
    files["web/patients.json"] = sorted(patients, key=lambda p: (p["display_name"] is None, p["display_name"] or ""))

    fake = FakeLLM()
    try:
        model = LotusModel(base_url=fake.base_url, model="qwen2.5:3b")
        explain = PatientExplain(
            Deps(vitals=vitals, context=context, rules=rules, light=model, heavy=model, clock=FixedClock(T0))
        )
        tasks = []
        for n, name in enumerate(EXPLAINED, start=1):
            params = {"patient_id": by_name[name].id, "start": "2026-03-08", "end": "2026-03-14"}
            prompt = "How has this patient been over the last week?"
            [outcome] = explain.run([TaskRun(100 + n, "patient_explain", params, prompt, "chat", "dr.weber", 1)])
            summary = task_summary(
                100 + n, "patient_explain", "chat", "finished", params, "dr.weber", T0 + timedelta(minutes=n)
            )
            files[f"web/task_explain_{name}.json"] = summary | {"prompt": prompt, "output": outcome.result}
            tasks.append(summary)
    finally:
        fake.close()

    flu = {"patient_id": by_name["progressive_flu"].id, "start": "2026-03-08", "end": "2026-03-14"}
    files["web/chat_created.json"] = {"task_id": 104, "template": "patient_explain", "params": flu, "notice": None}
    files["web/chat_created_notice.json"] = files["web/chat_created.json"] | {
        "notice": "Data for this patient ends on 2026-03-12; the range ends there."
    }
    files["web/chat_rejected.json"] = {"detail": "No data for this patient after 2026-03-12."}
    pending = task_summary(
        104,
        "patient_explain",
        "chat",
        "pending",
        flu,
        "dr.weber",
        T0 + timedelta(minutes=9),
        started=False,
        finished=False,
    )
    files["web/task_pending.json"] = pending | {"prompt": "Is the fever getting worse?", "output": None}
    failed = task_summary(
        105,
        "patient_explain",
        "chat",
        "failed",
        flu,
        "dr.weber",
        T0 + timedelta(minutes=10),
        error="APIConnectionError: the model did not answer",
    )
    files["web/task_failed.json"] = failed | {"prompt": "Is the fever getting worse?", "output": None}
    files["web/tasks.json"] = [pending, failed, *reversed(tasks)]

    # --- scheduler
    cohort_patients = rules.cohort_patients(rule_spec.cohort_id)
    files["scheduler/cohorts.json"] = [
        {"cohort_id": 1, "name": "Ward 3B", "owner": "dr.weber", "patient_ids": cohort_patients}
    ]
    files["scheduler/cohort_created.json"] = {
        "cohort_id": 2,
        "name": "Night shift",
        "owner": "dr.weber",
        "patient_ids": cohort_patients[:2],
    }
    rule_row = {
        "rule_id": 1,
        "name": rule_spec.name,
        "status": "active",
        "current_version": 1,
        "cohort_id": 1,
        "muted_until": None,
        "activated_at": "2026-03-01T09:00:00+00:00",
        "next_slot_at": _iso(NEXT_SLOT),
    }
    draft = {
        "rule_id": 2,
        "name": "Activity drop",
        "status": "draft",
        "current_version": 1,
        "cohort_id": 1,
        "muted_until": None,
        "activated_at": None,
        "next_slot_at": None,
    }
    files["scheduler/rules.json"] = [rule_row, draft]
    files["scheduler/rule.json"] = rule_row | {"spec": rule_spec.model_dump(mode="json")}
    files["scheduler/rule_created.json"] = {"rule_id": 2, "status": "draft"}
    files["scheduler/rule_version.json"] = {"rule_id": 1, "version": 2}
    files["scheduler/rule_status.json"] = {"rule_id": 1, "status": "paused"}
    files["scheduler/rule_muted.json"] = {"rule_id": 1, "muted_until": "2026-03-16T06:00:00+00:00"}
    shift = {"rule_id": 1, "version": 1, "slot_at": _iso(SLOT)}
    files["scheduler/run_now.json"] = {"task_id": 207, "template": "shift_review", "params": shift}
    files["scheduler/rule_events.json"] = [
        RuleEventOut(action=action, actor=actor, detail=detail, at=at).model_dump(mode="json")
        for action, actor, detail, at in [
            ("active", "dr.weber@example.test", {}, SLOT - timedelta(days=3)),
            ("mute", "dr.okafor@example.test", {"until": _iso(SLOT - timedelta(hours=4))}, SLOT - timedelta(hours=12)),
            ("run_now", "dr.weber@example.test", {"task_id": 207}, T0),
        ]
    ]

    review = ShiftReview(Deps(vitals=vitals, context=context, rules=rules, clock=FixedClock(SLOT)))
    [scheduled] = review.run([TaskRun(201, "shift_review", shift, "Shift review", "schedule", "scheduler", 1)])
    earlier = shift | {"slot_at": _iso(SLOT - timedelta(hours=8))}
    review_earlier = ShiftReview(
        Deps(vitals=vitals, context=context, rules=rules, clock=FixedClock(SLOT - timedelta(hours=8)))
    )
    [previous] = review_earlier.run([TaskRun(198, "shift_review", earlier, "Shift review", "schedule", "scheduler", 1)])
    files["scheduler/reports.json"] = [
        task_summary(201, "shift_review", "schedule", "finished", shift, "scheduler", SLOT)
        | {"output": scheduled.result},
        task_summary(198, "shift_review", "schedule", "finished", earlier, "scheduler", SLOT - timedelta(hours=8))
        | {"output": previous.result},
    ]
    files["scheduler/notifications.json"] = [
        {
            "notification_id": 31 + i,
            "task_id": 201,
            "rule_id": 1,
            "patient_id": n.patient_id,
            "night_date": n.night_date,
            "verdict": n.verdict,
            "explanation": n.explanation,
            "slot_at": _iso(n.slot_at),
            "reasons": n.reasons,
            "created_at": _iso(SLOT + timedelta(seconds=3)),
        }
        for i, n in enumerate(scheduled.notifications)
    ]
    files["scheduler/patients.json"] = files["web/patients.json"]
    return files


def write(files: dict[str, object]) -> None:
    for name, body in files.items():
        path = HERE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def rule_yaml() -> dict:
    return yaml.safe_load((SERVICE / "rules.local.yaml").read_text())


if __name__ == "__main__":
    write(generate())
    print(f"wrote {len(generate())} fixtures to {HERE}")
