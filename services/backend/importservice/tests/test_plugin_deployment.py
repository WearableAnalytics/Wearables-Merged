"""Rendered contract of the plugin list, the plugin-base chart and examples/plugin-hello.

Uses nothing from the importservice, so that CI can run it alone (stage-checks.yml).
"""

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
APPS = ROOT / "gitops/setup/argocd/apps"
BASE = ROOT / "gitops/apps/platform/plugin-base"
HELLO = ROOT / "examples/plugin-hello"
FINALIZER = "resources-finalizer.argocd.argoproj.io"
HELM = os.getenv("HELM_BINARY") or shutil.which("helm")
pytestmark = pytest.mark.skipif(not HELM, reason="Helm 3+ is required for deployment contract checks")

ENTRY = {
    "name": "hello",
    "title": "Example plugin",
    "enabled": True,
    "repoURL": "https://github.com/WearableAnalytics/plugin-hello.git",
    "revision": "v0.1.0",
    "path": "deploy/chart",
    "topics": [
        {"name": "hello-config", "partitions": 1, "cleanup": "compact"},
        {"name": "hello-dlq", "partitions": 2, "retentionHours": 168},
    ],
    "internalTopics": True,
}


def template(chart, *arguments, values=None, release="review", success=True):
    command = [HELM, "template", release, str(chart), *arguments]
    if values is not None:
        command += ["-f", "-"]
    result = subprocess.run(
        command, input=json.dumps(values) if values is not None else None, capture_output=True, text=True, check=False
    )
    if not success:
        assert result.returncode != 0, "rendering should have failed"
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def names(documents):
    return sorted((d["kind"], d["metadata"].get("namespace"), d["metadata"]["name"]) for d in documents)


def resource(documents, kind, name=None):
    return next(d for d in documents if d["kind"] == kind and (name is None or d["metadata"]["name"] == name))


def added(plugins, **values):
    """What the plugin list adds to the applications of the platform."""
    before = names(template(APPS, values={"plugins": []}))
    documents = template(APPS, values={"plugins": plugins, **values})
    assert set(before) <= set(names(documents))
    return [d for d in documents if names([d])[0] not in before]


def installed(entry=ENTRY, **values):
    """Renders both charts of an entry with the values the applications pass on."""
    documents = added([entry], **values)
    apps = {d["metadata"]["name"]: d["spec"] for d in documents if d["kind"] == "Application"}
    name = entry["name"]
    base = template(
        BASE, values=apps[f"{name}-base"]["source"]["helm"]["valuesObject"], release=f"{name}-base"
    )
    hello = template(HELLO, values=apps[name]["source"]["helm"]["valuesObject"], release=name)
    return base, hello


def test_no_entry_and_a_disabled_entry_add_no_application():
    assert added([]) == []
    assert names(added([{**ENTRY, "enabled": False}])) == [("AppProject", "argocd", "plugin-hello")]


def test_example_entry_in_the_guide_installs_the_example():
    guide = (ROOT / "gitops/ADDING-A-PLUGIN.md").read_text()
    entry = yaml.safe_load(guide.split("```yaml\n")[1].split("```")[0])["plugins"][0]
    entry["revision"] = "0" * 40
    assert (ROOT / entry["path"] / "Chart.yaml").is_file()
    base, hello = installed(entry)
    assert resource(base, "KafkaTopic") and resource(hello, "Deployment")


def test_plugins_in_git_render():
    """Catches a broken entry in the committed list before it reaches Argo CD."""
    for document in template(APPS):
        if document["kind"] == "Application" and document["metadata"]["name"].endswith("-base"):
            template(BASE, values=document["spec"]["source"]["helm"]["valuesObject"])
    assert not [d for d in template(APPS, "-f", str(APPS / "values-local.yaml")) if d["kind"] == "AppProject"]


