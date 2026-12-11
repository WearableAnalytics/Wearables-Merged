"""Renders gitops/local/ml-spark-jobs (the local overlay) with `kubectl kustomize` (no cluster needed) and checks it.

  python -m pytest gitops/apps/ml-pipeline/spark_jobs/tests/test_local_overlay.py
"""
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

SPARK_JOBS = Path(__file__).resolve().parents[1]
LOCAL_OVERLAY = Path(__file__).resolve().parents[5] / "gitops" / "local" / "ml-spark-jobs"

pytestmark = pytest.mark.skipif(shutil.which("kubectl") is None, reason="kubectl not installed")


def render(directory: str | Path) -> dict[tuple[str, str], dict]:
    out = subprocess.run(["kubectl", "kustomize", str(SPARK_JOBS / directory)], check=True, capture_output=True, text=True)
    docs = [d for d in yaml.safe_load_all(out.stdout) if d]
    return {(d["kind"], d["metadata"]["name"]): d for d in docs}


STREAMING_JOBS = {
    ("SparkApplication", "raw-to-bronze-stream"),
    ("SparkApplication", "bronze-to-silver-stream"),
}


def test_production_deploys_only_the_streaming_jobs():
    # silver-to-prediction needs MLflow and Feast, which are not deployed yet: its manifest stays in the repository
    # but is not listed in the kustomization
    assert set(render(".")) == STREAMING_JOBS


def test_local_overlay_runs_the_same_jobs():
    assert set(render(LOCAL_OVERLAY)) == STREAMING_JOBS


def test_local_overlay_only_patches_resources():
    # the overlay changes how the jobs run (image pull, pod sizes), never which jobs run
    overlay = yaml.safe_load((LOCAL_OVERLAY / "kustomization.yaml").read_text())
    assert overlay["patches"] == [{"target": {"kind": "SparkApplication"}, "path": "streaming-resources.yaml"}]
    assert sorted(p.name for p in LOCAL_OVERLAY.iterdir()) == ["kustomization.yaml", "streaming-resources.yaml"]


def test_local_overlay_uses_the_image_built_into_minikube_and_small_pods():
    for (_, name), doc in render(LOCAL_OVERLAY).items():
        spec = doc["spec"]
        assert spec["image"] == "wearables42/streaming-ml-pipeline:latest", name
        assert spec["imagePullPolicy"] == "IfNotPresent", name     # Always would pull the published image
        assert spec["driver"]["memory"] == "768m", name           # 512m: OOM-killed at the first Delta commit
        assert spec["executor"]["memory"] == "512m", name
        # the packages stay as in production: the image's own hadoop-aws 3.4.2 / AWS SDK 2.29 signs requests the lakeFS
        # gateway rejects ("MissingFields"); the operator's /tmp gets more room in setup-ml-local.sh instead
        assert "spark.jars.packages" in spec["sparkConf"], name
        assert spec["executor"]["instances"] == 1, name


def test_streaming_jobs_are_otherwise_unchanged():
    base = render(".")
    for name in ("raw-to-bronze-stream", "bronze-to-silver-stream"):
        b, l = base[("SparkApplication", name)]["spec"], render(LOCAL_OVERLAY)[("SparkApplication", name)]["spec"]
        assert l["mainApplicationFile"] == b["mainApplicationFile"]
        assert l["sparkConf"] == b["sparkConf"]
        assert l["driver"]["envFrom"] == b["driver"]["envFrom"]


def test_local_lakefs_key_is_one_the_s3_gateway_accepts():
    # lakeFS parses SigV4 with Credential=(?P<AccessKeyId>.{3,20})/...: a longer key works for the REST API (basic
    # auth, so the setup succeeds) but every S3-gateway request fails with "MissingFields".
    secrets = Path(__file__).resolve().parents[5] / "gitops" / "secrets" / "local"
    lakefs = yaml.safe_load((secrets / "ml-pipeline-lakefs" / "lakefs-secrets.yaml").read_text())["stringData"]
    spark = yaml.safe_load((secrets / "ml-pipeline-spark-jobs" / "spark-pipeline-secrets.yaml").read_text())["stringData"]
    assert spark["LAKEFS_ACCESS_KEY"] == lakefs["lakefs_s3_access_key"]
    assert 16 <= len(lakefs["lakefs_s3_access_key"]) <= 20
