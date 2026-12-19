"""`python -m llm_worker <command>`: commands live in llm_worker/commands/<name>.py and register themselves, so the
submitting side and the worker add commands without editing the same file."""

import subprocess
import sys

import pytest

from llm_worker.__main__ import main
from llm_worker.commands import COMMANDS


def test_migrate_is_a_command():
    assert "migrate" in COMMANDS


def test_help_lists_the_commands():
    out = subprocess.run([sys.executable, "-m", "llm_worker", "--help"], check=True, capture_output=True, text=True)

    assert "migrate" in out.stdout


def test_unknown_command_exits_with_usage_error():
    with pytest.raises(SystemExit) as exc:
        main(["no-such-command"])
    assert exc.value.code == 2


@pytest.mark.integration
def test_migrate_command(postgres_dsn, monkeypatch):
    monkeypatch.setenv("WORKER_DSN", postgres_dsn)

    assert main(["migrate"]) == 0
