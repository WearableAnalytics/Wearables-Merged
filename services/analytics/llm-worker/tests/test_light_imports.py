"""The contract (queue, catalog, ports, rules) never loads the model stack: chat and scheduler processes import it and
must stay small."""

import subprocess
import sys

CONTRACT = [
    "llm_worker.tasks.model",
    "llm_worker.tasks.catalog",
    "llm_worker.tasks.repository",
    "llm_worker.ports",
    "llm_worker.scheduler.rule",
    "llm_worker.scheduler.slots",
    "llm_worker.sql",
    "llm_worker.commands",
]
HEAVY = ["lotus", "pandas", "torch", "numpy", "litellm"]


def test_contract_modules_do_not_import_the_model_stack():
    code = f"import sys; import {', '.join(CONTRACT)}; print([m for m in {HEAVY!r} if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True).stdout.strip()

    assert out == "[]"


def test_vitals_catalog_and_mock_do_not_import_the_model_stack():
    modules = [
        "llm_worker.vitals.catalog",
        "llm_worker.vitals.pg",
        "llm_worker.testing.fakes",
        "llm_worker.mock.expand",
        "llm_worker.mock.load",
    ]
    code = f"import sys; import {', '.join(modules)}; print([m for m in {HEAVY!r} if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True).stdout.strip()

    assert out == "[]"
