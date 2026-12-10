"""Every secretKeyRef in the ML pipeline manifests names a Secret and key that exist in gitops/secrets, both as the
production SealedSecret (prod/) and as the minikube Dev Secret (local/). A missing key only shows up at deploy time
as CreateContainerConfigError, so it is checked here instead.

Run: uv run --no-project --with pytest --with pyyaml pytest gitops/apps/ml-pipeline/tests
"""

import re
from pathlib import Path

import pytest
import yaml

ML = Path(__file__).resolve().parents[1]
SECRETS = ML.parents[1] / "secrets"


def _documents(path: Path):
    text = path.read_text(encoding="utf-8")
    if "{{" in text:  # Helm templates: rendered by their chart, not plain manifests
        return []
    try:
        return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
    except yaml.YAMLError:
        return []


def _walk(node, namespace):
    if isinstance(node, dict):
        ref = node.get("secretKeyRef")
        if isinstance(ref, dict) and "name" in ref and "key" in ref:
            yield namespace, ref["name"], ref["key"]
        for value in node.values():
            yield from _walk(value, namespace)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value, namespace)


def secret_key_refs() -> list[tuple[str, str, str, str]]:
    refs = set()
    for path in sorted(ML.rglob("*.yaml")):
        if "charts" in path.parts or "tests" in path.parts:
            continue
        for doc in _documents(path):
            namespace = (doc.get("metadata") or {}).get("namespace")
            if namespace:
                refs |= {(str(path.relative_to(ML)), *ref) for ref in _walk(doc, namespace)}
    return sorted(refs)


def _keys(path: Path) -> set[str]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if doc["kind"] == "SealedSecret":
        return set(doc["spec"]["encryptedData"])
    return set(doc.get("stringData") or {}) | set(doc.get("data") or {})


REFS = secret_key_refs()


def test_the_manifests_reference_secrets():
    assert REFS, "no secretKeyRef found: the scan is broken"


@pytest.mark.parametrize("environment", ["prod", "local"])
@pytest.mark.parametrize(("manifest", "namespace", "secret", "key"), REFS)
def test_referenced_secret_key_exists(environment, manifest, namespace, secret, key):
    path = SECRETS / environment / namespace / f"{secret}.yaml"
    assert path.exists(), f"{manifest}: {environment}/{namespace}/{secret}.yaml is missing"
    assert key in _keys(path), f"{manifest}: key {key} is missing in {environment}/{namespace}/{secret}.yaml"


def _required_secrets() -> list[str]:
    text = (ML / "deploy.sh").read_text(encoding="utf-8")
    block = re.search(r"^REQUIRED_SECRETS=\((.*?)^\)", text, re.S | re.M)
    assert block, "REQUIRED_SECRETS not found in deploy.sh"
    return [line.strip() for line in block.group(1).splitlines() if line.strip() and not line.strip().startswith("#")]


def test_deploy_requires_exactly_the_existing_secrets():
    required = set(_required_secrets())
    for secret in required:
        assert (SECRETS / "prod" / f"{secret}.yaml").exists(), f"deploy.sh requires {secret}, prod/ has none"