def test_one_entry_adds_exactly_the_project_and_two_applications():
    documents = added([ENTRY])
    assert names(documents) == [
        ("AppProject", "argocd", "plugin-hello"),
        ("Application", "argocd", "hello"),
        ("Application", "argocd", "hello-base"),
    ]
    base = resource(documents, "Application", "hello-base")
    assert base["spec"]["project"] == "default"
    assert base["spec"]["source"]["path"] == str(BASE.relative_to(ROOT))
    assert base["spec"]["source"]["targetRevision"] == "main"
    assert "CreateNamespace=true" in base["spec"]["syncPolicy"]["syncOptions"]
    plugin = resource(documents, "Application", "hello")
    assert plugin["spec"]["project"] == "plugin-hello"
    source = plugin["spec"]["source"]
    assert [source[key] for key in ("repoURL", "targetRevision", "path")] == [
        ENTRY[key] for key in ("repoURL", "revision", "path")
    ]
    for application in (base, plugin):
        assert application["spec"]["destination"]["namespace"] == "plugin-hello"


def test_switching_off_removes_workloads_but_never_topics():
    """Production sets deleteResources: false; without the finalizer the pods would stay."""
    for application in (d for d in added([ENTRY]) if d["kind"] == "Application"):
        assert application["metadata"]["finalizers"] == [FINALIZER]
    base, _ = installed()
    for topic in (d for d in base if d["kind"] == "KafkaTopic"):
        assert topic["metadata"]["annotations"]["argocd.argoproj.io/sync-options"] == "Prune=false,Delete=false"


def test_project_keeps_plugin_charts_in_their_namespace():
    project = resource(added([ENTRY]), "AppProject")
    assert project["metadata"]["finalizers"] == [FINALIZER]
    spec = project["spec"]
    assert spec["sourceRepos"] == [ENTRY["repoURL"]]
    assert [d["namespace"] for d in spec["destinations"]] == ["plugin-hello"]
    assert spec["clusterResourceWhitelist"] == []
    allowed = {(rule["group"], rule["kind"]) for rule in spec["namespaceResourceWhitelist"]}
    assert not {kind for _, kind in allowed} & {"*", "Secret", "NetworkPolicy", "ResourceQuota", "LimitRange", "RoleBinding"}
    _, hello = installed()
    groups = {(d["apiVersion"].rpartition("/")[0], d["kind"]) for d in hello}
    assert groups <= allowed


def test_each_plugin_has_its_own_project():
    other = {**ENTRY, "name": "other", "repoURL": "https://github.com/WearableAnalytics/other.git"}
    documents = added([ENTRY, other])
    for entry in (ENTRY, other):
        project = resource(documents, "AppProject", f"plugin-{entry['name']}")["spec"]
        assert resource(documents, "Application", entry["name"])["spec"]["project"] == f"plugin-{entry['name']}"
        assert project["sourceRepos"] == [entry["repoURL"]]
        assert [d["namespace"] for d in project["destinations"]] == [f"plugin-{entry['name']}"]


def test_base_chart_creates_exactly_the_expected_resources():
    base, _ = installed()
    assert names(base) == [
        ("KafkaTopic", "kafka", "hello-config"),
        ("KafkaTopic", "kafka", "hello-dlq"),
        ("KafkaUser", "kafka", "plugin-hello"),
        ("LimitRange", None, "plugin-default"),
        ("NetworkPolicy", None, "plugin-default"),
        ("ResourceQuota", None, "plugin-default"),
    ]
    config = resource(base, "KafkaTopic", "hello-config")["spec"]["config"]
    assert config["cleanup.policy"] == "compact" and "retention.ms" not in config
    dlq = resource(base, "KafkaTopic", "hello-dlq")["spec"]
    assert dlq["config"]["retention.ms"] == 7 * 24 * 3600 * 1000
    assert (dlq["partitions"], dlq["replicas"]) == (2, 3)


def test_network_rules_open_only_dns_and_the_kafka_login_listener():
    base, _ = installed()
    spec = resource(base, "NetworkPolicy")["spec"]
    assert spec["podSelector"] == {} and spec["policyTypes"] == ["Ingress", "Egress"]
    callers = [p["namespaceSelector"]["matchLabels"] for p in spec["ingress"][0]["from"] if "namespaceSelector" in p]
    assert [c["kubernetes.io/metadata.name"] for c in callers] == ["wearables-bff", "prometheus"]
    inside, dns, kafka = spec["egress"]
    assert inside["to"] == [{"podSelector": {}}]
    assert {p["port"] for p in dns["ports"]} == {53}
    listener = yaml.safe_load((ROOT / "gitops/apps/platform/kafka/values.yaml").read_text())["telemetry"]["listener"]
    assert [p["port"] for p in kafka["ports"]] == [listener["port"]]


