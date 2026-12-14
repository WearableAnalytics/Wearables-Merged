"""`python -m llm_worker run | once | fake-llm`, and the worker built from settings: PostgreSQL serving data, a
rules file instead of the scheduler, both model tiers."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from llm_worker.__main__ import main
from llm_worker.commands import COMMANDS
from llm_worker.fake_llm import FakeLLM
from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled
from llm_worker.settings import Settings
from llm_worker.tasks.catalog import CATALOG
from llm_worker.tasks.output import PatientExplainOutput, ShiftReviewOutput
from llm_worker.tasks.registry import Deps, build_handlers, rule_source
from llm_worker.testing.fakes import InMemoryRuleSource

from .conftest import notifications, task_row
from .worker_support import SLOT, deps, mock_patient, put

FLU = mock_patient("progressive_flu")
STABLE = mock_patient("stable_control")
RULES = {
    "cohorts": {1: [FLU, STABLE]},
    "rules": [
        {
            "rule_id": 1,
            "status": "active",
            "versions": [
                {
                    "kind": "watch_rule",
                    "schema_version": 1,
                    "name": "Resting HR up",
                    "cohort_id": 1,
                    "window_nights": 3,
                    "metrics": ["rhr"],
                    "expect": {"conditions": [{"signal": "rhr", "op": ">=", "z": 2.0}]},
                    "schedule": {"timezone": "Europe/Berlin", "shifts": ["07:00"]},
                }
            ],
        }
    ],
}


def test_the_worker_commands_are_registered():
    assert {"run", "once", "fake-llm"} <= set(COMMANDS)


def test_importing_the_commands_does_not_load_the_model_stack():
    code = "import sys, llm_worker.commands; print([m for m in ('lotus', 'pandas', 'litellm') if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True).stdout.strip()

    assert out == "[]"


def test_every_catalog_template_has_a_handler():
    handlers = build_handlers(deps())

    assert set(handlers) == set(CATALOG)
    assert all(h.spec is CATALOG[name] for name, h in handlers.items())


def test_a_worker_can_be_limited_to_some_templates():
    assert set(build_handlers(deps(), ["shift_review"])) == {"shift_review"}


def test_the_rules_come_from_the_rules_file(tmp_path: Path):
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(RULES))

    rules = rule_source(Settings(rules_file=str(path)))

    assert isinstance(rules, InMemoryRuleSource)
    assert rules.cohort_patients(1) == [FLU, STABLE] and rules.rule(1).status == "active"


def test_without_a_rules_file_there_are_no_rules():
    assert rule_source(Settings(rules_file=None)).rule(1) is None


def test_deps_use_the_heavy_tier_for_heavy_operators_and_fall_back_to_light():
    light, heavy = object(), object()

    assert Deps(None, None, None, light=light, heavy=heavy).model("heavy") is heavy
    assert Deps(None, None, None, light=light).model("heavy") is light
    with pytest.raises(RuntimeError):
        Deps(None, None, None).model("light")


@pytest.mark.integration
def test_once_runs_every_due_task_against_postgres(pool, conn, postgres_dsn, tmp_path, monkeypatch):
    load_mock(conn, bundled(), batch_id="once-test", days=31, series_days=14)
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(RULES))
    explain = put(conn, params={"patient_id": FLU, "start": "2026-03-08", "end": "2026-03-14"})
    review = put(
        conn, "shift_review", trigger="schedule", params={"rule_id": 1, "version": 1, "slot_at": SLOT.isoformat()}
    )
    fake = FakeLLM()
    try:
        for key, value in {
            "WORKER_DSN": postgres_dsn,
            "WORKER_LLM_BASE_URL": fake.base_url,
            "WORKER_LLM_MODEL": "fake",
            "WORKER_RULES_FILE": str(rules),
            "WORKER_BACKOFF_SECONDS": "0",
        }.items():
            monkeypatch.setenv(key, value)

        assert main(["once"]) == 0
    finally:
        fake.close()

    explained, reviewed = task_row(conn, explain), task_row(conn, review)
    assert (explained["state"], reviewed["state"]) == ("finished", "finished"), (explained["error"], reviewed["error"])
    assert PatientExplainOutput.model_validate(explained["result"]).summary is not None
    assert ShiftReviewOutput.model_validate(reviewed["result"]).counts["deviates"] == 1
    assert [n["patient_id"] for n in notifications(conn)] == [FLU]


def test_the_local_rules_file_is_valid_and_its_cohort_has_mock_patients():
    rules = rule_source(Settings(rules_file=str(Path(__file__).parents[1] / "rules.local.yaml")))
    mock_ids = {s.patient.id for s in bundled()}

    assert rules.rule(1).status == "active"
    assert set(rules.cohort_patients(rules.version(1, 1).cohort_id)) <= mock_ids
