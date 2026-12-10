"""MLflow, Feast, KServe, the notebook (ml-dev), the debug pods and the silver-to-prediction job were removed from the
ML pipeline: nothing deploys, builds or configures them any more, in Kubernetes or in the deploy/local compose stack.
They can be restored from the git history.

Run: uv run --no-project --with pytest --with pyyaml pytest gitops/apps/ml-pipeline/tests
"""

import re
from pathlib import Path

import pytest
import yaml

ML = Path(__file__).resolve().parents[1]
REPO = ML.parents[2]
SECRETS = REPO / "gitops" / "secrets"
COMPOSE = REPO / "deploy" / "local"

REMOVED_PATHS = [
    "mlflow",
    "feast",
    "kserve",
    "ml-dev",
    "debug",
    "spark_jobs/silver-to-prediction-app.yaml",
    "spark_jobs/jobs/silver_to_prediction.py",
]
REMOVED_NAMESPACES = ["ml-pipeline-mlflow", "ml-pipeline-feast", "ml-pipeline-kserve-models", "ml-pipeline-ml-dev",
                      "ml-pipeline-debug"]
REMOVED_WORDS = re.compile(r"mlflow|feast|kserve|ml-dev|ml_dev|notebook|jupyter|silver.to.prediction|ml_predictions",
                           re.IGNORECASE)
REMOVED_PACKAGES = ["mlflow", "feast", "scikit-learn", "influxdb-client"]
REMOVED_COMPOSE_SERVICES = ["mlflow", "feast", "ml-train", "spark-silver-to-prediction", "influxdb-ml-init"]


@pytest.mark.parametrize("path", REMOVED_PATHS)
def test_removed_path_is_gone(path):
    assert not (ML / path).exists()


@pytest.mark.parametrize("script", ["deploy.sh", "teardown.sh", "build.sh"])
def test_scripts_do_not_mention_removed_components(script):
    text = (ML / script).read_text(encoding="utf-8")
    assert REMOVED_WORDS.findall(text) == []


def test_spark_image_has_no_removed_dependencies():
    requirements = (ML / "spark_jobs" / "requirements.txt").read_text(encoding="utf-8")
    names = {re.split(r"[=<>\[ #]", line.strip())[0].lower() for line in requirements.splitlines()
             if line.strip() and not line.lstrip().startswith("#")}
    assert names.isdisjoint(REMOVED_PACKAGES)
    assert "feature_repo" not in (ML / "spark_jobs" / "Dockerfile").read_text(encoding="utf-8")


def test_setup_workflows_create_nothing_for_removed_components():
    branches = (ML / "SCRIPTS" / "lakefs_setup" / "workflow-branch.yaml").read_text(encoding="utf-8")
    assert "influx-checkpoint-branch" not in branches
    buckets = yaml.safe_load((ML / "SCRIPTS" / "seaweedfs_setup" / "configmap.yaml").read_text())["data"]["setup.txt"]
    assert "/buckets/models" not in buckets


@pytest.mark.parametrize("environment", ["prod", "local"])
@pytest.mark.parametrize("namespace", REMOVED_NAMESPACES)
def test_removed_component_has_no_secret(environment, namespace):
    assert not (SECRETS / environment / namespace).exists()


def test_shared_values_do_not_target_removed_components():
    shared = yaml.safe_load((SECRETS / "shared-values.yaml").read_text(encoding="utf-8"))["shared"]
    targets = [target for values in shared.values() for target in values]
    assert [t for t in targets if t.split("/")[0] in REMOVED_NAMESPACES] == []


def _compose() -> dict:
    return yaml.safe_load((COMPOSE / "docker-compose.yml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("service", REMOVED_COMPOSE_SERVICES)
def test_compose_has_no_removed_service(service):
    assert service not in _compose()["services"]


def test_compose_does_not_configure_removed_components():
    text = (COMPOSE / "docker-compose.yml").read_text(encoding="utf-8")
    assert REMOVED_WORDS.findall(text) == []
    assert "influx-checkpoint-branch" not in text
    assert not (COMPOSE / "ml").exists()
    assert REMOVED_WORDS.findall((COMPOSE / "postgres" / "init.sql").read_text(encoding="utf-8")) == []
