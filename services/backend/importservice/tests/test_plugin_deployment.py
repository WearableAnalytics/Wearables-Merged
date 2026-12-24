"""Rendered contract of the plugin list, the plugin-base chart and examples/plugin-hello.

Uses nothing from the importservice, so that CI can run it alone (stage-checks.yml).
"""

import importlib.util
import json
import os
import re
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


FULL = {
    **ENTRY,
    "shortTitle": "Hello",
    "icon": "watch",
    "api": True,
    "configRoles": ["admin"],
    "exportRoles": ["admin", "researcher"],
    "dashboards": [
        {"id": "hello-overview", "title": "Overview", "description": "What does it show?", "days": 14, "sameScale": True},
        {"id": "hello-details", "title": "Details", "description": "And in detail?"},
        {"id": "hello-room", "title": "Room", "description": "How does it look?", "page": True},
        {"id": "hello-terms", "title": "Terms", "description": "What do the terms mean?", "icon": "book", "static": True},
    ],
    "clickhouse": "read",
}


def platform_chart(app, *entries, **values):
    """A platform chart with the values that its application gets from the plugin list."""
    documents = template(APPS, values={"plugins": list(entries), **values})
    spec = resource(documents, "Application", app)["spec"]["source"]
    files = [f"--values={ROOT / spec['path'] / f}" for f in spec["helm"]["valueFiles"]]
    release = spec["helm"].get("releaseName", app)
    return template(ROOT / spec["path"], *files, values=spec["helm"].get("valuesObject", {}), release=release)


