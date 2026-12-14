"""Both sides on one database: what the scheduler and the chat queue, the worker runs.

The scheduler stores rules in its tables and the worker reads them there (`PgRuleSource`) unless a rules file is set.
"""

from datetime import timedelta

import pytest

from llm_worker.__main__ import main
from llm_worker.fake_llm import FakeLLM
from llm_worker.mock.load import load_mock
from llm_worker.mock.scenario import bundled
from llm_worker.scheduler import repository as rules
from llm_worker.scheduler.repository import PgRuleSource
from llm_worker.scheduler.rule import RuleSpec
from llm_worker.scheduler.tick import tick
from llm_worker.settings import Settings
from llm_worker.tasks import service
from llm_worker.tasks.model import TaskRequest
from llm_worker.tasks.output import PatientExplainOutput, ShiftReviewOutput
from llm_worker.tasks.registry import rule_source
from llm_worker.testing.fakes import InMemoryRuleSource

from .conftest import notifications, task_row
from .test_worker_commands import FLU, RULES, STABLE
from .worker_support import SLOT

SPEC = RuleSpec.model_validate(RULES["rules"][0]["versions"][0])


def test_with_a_database_and_no_rules_file_the_rules_come_from_the_scheduler(pool):
    assert isinstance(rule_source(Settings(rules_file=None), pool), PgRuleSource)


def test_a_rules_file_wins_over_the_scheduler_tables(pool, tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text("cohorts: {}\nrules: []\n")

    assert isinstance(rule_source(Settings(rules_file=str(path)), pool), InMemoryRuleSource)


@pytest.mark.integration
def test_a_rule_made_in_the_scheduler_and_a_chat_question_are_run_by_the_worker(conn, postgres_dsn, monkeypatch):
    load_mock(conn, bundled(), batch_id="submit-to-run", days=31, series_days=14)
    cohort_id = rules.create_cohort(conn, name="Ward 3", owner="dr-a", patient_ids=[FLU, STABLE])
    rule_id = rules.create_rule(conn, SPEC.model_copy(update={"cohort_id": cohort_id}), owner="dr-a")
    rules.set_status(conn, rule_id, "active", now=SLOT - timedelta(days=1), by="dr-a")
    conn.commit()

    (review,) = tick(conn, now=SLOT + timedelta(minutes=1)).enqueued
    # The tick ran at the fake time; the queue expires tasks by the database clock.
    conn.execute("UPDATE tasks.task_runs SET expires_at = NULL WHERE task_id = %s", (review,))
    explain = service.submit(
        conn,
        TaskRequest(
            template="patient_explain",
            trigger="chat",
            params={"patient_id": FLU, "start": "2026-03-08", "end": "2026-03-14"},
            prompt="How did this patient sleep?",
            submitted_by="dr-a",
        ),
    ).task_id
    conn.commit()

    fake = FakeLLM()
    try:
        for key, value in {
            "WORKER_DSN": postgres_dsn,
            "WORKER_LLM_BASE_URL": fake.base_url,
            "WORKER_LLM_MODEL": "fake",
            "WORKER_BACKOFF_SECONDS": "0",
        }.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("WORKER_RULES_FILE", raising=False)

        assert main(["once"]) == 0
    finally:
        fake.close()

    reviewed, explained = task_row(conn, review), task_row(conn, explain)
    assert (reviewed["state"], explained["state"]) == ("finished", "finished"), (reviewed["error"], explained["error"])
    assert ShiftReviewOutput.model_validate(reviewed["result"]).counts["deviates"] == 1
    assert PatientExplainOutput.model_validate(explained["result"]).summary is not None
    assert [(n["rule_id"], n["patient_id"]) for n in notifications(conn)] == [(rule_id, FLU)]
