"""The Postgres setup workflow creates only the databases of the components that are deployed: lakefs and seaweedfs.
MLflow and Feast are not deployed yet (see test_secret_refs.py), so neither their users and databases nor their
passwords exist; the teardown workflow drops only what the setup creates.

Run: uv run --no-project --with pytest --with pyyaml pytest gitops/apps/ml-pipeline/tests
"""

from pathlib import Path

import pytest
import yaml

ML = Path(__file__).resolve().parents[1]
SECRETS = ML.parents[1] / "secrets"
SETUP = ML / "SCRIPTS" / "postgres_setup"
TEARDOWN = ML / "SCRIPTS" / "teardown" / "teardown-postgres_setup-workflow.yaml"

PASSWORD_KEYS = {"LAKEFS_PASS", "SEAWEEDFS_PASS"}
NOT_DEPLOYED = ("mlflow", "feast")


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _setup_sql() -> str:
    return _load(SETUP / "configmap.yaml")["data"]["setup.sql"]


def _container(path: Path) -> dict:
    """The first container or script template of a Workflow / WorkflowTemplate."""
    doc = _load(path)
    return next(t.get("container") or t["script"] for t in doc["spec"]["templates"] if {"container", "script"} & set(t))


def _script(container: dict) -> str:
    return "\n".join(container.get("command", [])) + "\n" + container.get("source", "")


def test_setup_sql_creates_lakefs_and_seaweedfs():
    sql = _setup_sql()
    for name in ("lakefs", "seaweedfs"):
        assert f"CREATE USER {name}_user" in sql
        assert f"CREATE DATABASE {name}" in sql


@pytest.mark.parametrize("name", NOT_DEPLOYED)
def test_setup_sql_does_not_create_not_deployed_databases(name):
    assert name not in _setup_sql().lower()


def test_setup_workflow_reads_only_the_deployed_passwords():
    container = _container(SETUP / "workflow-template.yaml")
    keys = {
        env["valueFrom"]["secretKeyRef"]["key"]
        for env in container["env"]
        if env["valueFrom"]["secretKeyRef"]["name"] == "postgres-setup-secrets"
    }
    assert keys == PASSWORD_KEYS
    script = _script(container)
    for name in NOT_DEPLOYED:
        assert name.upper() not in script


@pytest.mark.parametrize("environment", ["prod", "local"])
def test_setup_secret_has_only_the_deployed_passwords(environment):
    doc = _load(SECRETS / environment / "prod-postgres" / "postgres-setup-secrets.yaml")
    keys = set(doc["spec"]["encryptedData"]) if doc["kind"] == "SealedSecret" else set(doc["stringData"])
    assert keys == PASSWORD_KEYS


@pytest.mark.parametrize("name", NOT_DEPLOYED)
def test_teardown_drops_only_what_setup_creates(name):
    script = _script(_container(TEARDOWN)).lower()
    assert "lakefs" in script and "seaweedfs" in script
    assert name not in script