def test_plugin_receives_the_ids_of_the_patient_dashboards_and_its_own_clickhouse_login():
    apps = {d["metadata"]["name"]: d["spec"] for d in added([FULL]) if d["kind"] == "Application"}
    platform = apps["hello"]["source"]["helm"]["valuesObject"]["platform"]
    server = yaml.safe_load((ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml").read_text())
    assert (platform["scopeId"], platform["datasetId"]) == (server["scopeId"], server["datasetId"])
    assert platform["clickhouse"]["user"] == "plugin_hello"
    assert platform["clickhouse"]["passwordSecret"] == {"name": "plugin-hello-clickhouse", "key": "password"}
    apps = {d["metadata"]["name"]: d["spec"] for d in added([ENTRY]) if d["kind"] == "Application"}
    assert "clickhouse" not in apps["hello"]["source"]["helm"]["valuesObject"]["platform"]


def test_dashboards_and_clickhouse_add_only_what_they_need_to_the_namespace():
    base, _ = installed(FULL)
    assert set(names(base)) - set(names(installed()[0])) == {
        ("Role", None, "dashboard-reader"),
        ("RoleBinding", None, "dashboard-reader"),
    }
    assert resource(base, "Role")["rules"] == [
        {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["get", "list", "watch"]}
    ]
    extra = resource(base, "NetworkPolicy")["spec"]["egress"][3:]
    assert [(e["to"][0]["namespaceSelector"]["matchLabels"], e["ports"][0]["port"]) for e in extra] == [
        ({"kubernetes.io/metadata.name": "clickhouse"}, 8443)
    ]


def test_grafana_collects_the_dashboards_of_plugins_that_have_some():
    documents = platform_chart("grafana-telemetry", FULL, {**ENTRY, "name": "other"})
    spec = resource(documents, "Deployment")["spec"]["template"]["spec"]
    grafana, sidecar = spec["containers"]
    assert {"name": "NAMESPACE", "value": "plugin-hello"} in sidecar["env"]
    # Only the sidecar can use the Kubernetes API, with the account that plugin-base allows.
    assert spec["automountServiceAccountToken"] is False
    assert "kube-api" not in [m["name"] for m in grafana["volumeMounts"]]
    subject = resource(installed(FULL)[0], "RoleBinding")["subjects"][0]
    assert (subject["name"], subject["namespace"]) == (spec["serviceAccountName"], "grafana-telemetry")
    assert resource(documents, "ServiceAccount", subject["name"])
    without = resource(platform_chart("grafana-telemetry", ENTRY), "Deployment")["spec"]["template"]["spec"]
    assert len(without["containers"]) == 1


@pytest.mark.parametrize("backend", ["influxdb", "clickhouse"])
def test_plugin_dashboards_always_open_in_the_clickhouse_grafana(backend):
    config = resource(platform_chart("grafana-proxy", FULL, telemetryBackend=backend), "ConfigMap")["data"]
    telemetry = config["GRAFANA_TELEMETRY_DASHBOARD_IDS"].split(",")
    assert {"hello-overview", "hello-overview-same-scale", "hello-details"} <= set(telemetry)
    assert not {"hello-details-same-scale", "hello-room"} & set(telemetry)
    standard = {"wearables-health-real", "wearables-six-min", "adgf864"}
    assert (standard <= set(telemetry)) == (backend == "clickhouse")
    assert (standard <= set(config["GRAFANA_ALLOWED_DASHBOARD_IDS"].split(","))) == (backend == "influxdb")


def test_bff_gets_the_list_and_restarts_when_it_changes():
    documents = platform_chart("wearables-bff", FULL)
    [plugin] = json.loads(resource(documents, "ConfigMap")["data"]["PLUGINS"])
    assert plugin == {k: FULL[k] for k in ("name", "title", "shortTitle", "icon", "revision", "api", "configRoles", "exportRoles", "dashboards", "clickhouse")}
    none = platform_chart("wearables-bff")
    assert "PLUGINS" not in resource(none, "ConfigMap")["data"]
    sums = [resource(d, "Deployment")["spec"]["template"]["metadata"]["annotations"]["checksum/config"] for d in (documents, none)]
    assert sums[0] != sums[1]
    assert "PLUGINS" not in resource(platform_chart("wearables-bff", {**FULL, "enabled": False}), "ConfigMap")["data"]


def test_bff_keeps_the_plugins_next_to_a_real_hospital_server():
    fhir = {"dummy": False, "baseUrl": "https://fhir.example.test/fhir", "caseIdSystem": "urn:case", "patientIdSystem": "urn:patient"}
    text = subprocess.run(
        ["helm", "template", "review", str(APPS), "-f", "-"], check=True, capture_output=True, text=True,
        input=yaml.safe_dump({"plugins": [FULL], "hospitalFhir": fhir}),
    ).stdout
    bff = next(part for part in text.split("\n---\n") if "path: gitops/apps/services/wearables-bff\n" in part)
    assert bff.count("valuesObject:") == 1  # YAML readers silently keep only one of two
    values = yaml.safe_load(bff)["spec"]["source"]["helm"]["valuesObject"]
    assert values["plugins"][0]["name"] == FULL["name"]
    assert values["env"]["FHIR_BASE_URL"] == fhir["baseUrl"]


def test_clickhouse_login_reads_only_the_view_of_its_plugin():
    documents = platform_chart("clickhouse-telemetry", FULL, {**ENTRY, "name": "other"})
    setup = resource(documents, "ConfigMap", "clickhouse-telemetry-setup")["data"]
    assert [k for k in setup if k.startswith("plugin-")] == ["plugin-hello.sql"]
    sql = setup["plugin-hello.sql"]
    assert "__" not in sql and "AND plugin = 'hello'" in sql
    # Inside the view, next to the table: a filter around the view would read the results of all patients.
    inner = sql.split("FROM analytics.derived_metrics FINAL")[1].split("\n)\n")[0]
    assert "AND ({patient:String} = 'all' OR patient_id = toUUIDOrNull({patient:String}))" in inner
    assert [line for line in sql.splitlines() if line.startswith("GRANT")] == [
        "GRANT SELECT ON analytics.plugin_hello TO plugin_hello;"
    ]
    job = resource(documents, "Job", "clickhouse-telemetry-setup")["spec"]["template"]["spec"]["containers"][0]
    password = next(e for e in job["env"] if e["name"] == "PLUGIN_0_PASSWORD")["valueFrom"]["secretKeyRef"]
    # A missing password must not stop the set-up of the platform's own logins.
    assert password == {"name": "plugin-hello-clickhouse", "key": "password", "optional": True}
    assert "name NOT IN ('', 'plugin_hello')" in job["args"][0]
    sources = resource(documents, "NetworkPolicy")["spec"]["ingress"][0]["from"]
    allowed = [s["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] for s in sources if "namespaceSelector" in s]
    assert allowed == ["importservice", "db-lord", "grafana-telemetry", "plugin-hello"]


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
        ({"api": {"port": 8080}}, "api must be true or false"),
        ({"clickhouse": "write"}, "the only value for clickhouse is read"),
        ({"exportRoles": ["admin"]}, "exportRoles needs api: true"),
        ({"api": True, "configRoles": ["everyone"]}, 'configRoles: unknown role "everyone"'),
        ({"dashboards": ["hello-overview"]}, "each dashboard is a map"),
        ({"dashboards": [{"id": "wearables-health-real", "title": "x", "description": "x"}]}, 'must start with "hello-"'),
        ({"dashboards": [{"id": "hello-" + "x" * 35, "title": "x", "description": "x"}]}, "at most 40"),
        ({"dashboards": [{"id": "hello-overview"}]}, "needs a title and a description"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x"}] * 2}, "is listed twice"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "days": 0}]}, "days must be at least 1"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "icon": "star"}]}, "icon must be"),
        ({"icon": "star"}, "plugin hello: icon must be one of"),
        ({"shortTitle": "Really too long"}, "shortTitle must have 1 to 14 characters"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "sameScale": "yes"}]}, "sameScale must be true or false"),
        ({"dashboards": [{"id": "hello-" + "x" * 24, "title": "x", "description": "x", "sameScale": True}]}, "at most 29 characters"),
        ({"api": True, "dashboards": [{"id": "hello-a", "title": "x", "description": "x", "page": "yes"}]}, "page must be true or false"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "page": True}]}, "page: true needs api: true"),
        ({"api": True, "dashboards": [{"id": "hello-a", "title": "x", "description": "x", "page": True, "days": 7}]}, "neither sameScale nor days"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "static": "yes"}]}, "static must be true or false"),
        ({"dashboards": [{"id": "hello-a", "title": "x", "description": "x", "static": True, "days": 7}]}, "static: true goes without"),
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


