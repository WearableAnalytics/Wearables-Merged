"""The nightly gold chain (gold-nightly-workflow.yaml): silver -> gold, then the lakeFS commit and merge, then
gold -> vitals, each step only after the one before it succeeded. Before, three fixed clock times (02:00, 03:30, 04:00)
ran them regardless, so a late or failed gold run was committed half-written or sent yesterday's gold to the worker.

  python -m pytest gitops/apps/ml-pipeline/spark_jobs/tests/test_gold_nightly.py
"""
from pathlib import Path

import yaml

SPARK_JOBS = Path(__file__).resolve().parents[1]
ML = SPARK_JOBS.parent


def load(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((SPARK_JOBS / name).read_text()) if d]


def workflow() -> dict:
    (cron,) = [d for d in load("gold-nightly-workflow.yaml") if d["kind"] == "CronWorkflow"]
    return cron


def templates() -> dict[str, dict]:
    return {t["name"]: t for t in workflow()["spec"]["workflowSpec"]["templates"]}


def steps() -> list[dict]:
    # one step per group: each group waits for the group before it
    groups = templates()["nightly"]["steps"]
    assert all(len(g) == 1 for g in groups)
    return [g[0] for g in groups]


def test_steps_run_in_order():
    assert [s["name"] for s in steps()] == ["silver-to-gold", "commit-and-merge-gold", "gold-to-vitals"]


def test_spark_steps_start_the_job_definitions():
    definitions = {d["metadata"]["name"] for f in ("silver-to-gold-app.yaml", "gold-to-vitals-app.yaml") for d in load(f)}
    started = {p["value"] for s in steps() for p in s.get("arguments", {}).get("parameters", [])
               if p["name"] == "definition"}
    assert started == definitions == {"silver-to-gold-daily", "gold-to-vitals-daily"}


def test_job_definitions_never_start_on_their_own():
    for f in ("silver-to-gold-app.yaml", "gold-to-vitals-app.yaml"):
        (doc,) = load(f)
        assert doc["spec"]["suspend"] is True, f


def test_vitals_waits_for_the_prod_database():
    params = {p["name"]: p["value"] for p in workflow()["spec"]["workflowSpec"]["arguments"]["parameters"]}
    assert params["send-to-vitals"] == "false"
    assert steps()[2]["when"] == "{{workflow.parameters.send-to-vitals}} == true"


def test_commit_fails_loudly():
    script = templates()["commit-and-merge-gold"]["container"]["args"][0]
    assert "set -eu" in script
    assert "exit 0" not in script  # the old cron skipped the merge silently when the commit failed
    assert "lakefs://lake-gold/processed" in script and "lakefs://lake-gold/main" in script


def test_commit_uses_keys_of_the_spark_jobs_secret():
    env = templates()["commit-and-merge-gold"]["container"]["env"]
    keys = {e["valueFrom"]["secretKeyRef"]["key"] for e in env}
    assert {e["valueFrom"]["secretKeyRef"]["name"] for e in env} == {"spark-pipeline-secrets"}
    local = ML.parents[1] / "secrets" / "local" / "ml-pipeline-spark-jobs" / "spark-pipeline-secrets.yaml"
    assert keys <= set(yaml.safe_load(local.read_text())["stringData"])


def test_run_spark_fails_on_a_failed_job():
    script = templates()["run-spark"]["container"]["args"][0]
    assert "COMPLETED)" in script and "FAILED)" in script and "exit 1" in script


def test_workflow_account_may_start_spark_jobs():
    docs = {d["kind"]: d for d in load("gold-nightly-workflow.yaml")}
    assert workflow()["spec"]["workflowSpec"]["serviceAccountName"] == docs["ServiceAccount"]["metadata"]["name"]
    assert docs["RoleBinding"]["subjects"][0]["name"] == docs["ServiceAccount"]["metadata"]["name"]
    verbs = {(r["resources"][0], v) for r in docs["Role"]["rules"] for v in r["verbs"]}
    assert {("scheduledsparkapplications", "get"), ("sparkapplications", "create"),
            ("sparkapplications", "get")} <= verbs


def test_the_old_clock_time_cron_is_gone():
    lakefs_workflows = ML / "SCRIPTS" / "lakefs_workflows"
    assert not (lakefs_workflows / "gold_commit_and_merge_cron.yaml").exists()
    assert "gold_commit" not in (lakefs_workflows / "kustomization.yaml").read_text()
