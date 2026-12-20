"""The chart's shared part: the migrate hook, the env every process gets, the values of every component. The
components' own templates have their own test files.

  python -m pytest gitops/apps/analytics/llm-worker/tests
"""

import shutil
import subprocess

import pytest
from chart import CHART, container, env, local, prod, values

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")

MIGRATE = ("Job", "llm-worker-migrate")


def test_migrate_runs_the_migrate_command():
    assert container(prod()[MIGRATE])["command"] == ["python", "-m", "llm_worker", "migrate"]


def test_migrate_is_a_pre_install_and_pre_upgrade_hook():
    job = prod()[MIGRATE]
    annotations = job["metadata"]["annotations"]
    assert annotations["helm.sh/hook"] == "pre-install,pre-upgrade"
    assert annotations["helm.sh/hook-delete-policy"] == "before-hook-creation"
    assert job["spec"]["template"]["spec"]["restartPolicy"] == "Never"
    assert job["spec"]["backoffLimit"] >= 3  # Postgres or the llm_serving database may still be starting


def test_images():
    assert container(prod()[MIGRATE])["image"] == "ghcr.io/wearableanalytics/wearables-llm-worker:latest"
    assert container(prod()[MIGRATE])["imagePullPolicy"] == "Always"
    assert container(local()[MIGRATE])["image"] == "wearables-local/llm-worker:dev"
    assert container(local()[MIGRATE])["imagePullPolicy"] == "Never"  # built into minikube


def test_secrets_come_from_the_secret_only():
    job = prod()[MIGRATE]
    assert container(job)["envFrom"] == [{"secretRef": {"name": "llm-worker-secrets"}}]
    assert not {"WORKER_DB_PASSWORD", "WORKER_LLM_API_KEY"} & set(env(job))
    assert not [k for k in local() if k[0] == "Secret"]  # the chart never creates one


def test_nothing_points_the_worker_at_db_lord():
    # Patient names and access stay with the BFF; the worker never calls db_lord.
    for docs in (prod(), local()):
        assert not [k for k in env(docs[MIGRATE]) if "DB_LORD" in k]
    assert not [k for k in values() if "dbLord" in str(values()[k])]


def test_the_dsn_is_built_from_the_password_in_the_secret():
    # Only the password is secret, so it can be a Shared Value with prod-postgres (gitops/secrets/shared-values.yaml).
    # Kubernetes expands $(WORKER_DB_PASSWORD) from envFrom when the container starts.
    for docs in (prod(), local()):
        assert env(docs[MIGRATE])["WORKER_DSN"] == (
            "postgresql://llm:$(WORKER_DB_PASSWORD)@prod-postgres.prod-postgres.svc.cluster.local:5432/llm_serving"
        )


def test_env_every_process_gets():
    e = env(local()[MIGRATE])
    assert e["WORKER_LLM_LIGHT_BASE_URL"] == "http://llm-light.llm.svc.cluster.local:11434/v1"
    assert e["WORKER_LLM_HEAVY_BASE_URL"] == "http://llm-heavy.llm.svc.cluster.local:11434/v1"
    assert e["WORKER_LLM_LIGHT_MODEL"] == e["WORKER_LLM_HEAVY_MODEL"] == "qwen2.5:3b"  # one local model, two tiers
    assert (e["WORKER_WEB_PORT"], e["WORKER_SCHEDULER_PORT"], e["WORKER_TICK_SECONDS"]) == ("8000", "8001", "30")


def test_values_have_every_component():
    v = values()
    assert {"chat", "scheduler", "worker", "llm", "migrate", "config"} <= set(v)
    assert all("enabled" in v[c] for c in ("chat", "scheduler", "worker"))


@pytest.mark.parametrize("files", [["values.yaml"], ["values.yaml", "values-local.yaml"]])
def test_helm_lint(files):
    args = ["helm", "lint", str(CHART)] + [a for f in files for a in ("-f", str(CHART / f))]
    subprocess.run(args, check=True, capture_output=True)