def test_kafka_rights_are_rendered_only_with_authorization():
    base, _ = installed()
    assert "authorization" not in resource(base, "KafkaUser")["spec"]
    base, _ = installed(kafkaAuthorization=True)
    rights = {
        (a["resource"]["type"], a["resource"]["name"], a["resource"].get("patternType", "literal")): a["operations"]
        for a in resource(base, "KafkaUser")["spec"]["authorization"]["acls"]
    }
    assert rights == {
        ("topic", "wearables-telemetry-v1", "literal"): ["Read"],
        ("topic", "wearables-derived-v1", "literal"): ["Write"],
        ("topic", "hello-", "prefix"): ["Read", "Write"],
        ("group", "plugin-hello", "literal"): ["Read"],
        ("group", "plugin-hello-", "prefix"): ["Read"],
        ("topic", "plugin-hello-", "prefix"): ["Read", "Write", "Create", "Delete", "DescribeConfigs"],
    }
    base, _ = installed({**ENTRY, "internalTopics": False}, kafkaAuthorization=True)
    acls = resource(base, "KafkaUser")["spec"]["authorization"]["acls"]
    assert "plugin-hello-" not in [a["resource"]["name"] for a in acls if a["resource"]["type"] == "topic"]


def test_authorization_switch_matches_the_kafka_chart():
    kafka = yaml.safe_load((ROOT / "gitops/apps/platform/kafka/values.yaml").read_text())["kafka"]
    switch = yaml.safe_load((APPS / "values.yaml").read_text())["kafkaAuthorization"]
    assert switch == bool(kafka.get("authorization"))


def test_example_uses_the_login_from_the_platform_and_no_secret_is_rendered():
    base, hello = installed()
    assert not [d for d in base + hello if d["kind"] == "Secret"]
    password = resource(base, "KafkaUser")["spec"]["authentication"]["password"]["valueFrom"]["secretKeyRef"]
    pod = resource(hello, "Deployment")["spec"]["template"]["spec"]
    env = {entry["name"]: entry for entry in pod["containers"][0]["env"]}
    assert env["KAFKA_PASSWORD"]["valueFrom"]["secretKeyRef"] == password
    assert env["KAFKA_USERNAME"]["value"] == resource(base, "KafkaUser")["metadata"]["name"]
    assert env["KAFKA_BOOTSTRAP_SERVERS"]["value"].endswith(":9095")
    ca = next(v["configMap"]["name"] for v in pod["volumes"] if v["name"] == "kafka-ca")
    assert ca == yaml.safe_load((ROOT / "gitops/apps/platform/internal-ca/values.yaml").read_text())["name"]
    assert "set by the platform" in template(HELLO, success=False)


def test_example_sends_one_status_per_patient_and_day():
    spec = importlib.util.spec_from_file_location("hello", HELLO / "files/hello.py")
    hello = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hello)
    day = 20_000 * hello.DAY_NS
    ids = {"scope_id": "s", "dataset_id": "d", "patient_id": "p"}
    events = [{"schema_version": 1, **ids, "storage_time_ns": day + offset} for offset in (5, 5, 9, hello.DAY_NS)]
    payloads = [json.dumps(event).encode() for event in events]
    payloads += [b"not json", b"[]", json.dumps({**events[0], "schema_version": 2}).encode()]
    messages = hello.status_messages(payloads, "hello", "0.1.0", now_ns=day + 1)
    # Format: gitops/apps/platform/clickhouse-telemetry/derived-message.md
    assert messages[0] == {
        "schema_version": 1,
        **ids,
        "plugin": "hello",
        "plugin_version": "0.1.0",
        "kind": "status",
        "analysis_id": "hello",
        "metric": "data_received",
        "label": "",
        "window_start_ns": day,
        "window_end_ns": day + hello.DAY_NS,
        "computed_at_ns": day + 1,
        "unit": "",
        "attributes": {},
    }
    assert [m["window_start_ns"] for m in messages] == [day, day + hello.DAY_NS]