def test_prometheus_scrapes_the_metrics_ports_of_plugins_and_the_dashboard_uses_what_it_keeps():
    monitoring = ROOT / "gitops/apps/monitoring"
    config = resource(template(monitoring / "prometheus"), "ConfigMap")["data"]["prometheus.yml"]
    job = next(j for j in yaml.safe_load(config)["scrape_configs"] if j["job_name"] == "plugins")
    assert job["kubernetes_sd_configs"] == [{"role": "pod"}]
    keep = {r["source_labels"][0]: r["regex"] for r in job["relabel_configs"] if r.get("action") == "keep"}
    assert keep["__meta_kubernetes_namespace"] == "plugin-.+"
    assert keep["__meta_kubernetes_pod_container_port_name"] == "metrics"

    # Production installs Prometheus by script, not through Argo CD; the plugins' network rules must let it in
    script = (ROOT / "gitops/setup/setup-argo.sh").read_text().split('step "Prometheus"')[1]
    namespace = re.search(r"--namespace (\S+)", script).group(1)
    assert namespace in yaml.safe_load((BASE / "values.yaml").read_text())["networkPolicy"]["allowedNamespaces"]

    kept = re.compile(job["metric_relabel_configs"][0]["regex"])
    dashboard = json.loads((monitoring / "grafana/dashboards/plugins.json").read_text())
    queries = [t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])]
    families = {f for q in queries for f in re.findall(r"\b(?:kafka|jvm|plugin)_\w+(?=\{)", q)}
    assert families and not [f for f in families if not kept.fullmatch(f)]


@pytest.mark.parametrize("chart", [APPS, BASE, HELLO])
def test_charts_pass_lint(chart):
    result = subprocess.run([HELM, "lint", str(chart)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
