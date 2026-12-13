"""The Kubernetes lakeFS setup (SCRIPTS/lakefs_setup) creates the same lake-silver branches as the deploy/local compose
stack, including the ones the Spark jobs write to by default. A missing branch only shows up when a job writes to it.

Run: uv run --no-project --with pytest --with pyyaml pytest gitops/apps/ml-pipeline/tests
"""

import re
from pathlib import Path

ML = Path(__file__).resolve().parents[1]
REPO = ML.parents[2]

BRANCH_CREATE = re.compile(r"lakectl branch create lakefs://lake-silver/([\w-]+)")
DEFAULT_BRANCH = re.compile(r'os\.environ\.get\("\w+_BRANCH", "([\w-]+)"\)')


def _created(path: Path) -> set[str]:
    return set(BRANCH_CREATE.findall(path.read_text(encoding="utf-8")))


def test_kubernetes_setup_creates_the_compose_branches():
    kubernetes = _created(ML / "SCRIPTS" / "lakefs_setup" / "workflow-branch.yaml")
    assert kubernetes == _created(REPO / "deploy" / "local" / "docker-compose.yml")


def test_kubernetes_setup_creates_the_default_branches_of_the_jobs():
    used = set()
    for job in (ML / "spark_jobs" / "jobs").glob("*.py"):
        used |= set(DEFAULT_BRANCH.findall(job.read_text(encoding="utf-8")))
    assert used, "no default branch found in the jobs: the pattern is broken"
    assert used - {"main"} <= _created(ML / "SCRIPTS" / "lakefs_setup" / "workflow-branch.yaml")
