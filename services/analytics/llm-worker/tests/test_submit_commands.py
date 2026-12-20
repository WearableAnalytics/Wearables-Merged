"""`web` and `scheduler` commands; the submitting processes never load the model stack."""

import subprocess
import sys

import pytest

from llm_worker.__main__ import main
from llm_worker.commands import COMMANDS
from llm_worker.scheduler import repository as rules
from llm_worker.scheduler.rule import RuleSpec

from .conftest import patient_id
from .test_rule_spec import spec

SUBMITTING = [
    "llm_worker.web.app",
    "llm_worker.scheduler.api",
    "llm_worker.commands.web",
    "llm_worker.commands.scheduler",
]
HEAVY = ["lotus", "pandas", "torch", "numpy", "litellm", "llm_worker.semantic"]


def test_web_and_scheduler_are_commands():
    assert {"web", "scheduler"} <= set(COMMANDS)


def test_the_submitting_side_does_not_import_the_model_stack():
    code = f"import sys; import {', '.join(SUBMITTING)}; print([m for m in {HEAVY!r} if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True).stdout.strip()

    assert out == "[]"


@pytest.mark.integration
def test_scheduler_tick_at_a_given_time(postgres_dsn, conn, monkeypatch, capsys):
    monkeypatch.setenv("WORKER_DSN", postgres_dsn)
    cohort = rules.create_cohort(conn, "Ward 3", "dr-a", [patient_id(1)])
    rule_id = rules.create_rule(conn, RuleSpec.model_validate(spec(cohort_id=cohort)), "dr-a")
    from datetime import UTC, datetime

    rules.set_status(conn, rule_id, "active", now=datetime(2030, 12, 9, 9, 0, tzinfo=UTC), by="dr-a")

    assert main(["scheduler", "tick", "--at", "2030-12-09T12:31:00+00:00"]) == 0
    assert "enqueued 1" in capsys.readouterr().out
    assert main(["scheduler", "tick", "--at", "2030-12-09T12:32:00+00:00"]) == 0
    assert "enqueued 0" in capsys.readouterr().out


def test_tick_needs_an_aware_time():
    with pytest.raises(SystemExit):
        main(["scheduler", "tick", "--at", "2030-12-09T12:31:00"])
