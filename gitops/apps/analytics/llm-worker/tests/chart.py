"""Renders the chart with `helm template` (no cluster needed). Shared by the chart tests of every component."""

import subprocess
from pathlib import Path

import yaml

CHART = Path(__file__).resolve().parents[1]
ROOT = CHART.parents[3]


def render(*values: str, set_: tuple[str, ...] = (), namespace: str = "llm") -> dict[tuple[str, str], dict]:
    args = ["helm", "template", "llm-worker", str(CHART), "--namespace", namespace]
    for v in values:
        args += ["-f", str(CHART / v)]
    for s in set_:
        args += ["--set", s]
    out = subprocess.run(args, check=True, capture_output=True, text=True).stdout
    docs = [d for d in yaml.safe_load_all(out) if d]
    return {(d["kind"], d["metadata"]["name"]): d for d in docs}


def prod(**kw) -> dict[tuple[str, str], dict]:
    return render("values.yaml", **kw)


def local(**kw) -> dict[tuple[str, str], dict]:
    return render("values.yaml", "values-local.yaml", **kw)


def container(doc: dict) -> dict:
    return doc["spec"]["template"]["spec"]["containers"][0]


def env(doc: dict) -> dict[str, str]:
    return {e["name"]: e.get("value") for e in container(doc).get("env", [])}


def deployments(docs) -> dict[str, dict]:
    return {name: d for (kind, name), d in docs.items() if kind == "Deployment"}


def values(name: str = "values.yaml") -> dict:
    return yaml.safe_load((CHART / name).read_text(encoding="utf-8"))