def test_fields_for_later_steps_change_nothing():
    later = {
        "api": {"port": 8080},
        "configRoles": ["admin"],
        "exportRoles": ["admin"],
        "dashboards": ["hello-overview"],
        "clickhouse": "read",
    }
    assert added([{**ENTRY, **later}]) == added([ENTRY])


@pytest.mark.parametrize(
    "change,message",
    [
        ({"name": "Hello"}, 'name "Hello" must be'),
        ({"name": "hello-"}, 'name "hello-" must be'),
        ({"name": "h" * 40}, "must be 2 to 39"),
        ({"name": None}, 'name "" must be'),
        ({"name": "wearables-telemetry"}, "are reserved"),
        ({"name": "plugin"}, "are reserved"),
        ({"name": "plugin-hello"}, "are reserved"),
        ({"name": "kafka"}, "already has an application named kafka"),
        ({"title": None}, "plugin hello: title is required"),
        ({"revision": None}, "plugin hello: revision is required"),
        ({"revision": 1.2}, "plugin hello: revision is required and must be a string"),
        ({"revision": "main"}, 'revision must be a version tag (v1.2.3) or a full commit SHA, got "main"'),
        ({"revision": "HEAD"}, 'got "HEAD"'),
        ({"revision": "v1.*"}, 'got "v1.*"'),
        ({"revision": "a1b2c3d"}, 'got "a1b2c3d"'),
        ({"repoURL": "https://github.com/someone/plugin-hello.git"}, "repoURL must be"),
        ({"repoURL": "https://github.com/WearableAnalytics/../someone/x.git"}, "repoURL must be"),
        ({"repoURL": "https://github.com.example.org/WearableAnalytics/x.git"}, "repoURL must be"),
        ({"path": "../chart"}, "path must be a directory inside"),
        ({"enabled": "false"}, "enabled must be true or false"),
        ({"enable": False}, 'unknown field "enable"'),
    ],
)
def test_invalid_entries_fail_with_a_clear_message(change, message):
    # A disabled entry is checked too.
    for entry in ({**ENTRY, **change}, {**ENTRY, "enabled": False, **change}):
        assert message in template(APPS, values={"plugins": [entry]}, success=False)


@pytest.mark.parametrize(
    "first,second,message",
    [
        ("hello", "hello", "listed twice"),
        ("chrono", "chrono-wear", "must not start with the other"),
        ("hello-base", "hello", "must not start with the other"),
    ],
)
def test_names_that_would_share_topics_or_rights_fail(first, second, message):
    entries = [{**ENTRY, "name": name, "topics": []} for name in (first, second)]
    assert message in template(APPS, values={"plugins": entries}, success=False)


def test_similar_names_without_a_shared_prefix_are_accepted():
    entries = [{**ENTRY, "name": name, "topics": []} for name in ("chrono-wear", "chrono-icu", "chronos")]
    assert len([d for d in added(entries) if d["kind"] == "Application"]) == 6


@pytest.mark.parametrize(
    "topic,message",
    [
        ({"name": "wearables-lp", "partitions": 1, "retentionHours": 1}, 'must start with "hello-"'),
        ({"name": "hello-a"}, "needs partitions"),
        ({"name": "hello-a", "partitions": 1}, "needs retentionHours"),
        ({"name": "hello-a", "partitions": 1, "cleanup": "none"}, "cleanup must be delete or compact"),
        ({"name": "hello-a", "partitions": 1, "cleanup": "compact", "retentionHours": 1}, "has no effect"),
        ({"name": "hello-a", "partitions": 1, "retentionHours": 1, "replicas": 1}, 'unknown field "replicas"'),
    ],
)
def test_invalid_topics_fail_with_a_clear_message(topic, message):
    assert message in template(BASE, values={"name": "hello", "topics": [topic]}, success=False)


@pytest.mark.parametrize("chart", [APPS, BASE, HELLO])
def test_charts_pass_lint(chart):
    result = subprocess.run([HELM, "lint", str(chart)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
