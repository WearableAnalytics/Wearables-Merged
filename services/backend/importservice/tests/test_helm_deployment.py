"""Rendered deployment contracts across importer, mapper and Kafka charts."""

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest
import yaml

from app.config import Settings

ROOT = Path(__file__).resolve().parents[4]
HELM = os.getenv("HELM_BINARY") or shutil.which("helm")
pytestmark = pytest.mark.skipif(not HELM, reason="Helm 3+ is required for deployment contract checks")


def render(chart, *arguments, image=True, success=True):
    command = [HELM, "template", "review", str(ROOT / "gitops/apps" / chart)]
    if image:
        command += ["--set", "image.tag=review-commit"]
    result = subprocess.run(command + list(arguments), capture_output=True, text=True, check=False)
    if not success:
        assert result.returncode != 0
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def resource(documents, kind, name=None):
    return next(d for d in documents if d["kind"] == kind and (name is None or d["metadata"]["name"] == name))


def container(document):
    return document["spec"]["template"]["spec"]["containers"][0]


def test_importer_runtime_configuration_matches_application_and_exposes_no_secrets(monkeypatch):
    documents = render("services/importservice")
    config = resource(documents, "ConfigMap")["data"]
    for key, value in config.items():
        assert isinstance(value, str)
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("INGEST_DATABASE_URL", "postgresql://example/ingestion")
    monkeypatch.setenv("JWT_SECRET", "synthetic-test-" + "x" * 32)
    monkeypatch.setenv("INGEST_ARCHIVE_KEY", base64.b64encode(b"a" * 32).decode())
    monkeypatch.setenv("INGEST_SIGNING_KEY", base64.b64encode(b"s" * 32).decode())
    Settings().validate()
    deploy = resource(documents, "Deployment")
    runtime = container(deploy)
    assert runtime["readinessProbe"]["httpGet"]["path"] == "/ready"
    assert runtime["livenessProbe"]["httpGet"]["path"] == "/health"
    references = {entry["name"]: entry["valueFrom"]["secretKeyRef"] for entry in runtime["env"]}
    required = {"JWT_SECRET", "INGEST_DATABASE_URL", "INGEST_ARCHIVE_KEY", "INGEST_SIGNING_KEY", "INFLUXDB_TOKEN"}
    assert required <= references.keys()
    assert required.isdisjoint(config)
    assert not any(d["kind"] == "Secret" for d in documents)
    assert not deploy["spec"]["template"]["spec"]["automountServiceAccountToken"]


def test_migration_runs_before_install_upgrade_with_separate_database_authority():
    documents = render("services/importservice")
    runtime, job = resource(documents, "Deployment"), resource(documents, "Job")
    annotations = job["metadata"]["annotations"]
    assert annotations["helm.sh/hook"] == "pre-install,pre-upgrade"
    migration = container(job)
    assert migration["image"] == container(runtime)["image"]
    assert migration["command"] == ["python", "-m", "app.migrate"]
    assert {entry["name"] for entry in migration["env"]} == {"INGEST_DATABASE_URL", "INGEST_RUNTIME_ROLE"}
    runtime_ref = next(e for e in container(runtime)["env"] if e["name"] == "INGEST_DATABASE_URL")
    migration_ref = next(e for e in migration["env"] if e["name"] == "INGEST_DATABASE_URL")
    assert runtime_ref["valueFrom"]["secretKeyRef"]["name"] != migration_ref["valueFrom"]["secretKeyRef"]["name"]
    assert "must differ" in render(
        "services/importservice", "--set", "migration.secretName=importservice-ingestion", success=False
    )


def test_mapper_and_importer_share_signing_and_results_contract_without_archive_access():
    importer = render("services/importservice")
    mapper = render("services/mapper-validator")
    worker = container(resource(mapper, "Deployment"))
    env = resource(mapper, "ConfigMap", "mapper-app-env-config")["data"]
    signing = next(e for e in worker["env"] if e["name"] == "INGEST_SIGNING_KEY")
    sender_signing = next(
        e for e in container(resource(importer, "Deployment"))["env"] if e["name"] == "INGEST_SIGNING_KEY"
    )
    assert signing == sender_signing
    assert {e["name"] for e in worker["env"]} == {"INGEST_SIGNING_KEY"}
    topics = resource(importer, "ConfigMap")["data"]
    assert env["RESULTS_TOPIC"] == topics["KAFKA_RESULTS_TOPIC"]
    assert env["INPUT_TOPIC"] == topics["KAFKA_TOPIC"]
    assert env["OUTPUT_TOPIC"] == topics["KAFKA_OUTPUT_TOPIC"]
    kafka = render("platform/kafka", image=False)
    result_topic = resource(kafka, "KafkaTopic", env["RESULTS_TOPIC"])
    assert result_topic["spec"]["replicas"] == 3
    assert result_topic["spec"]["partitions"] == 30


def test_deployed_mapping_preserves_separate_participant_and_collector():
    render("services/mapper-validator")
    mapping = yaml.safe_load(
        (ROOT / "services/backend/fhir-mapper-validator/config/mapping.yaml").read_text()
    )
    fields = {f["target"]: f for f in mapping["metadata"]["fields"]}
    assert fields["subject.reference"]["rawSource"] == "participantId"
    assert fields["device.display"]["rawSource"] == "deviceInfo.deviceId"
    assert fields["device.display"]["lineProtocol"]["name"] == "source-device-id"


@pytest.mark.parametrize("chart", ["services/importservice", "services/mapper-validator"])
def test_default_images_preserve_argocd_latest_always_policy(chart):
    documents = render(chart, image=False)
    runtime = container(resource(documents, "Deployment"))
    assert runtime["image"].endswith(":latest")
    assert runtime["imagePullPolicy"] == "Always"
    if "importservice" in chart:
        assert container(resource(documents, "Job"))["image"] == runtime["image"]
        assert container(resource(documents, "Job"))["imagePullPolicy"] == "Always"


@pytest.mark.parametrize("chart", ["services/importservice", "services/mapper-validator"])
def test_images_still_support_pinned_tags_digests_and_reject_empty_selectors(chart):
    pinned = container(resource(render(chart), "Deployment"))
    assert pinned["image"].endswith(":review-commit")
    assert "Set image.tag" in render(chart, "--set", "image.tag=", image=False, success=False)
    digest = "sha256:" + "a" * 64
    documents = render(chart, "--set", "image.digest=" + digest, image=False)
    assert container(resource(documents, "Deployment"))["image"].endswith("@" + digest)


def test_bff_uses_existing_secret_without_embedded_credentials_and_keeps_browser_security():
    documents = render("services/wearables-bff", image=False)
    assert not any(d["kind"] == "Secret" for d in documents)
    runtime = container(resource(documents, "Deployment"))
    assert runtime["image"].endswith(":latest")
    assert runtime["imagePullPolicy"] == "Always"
    assert {"secretRef": {"name": "wearables-bff-secrets"}} in runtime["envFrom"]
    config = resource(documents, "ConfigMap")["data"]
    assert config["COOKIE_SECURE"] == "true"
    for key in ("BACKEND_URL", "FRONTEND_REDIRECT_URL", "FRONTEND_ORIGINS"):
        assert config[key].startswith("https://")
    for key in (
        "JWT_SECRET",
        "CONTROL_WRITE_TOKEN",
        "API_TOKEN_SERVICE_TOKEN",
        "DATABASE_OPERATOR_TOKEN",
        "BREVO_API_KEY",
    ):
        assert key not in config


def test_operator_configured_bff_chart_starts_in_production_with_email_disabled():
    documents = render("services/wearables-bff", image=False)
    bff = ROOT / "services/backend/wearables-bff"
    environment = {
        **os.environ,
        **resource(documents, "ConfigMap")["data"],
        "BREVO_API_KEY": "disabled",
        "JWT_SECRET": "synthetic-rendered-production-jwt-at-least-32",
        "CONTROL_WRITE_TOKEN": "synthetic-rendered-control-writer",
        "API_TOKEN_SERVICE_TOKEN": "synthetic-rendered-api-token-service",
        "DATABASE_OPERATOR_TOKEN": "synthetic-rendered-database-operator-32",
        "ALLOW_DEV_AUTH_BYPASS": "false",
    }
    script = (
        "const {config}=await import('./src/config.ts');"
        "console.log(JSON.stringify({production:config.isProduction,"
        "email:config.emailDeliveryEnabled,secureCookie:config.cookieSecure,bypass:config.devAuthBypass,"
        "operatorLog:config.operatorMagicLinkLogging,proofTtl:config.magicLinkExpirySeconds}));"
    )
    result = subprocess.run(
        ["node", "--import", "tsx", "--input-type=module", "-e", script],
        cwd=bff,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "production": True,
        "email": False,
        "secureCookie": True,
        "bypass": False,
        "operatorLog": True,
        "proofTtl": 300,
    }


def test_grafana_chart_can_wire_current_account_authority():
    documents = render(
        "monitoring/grafana-proxy", "--set", "session.authApiUrl=https://authority.example.test/api/me", image=False
    )
    assert resource(documents, "ConfigMap")["data"]["AUTH_API_URL"] == "https://authority.example.test/api/me"


@pytest.mark.parametrize("chart", ["services/importservice", "services/mapper-validator"])
def test_configuration_changes_trigger_rollout(chart):
    first = resource(render(chart), "Deployment")["spec"]["template"]["metadata"]["annotations"]
    option = "env.KAFKA_RESULTS_TOPIC=other-results" if "importservice" in chart else "envs.resultsTopic=other-results"
    second = resource(render(chart, "--set", option), "Deployment")["spec"]["template"]["metadata"]["annotations"]
    assert first["checksum/config"] != second["checksum/config"]


@pytest.mark.parametrize(
    "chart,key",
    [
        ("services/importservice", "KAFKA_SECURITY_JSON"),
        ("services/mapper-validator", "KAFKA_SECURITY_PROPERTIES_JSON"),
    ],
)
def test_kafka_transport_credentials_are_secret_references(chart, key):
    deploy = resource(render(chart, "--set", "kafkaSecuritySecret.name=kafka-transport"), "Deployment")
    entry = next(e for e in container(deploy)["env"] if e["name"] == key)
    assert entry["valueFrom"]["secretKeyRef"] == {"name": "kafka-transport", "key": key}


def test_grafana_proxy_wires_current_authority_over_explicit_private_http():
    documents = render("monitoring/grafana-proxy", image=False)
    config = resource(documents, "ConfigMap")["data"]
    assert config["AUTH_API_URL"] == "http://wearables-bff.wearables-bff.svc.cluster.local:3001/api/me"
    assert config["ALLOW_PRIVATE_AUTHORITY_HTTP"] == "true"


def render_clickhouse(*arguments, success=True):
    return render("platform/clickhouse-telemetry", *arguments, image=False, success=success)


GRAFANA_CATALOG = (
    "grafanaCatalog.secretName=clickhouse-grafana-catalog,grafanaCatalog.postgresCAConfigMapName=ca,"
    "grafanaCatalog.postgresHost=pg.example.svc,grafanaCatalog.database=catalog"
)


def render_clickhouse_with_migrations(tmp_path, files, *arguments, success=True):
    chart = tmp_path / "clickhouse-telemetry"
    shutil.copytree(ROOT / "gitops/apps/platform/clickhouse-telemetry", chart)
    for name, sql in files.items():
        (chart / "sql/migrations" / name).write_text(sql)
    command = [HELM, "template", "review", str(chart), *arguments]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if not success:
        assert result.returncode != 0
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def test_clickhouse_migrations_run_before_setup_with_ids_substituted(tmp_path):
    files = {"001_example.sql": "SELECT '__SCOPE_UUID__', '__DATASET_UUID__';\n"}
    documents = render_clickhouse_with_migrations(tmp_path, files, "--set", "scopeId=s1,datasetId=d1")
    job = resource(documents, "Job", "review-migrate")
    setup = resource(documents, "Job", "review-setup")
    hooks = job["metadata"]["annotations"]
    assert hooks["helm.sh/hook"] == setup["metadata"]["annotations"]["helm.sh/hook"]
    assert int(hooks["helm.sh/hook-weight"]) < int(setup["metadata"]["annotations"].get("helm.sh/hook-weight", 0))
    data = resource(documents, "ConfigMap", "review-migrations")["data"]
    assert data["001_example.sql"] == "SELECT 's1', 'd1';\n"
    script = data["migrate.sh"]
    assert "Applied migration $version was changed" in script
    assert "EXISTS TABLE analytics.receipt_index" in script


def test_clickhouse_migrations_need_ids_and_ordered_names(tmp_path):
    needs_ids = render_clickhouse_with_migrations(
        tmp_path / "a", {"001_x.sql": "SELECT '__SCOPE_UUID__'"}, success=False
    )
    assert "set scopeId for migration 001_x" in needs_ids
    bad_name = render_clickhouse_with_migrations(tmp_path / "b", {"later.sql": "SELECT 1"}, success=False)
    assert 'invalid migration name "later"' in bad_name


def test_clickhouse_migrations_read_the_configured_kafka_broker():
    documents = render_clickhouse("--set", "kafkaBroker=broker.example:9095")
    migrations = resource(documents, "ConfigMap", "review-migrations")["data"]
    assert "kafka_broker_list = 'broker.example:9095'" in migrations["001_derived.sql"]
    assert "kafka:9092" not in "".join(migrations.values())


def test_clickhouse_new_and_existing_volumes_get_the_same_tables():
    sql = ROOT / "gitops/apps/platform/clickhouse-telemetry/sql"
    assert (sql / "init/004_derived.sql").read_text() == (sql / "migrations/001_derived.sql").read_text()
    assert (sql / "init/005_readings.sql").read_text() == (sql / "migrations/012_readings.sql").read_text()
    # The migration also creates what the first two init files have for it.
    migration = (sql / "migrations/013_readings_feed.sql").read_text()
    assert (sql / "init/006_readings_feed.sql").read_text() in migration
    base = (sql / "init/001_telemetry.sql").read_text().split("\n\n")
    assert base[1] in migration
    assert (sql / "init/007_kafka.sql").read_text().split("\n\n")[-1] in migration
    assert base[3] in (sql / "migrations/014_stop_old_tables.sql").read_text()


def test_grafana_shows_plugin_results_with_the_access_rules_of_telemetry():
    sql = (ROOT / "gitops/apps/platform/clickhouse-telemetry/sql/grafana.sql").read_text()
    rules = {}
    for view, alias in (("grafana_telemetry", "p"), ("grafana_derived", "d")):
        body = sql.split(f"VIEW analytics.{view}\n")[1].split(";")[0]
        assert body.startswith("DEFINER = CURRENT_USER SQL SECURITY DEFINER AS")
        # Compared without line breaks: grafana_derived has the rules in a subquery.
        rules[view] = " ".join(body.split("WHERE", 1)[1].replace(f" {alias}.", " ").split())
        assert f"GRANT SELECT ON analytics.{view} TO telemetry_grafana_read" in sql
    assert f"{rules['grafana_telemetry']} ) WHERE kind NOT IN" in rules["grafana_derived"]


def test_grafana_views_without_a_patient_are_for_staff_and_name_nobody():
    sql = (ROOT / "gitops/apps/platform/clickhouse-telemetry/sql/grafana.sql").read_text()
    for view in ("grafana_plugin_changes", "grafana_plugin_load"):
        body = sql.split(f"VIEW analytics.{view}\n")[1].split(";")[0]
        assert body.startswith("DEFINER = CURRENT_USER SQL SECURITY DEFINER AS")
        assert "viewer IN (SELECT user_id FROM analytics.grafana_staff WHERE user_id = viewer)" in body
        assert "scope_id = toUUID('__SCOPE_UUID__')" in body and "dataset_id = toUUID('__DATASET_UUID__')" in body
        assert "changed_by" not in body and "patient_id AS" not in body
        assert f"GRANT SELECT ON analytics.{view} TO telemetry_grafana_read" in sql


def test_admin_dashboards_exist_and_are_not_offered_to_everyone():
    config = resource(render_backend("monitoring/grafana-proxy", "clickhouse"), "ConfigMap")["data"]
    ids = set(config["GRAFANA_ADMIN_DASHBOARD_IDS"].split(","))
    chart = ROOT / "gitops/apps/monitoring/grafana"
    provisioned = {json.loads(path.read_text())["uid"] for folder in ("dashboards", "telemetry-dashboards") for path in (chart / folder).glob("*.json")}
    assert ids == {"plugin-load", "platform-plugins"} and ids <= provisioned
    assert not ids & set((config["GRAFANA_TELEMETRY_DASHBOARD_IDS"] + "," + config["GRAFANA_ALLOWED_DASHBOARD_IDS"]).split(","))


def test_plugin_results_topic_matches_the_clickhouse_reader():
    sql = (ROOT / "gitops/apps/platform/clickhouse-telemetry/sql/init/004_derived.sql").read_text()
    documents = render("platform/kafka", "--set", "kafka.authorization.type=simple", image=False)
    assert resource(documents, "KafkaTopic", "wearables-derived-v1")["spec"]["replicas"] == 3
    acls = resource(documents, "KafkaUser", "telemetry-sink")["spec"]["authorization"]["acls"]
    readable = {(acl["resource"]["type"], acl["resource"]["name"]) for acl in acls}
    for kind, setting in (("topic", "kafka_topic_list"), ("group", "kafka_group_name")):
        name = sql.split(f"{setting} = '")[1].split("'")[0]
        assert (kind, name) in readable


def test_clickhouse_migration_job_gets_every_migration_file():
    documents = render_clickhouse()
    data = resource(documents, "ConfigMap", "review-migrations")["data"]
    files = (ROOT / "gitops/apps/platform/clickhouse-telemetry/sql/migrations").glob("*.sql")
    assert {name for name in data if name.endswith(".sql")} == {path.name for path in files}
    assert resource(documents, "Job", "review-migrate")


def test_clickhouse_compose_and_helm_share_the_initial_schema():
    compose = ROOT / "deploy/local/docker-compose.yml"
    volumes = yaml.safe_load(compose.read_text())["services"]["clickhouse"]["volumes"]
    source = next(volume.split(":")[0] for volume in volumes if ":/docker-entrypoint-initdb.d:" in volume)
    expected = {path.name: path.read_text().strip() for path in (compose.parent / source).glob("*.sql")}
    assert set(expected) == {"001_telemetry.sql", "003_readers.sql", "004_derived.sql",
                             "005_readings.sql", "006_readings_feed.sql", "007_kafka.sql"}
    documents = render_clickhouse("--set", "kafkaBroker=kafka:9092")
    data = resource(documents, "ConfigMap", "review-sql")["data"]
    assert {name: sql.strip() for name, sql in data.items() if name.endswith(".sql")} == expected


CLICKHOUSE_CONFIG = {
    "logs.xml": "/etc/clickhouse-server/config.d/logs.xml",
    "kafka-inserts.xml": "/etc/clickhouse-server/users.d/kafka-inserts.xml",
}


def test_clickhouse_compose_and_helm_share_the_server_config():
    chart = ROOT / "gitops/apps/platform/clickhouse-telemetry/config"
    documents = render_clickhouse("--set", "kafkaBroker=kafka:9092")
    data = resource(documents, "ConfigMap", "review-sql")["data"]
    mounts = {m["mountPath"]: m.get("subPath") for m in container(resource(documents, "StatefulSet"))["volumeMounts"]}
    compose = ROOT / "deploy/local/docker-compose.yml"
    volumes = yaml.safe_load(compose.read_text())["services"]["clickhouse"]["volumes"]
    for name, target in CLICKHOUSE_CONFIG.items():
        assert data[name].strip() == (chart / name).read_text().strip()
        assert mounts[target] == name
        assert f"../../gitops/apps/platform/clickhouse-telemetry/config/{name}:{target}:ro" in volumes


def test_clickhouse_system_logs_expire_and_long_backfills_do_not_block_kafka():
    config = ElementTree.parse(ROOT / "gitops/apps/platform/clickhouse-telemetry/config/logs.xml").getroot()
    assert config.findtext("logger/level") == "information"
    logs = [element for element in config if element.tag.endswith("_log")]
    assert {"query_log", "trace_log", "text_log", "metric_log", "part_log"} <= {e.tag for e in logs}
    assert all(e.findtext("ttl") == "event_date + INTERVAL 30 DAY DELETE" for e in logs)
    profile = ElementTree.parse(ROOT / "gitops/apps/platform/clickhouse-telemetry/config/kafka-inserts.xml").getroot()
    assert profile.findtext("profiles/default/throw_on_max_partitions_per_insert_block") == "0"


def test_clickhouse_grafana_setup_runs_after_install_and_upgrade_with_ids_substituted():
    documents = render_clickhouse(
        "--set",
        "scopeId=10000000-0000-4000-8000-000000000001,datasetId=10000000-0000-4000-8000-000000000002",
        "--set",
        GRAFANA_CATALOG,
    )
    job = resource(documents, "Job", "review-setup")
    assert job["metadata"]["annotations"]["helm.sh/hook"] == "post-install,post-upgrade"
    data = resource(documents, "ConfigMap", "review-setup")["data"]
    assert "__SCOPE_UUID__" not in data["grafana.sql"]
    assert "GRANT SELECT ON analytics.grafana_viewable_patients TO telemetry_grafana_read" in data["grafana.sql"]
    assert "10000000-0000-4000-8000-000000000002" in data["grafana.sql"]
    assert "--queries-file /setup/users.sql /setup/grafana.sql" in container(job)["args"][0]
    assert "verificationMode>strict" in data["client.xml"]
    assert not job["spec"]["template"]["spec"]["automountServiceAccountToken"]


def test_clickhouse_grafana_setup_requires_ids():
    assert "set scopeId for Grafana" in render_clickhouse("--set", GRAFANA_CATALOG, success=False)
    assert "set datasetId for Grafana" in render_clickhouse(
        "--set", GRAFANA_CATALOG + ",scopeId=10000000-0000-4000-8000-000000000001", success=False
    )


def test_clickhouse_sets_up_only_telemetry_logins_without_the_grafana_catalog():
    documents = render_clickhouse()
    data = resource(documents, "ConfigMap", "review-setup")["data"]
    assert set(data) == {"users.sql", "client.xml"}
    assert "/setup/grafana.sql" not in container(resource(documents, "Job", "review-setup"))["args"][0]


def test_clickhouse_grafana_setup_reads_the_catalog_and_login_credentials():
    documents = render_clickhouse(
        "--set",
        GRAFANA_CATALOG,
        "--set",
        "scopeId=10000000-0000-4000-8000-000000000001,datasetId=10000000-0000-4000-8000-000000000002",
    )
    job = resource(documents, "Job", "review-setup")
    assert {
        "name": "TELEMETRY_GRAFANA_PASSWORD",
        "valueFrom": {"secretKeyRef": {"name": "clickhouse-grafana-catalog", "key": "grafana-password"}},
    } in container(job)["env"]
    assert (
        "GRANT telemetry_grafana_read TO telemetry_grafana"
        in resource(documents, "ConfigMap", "review-setup")["data"]["grafana.sql"]
    )
    catalog = resource(documents, "ConfigMap", "review-sql")["data"]["grafana-catalog.xml"]
    assert '<host overridable="false">pg.example.svc</host>' in catalog
    assert 'from_env="GRAFANA_CATALOG_PG_PASSWORD"' in catalog
    clickhouse = container(resource(documents, "StatefulSet"))
    assert {
        "name": "GRAFANA_CATALOG_PG_PASSWORD",
        "valueFrom": {"secretKeyRef": {"name": "clickhouse-grafana-catalog", "key": "postgres-password"}},
    } in clickhouse["env"]
    volumes = resource(documents, "StatefulSet")["spec"]["template"]["spec"]["volumes"]
    assert not any(v.get("secret", {}).get("secretName") == "clickhouse-grafana-catalog" for v in volumes)


def test_postgres_telemetry_provisioning_finds_catalog_database_unless_set():
    chart = "platform/prod-postgres"
    documents = render(chart, image=False)
    job = resource(documents, "Job")
    assert job["metadata"]["annotations"]["helm.sh/hook"] == "post-install,post-upgrade"
    env = {e["name"]: e.get("valueFrom", {}).get("secretKeyRef") for e in container(job)["env"]}
    assert env["PGPASSWORD"] == {"name": "prod-postgres-secret", "key": "POSTGRES_PASSWORD"}
    for key in ("CATALOG_PASSWORD", "GRAFANA_CATALOG_PASSWORD"):
        assert env[key] == {"name": "telemetry-postgres-logins", "key": key}
    data = resource(documents, "ConfigMap", "review-telemetry-provisioning")["data"]
    assert "\\getenv catalog_password CATALOG_PASSWORD" in data["roles.sql"]
    assert 'catalog=$(find_database "" ' in data["provision.sh"]
    named = render(chart, "--set", "telemetryProvisioning.catalogDatabase=clinical", image=False)
    script = resource(named, "ConfigMap", "review-telemetry-provisioning")["data"]["provision.sh"]
    assert 'catalog=$(find_database "clinical" ' in script
    assert "ingestion." not in script
    assert "invalid database name" in render(
        chart, "--set", "telemetryProvisioning.catalogDatabase=bad-name", image=False, success=False
    )


def test_postgres_and_clickhouse_server_values_share_the_catalog_ids():
    postgres = yaml.safe_load((ROOT / "gitops/apps/platform/prod-postgres/values.yaml").read_text())
    clickhouse = yaml.safe_load((ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml").read_text())
    provisioning = postgres["telemetryProvisioning"]
    assert (provisioning["scopeId"], provisioning["datasetId"]) == (clickhouse["scopeId"], clickhouse["datasetId"])
    assert clickhouse["grafanaCatalog"]["database"] == clickhouse["adapter"]["catalog"]["database"]


def test_clickhouse_setup_keeps_login_passwords_equal_to_the_secret():
    documents = render_clickhouse()
    sql = resource(documents, "ConfigMap", "review-setup")["data"]["users.sql"]
    assert "ALTER USER telemetry_reader IDENTIFIED WITH sha256_password BY {reader:String}" in sql
    assert "max_memory_usage_for_user = 4294967296 CONST" in sql
    assert "ALTER USER telemetry_verifier IDENTIFIED WITH sha256_password BY {receipt:String}" in sql
    job = resource(documents, "Job", "review-setup")
    assert container(job)["envFrom"] == [{"secretRef": {"name": "clickhouse-telemetry-users"}}]


def test_clickhouse_adapter_builds_settings_from_values_and_credentials():
    server_values = ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml"
    enable = "adapter.enabled=true,adapter.image.repository=adapter,adapter.image.tag=1"
    defaults = render_clickhouse("-f", str(server_values))
    default_adapter = container(resource(defaults, "Deployment", "review-adapter"))
    default_env = {e["name"]: e.get("value") for e in default_adapter["env"]}
    assert default_adapter["image"] == "ghcr.io/wearableanalytics/wearables-importservice:latest"
    assert default_env["TELEMETRY_ADAPTER_GROUP"] == "wearables-telemetry-adapter-v1"
    cutover = enable + ",adapter.group=g1,adapter.sourceGeneration=s1"
    documents = render_clickhouse("-f", str(server_values), "--set", cutover)
    adapter = container(resource(documents, "Deployment"))
    env = {e["name"]: e for e in adapter["env"]}
    for key in ("KAFKA_PASSWORD", "CATALOG_PASSWORD"):
        assert env[f"ADAPTER_{key}"]["valueFrom"]["secretKeyRef"] == {
            "name": "telemetry-adapter-credentials",
            "key": key,
        }
    names = list(env)
    assert names.index("ADAPTER_CATALOG_PASSWORD") < names.index("TELEMETRY_CATALOG_DSN")
    security = json.loads(env["KAFKA_SECURITY_JSON"]["value"])
    assert security["sasl.username"] == "telemetry-adapter"
    assert security["sasl.password"] == "$(ADAPTER_KAFKA_PASSWORD)"
    assert "TELEMETRY_JOURNAL_DSN" not in env
    assert env["TELEMETRY_CATALOG_DSN"]["value"].endswith(
        "?sslmode=verify-full&sslrootcert=/etc/clickhouse-ca/ca.crt"
    )
    assert env["TELEMETRY_SCOPE_ID"]["value"] == yaml.safe_load(server_values.read_text())["scopeId"]


def test_patient_dashboard_grafana_reads_ca_key_and_dashboards_from_git():
    values = ROOT / "gitops/apps/monitoring/grafana/values-telemetry.yaml"
    documents = render(
        "monitoring/grafana", "-f", str(values), "--set", "telemetryDatasource.jwtPublicKey=PEM", image=False
    )
    assert not any(d["kind"] in {"IngressRoute", "Certificate"} for d in documents)
    dashboards = resource(documents, "ConfigMap", "telemetry-patient-dashboards")["data"]
    assert set(dashboards) == {"standard-dash-2026-04-11.json", "6mgt-dash-2026-04-11.json", "ml-dash-2026-04-11.json", "plugin-load.json"}
    assert resource(documents, "ConfigMap", "grafana-staff-jwt")["data"]["key.pem"].strip() == "PEM"
    env = {e["name"]: e.get("valueFrom") for e in container(resource(documents, "Deployment"))["env"]}
    assert env["GRAFANA_CLICKHOUSE_CA"] == {"configMapKeyRef": {"name": "wearables-internal-ca", "key": "ca.crt"}}
    assert env["GRAFANA_INFLUX_TOKEN"]["secretKeyRef"]["name"] == "grafana-prediction-influx"


def test_patient_dashboards_in_the_grafana_chart_match_the_generator(tmp_path):
    subprocess.run(
        ["python3", ROOT / "observability/grafana-clickhouse/build_dashboards.py", tmp_path],
        check=True,
    )
    predictions = ROOT / "observability/dashboards/ml-dash-2026-04-11.json"
    (tmp_path / predictions.name).write_bytes(predictions.read_bytes())
    chart = ROOT / "gitops/apps/monitoring/grafana/telemetry-dashboards"
    expected = {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}
    assert {path.name: path.read_bytes() for path in chart.glob("*.json")} == expected, (
        "Regenerate with build_dashboards.py into the chart's telemetry-dashboards/ and copy ml-dash there"
    )


def test_patient_dashboard_grafana_application_has_its_inputs():
    command = [HELM, "template", "apps", str(ROOT / "gitops/setup/argocd/apps")]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    names = [d["metadata"]["name"] for d in yaml.safe_load_all(result.stdout) if d]
    assert "grafana-proxy" in names
    assert "grafana-telemetry" in names
    values = yaml.safe_load((ROOT / "gitops/apps/monitoring/grafana/values-telemetry.yaml").read_text())
    assert values["telemetryDatasource"]["jwtPublicKey"].startswith("-----BEGIN PUBLIC KEY-----")
    for source in ("telemetryDatasource", "influxDatasource"):
        assert (ROOT / f"gitops/secrets/prod/grafana-telemetry/{values[source]['secretName']}.yaml").is_file()


def test_clickhouse_network_policy_admits_only_listed_namespaces_on_tls_ports():
    assert not any(d["kind"] == "NetworkPolicy" for d in render_clickhouse())
    server_values = ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml"
    policy = resource(render_clickhouse("-f", str(server_values)), "NetworkPolicy")
    rule = policy["spec"]["ingress"][0]
    namespaces = {p["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] for p in rule["from"][1:]}
    assert namespaces == {"importservice", "db-lord", "grafana-telemetry"}
    assert {p["port"] for p in rule["ports"]} == {8443, 9440}


def test_clickhouse_server_values_issue_tls_from_the_internal_ca():
    server_values = ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml"
    documents = render_clickhouse("-f", str(server_values))
    certificate = resource(documents, "Certificate")
    assert certificate["spec"]["secretName"] == "clickhouse-telemetry-tls"
    assert certificate["spec"]["issuerRef"]["name"] == "wearables-internal-ca"
    assert "review.default.svc.cluster.local" in certificate["spec"]["dnsNames"]
    volumes = resource(documents, "StatefulSet")["spec"]["template"]["spec"]["volumes"]
    assert {"name": "kafka-ca", "configMap": {"name": "wearables-internal-ca"}} in volumes
    sql = resource(documents, "ConfigMap", "review-sql")["data"]["007_kafka.sql"]
    assert "kafka_broker_list = 'kafka-kafka-bootstrap.kafka.svc.cluster.local:9095'" in sql
    assert not any(d["kind"] == "Certificate" for d in render_clickhouse())


def test_kafka_telemetry_listener_uses_issued_pkcs8_certificate_and_scram_users():
    documents = render("platform/kafka", "--namespace", "kafka", image=False)
    listener = resource(documents, "Kafka")["spec"]["kafka"]["listeners"][-1]
    assert listener["port"] == 9095
    assert listener["configuration"]["brokerCertChainAndKey"]["secretName"] == "review-telemetry-tls"
    certificate = resource(documents, "Certificate", "review-telemetry-tls")
    assert certificate["spec"]["privateKey"]["encoding"] == "PKCS8"
    assert "*.review-kafka-brokers.kafka.svc" in certificate["spec"]["dnsNames"]
    sink = resource(documents, "KafkaUser", "telemetry-sink")["spec"]
    assert sink["authentication"]["password"]["valueFrom"]["secretKeyRef"]["name"] == "telemetry-sink-password"
    # ACLs only take effect with cluster authorization, which also restricts existing clients.
    assert not any("authorization" in d["spec"] for d in documents if d["kind"] == "KafkaUser")
    restricted = render("platform/kafka", "--set", "kafka.authorization.type=simple", image=False)
    assert all(d["spec"]["authorization"]["acls"] for d in restricted if d["kind"] == "KafkaUser")


def test_local_values_keep_the_production_telemetry_route():
    def local(name):
        return "-f", str(ROOT / f"gitops/apps/platform/{name}/values-local.yaml")

    production = render("platform/kafka", image=False)
    kafka = render("platform/kafka", *local("kafka"), image=False)
    for kind in ("KafkaUser", "Certificate"):
        assert [d for d in kafka if d["kind"] == kind] == [d for d in production if d["kind"] == kind]
    assert resource(kafka, "Kafka") == resource(production, "Kafka")

    def topics(documents):
        return {d["metadata"]["name"]: d["spec"] for d in documents if d["kind"] == "KafkaTopic"}

    for name in ("wearables-telemetry-v1", "wearables-telemetry-rejected-v1", "wearables-derived-v1"):
        assert topics(kafka)[name] == topics(production)[name] | {"replicas": 1}

    postgres = render("platform/prod-postgres", *local("prod-postgres"), image=False)
    assert resource(postgres, "Certificate") and resource(postgres, "Job")

    server = ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml"
    clickhouse = render_clickhouse("-f", str(server), *local("clickhouse-telemetry"))
    adapter = container(resource(clickhouse, "Deployment"))
    assert (adapter["image"], adapter["imagePullPolicy"]) == ("wearables-local/importservice:dev", "Never")
    assert not any(d["kind"] == "PersistentVolumeClaim" for d in clickhouse)


def test_local_argocd_deploys_clickhouse_with_its_local_values():
    chart = ROOT / "gitops/setup/argocd/apps"
    command = [HELM, "template", "apps", str(chart), "-f", str(chart / "values-local.yaml")]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    documents = [d for d in yaml.safe_load_all(result.stdout) if d]
    source = resource(documents, "Application", "clickhouse-telemetry")["spec"]["source"]
    assert source["helm"]["valueFiles"] == ["values.yaml", "values-server.yaml", "values-local.yaml"]
    files = [ROOT / source["path"] / name for name in source["helm"]["valueFiles"]]
    assert all(file.is_file() for file in files)


def test_kafka_has_only_the_telemetry_users_with_sealed_passwords_and_no_authorization():
    documents = render("platform/kafka", image=False)
    users = {d["metadata"]["name"]: d for d in documents if d["kind"] == "KafkaUser"}
    assert set(users) == {"telemetry-sink", "telemetry-adapter"}
    for name, user in users.items():
        password = user["spec"]["authentication"]["password"]
        assert password["valueFrom"]["secretKeyRef"]["name"] == f"{name}-password"
    assert "authorization" not in resource(documents, "Kafka")["spec"]["kafka"]


def test_minikube_renders_telemetry_resources_from_the_kafka_chart():
    local = ROOT / "gitops/apps/platform/kafka/values-local.yaml"
    minikube = ROOT / "gitops/local/clickhouse/kafka-values.yaml"
    documents = render("platform/kafka", "-f", str(local), "-f", str(minikube), image=False)
    plain, telemetry = resource(documents, "Kafka")["spec"]["kafka"]["listeners"]
    assert (plain["port"], plain["tls"]) == (9092, False)
    assert (telemetry["port"], telemetry["tls"]) == (9095, True)
    assert telemetry["authentication"] == {"type": "scram-sha-512"}
    certificate = resource(documents, "Certificate", "review-telemetry-tls")["spec"]
    assert certificate["issuerRef"]["name"] == "wearables-internal-ca"
    assert telemetry["configuration"]["brokerCertChainAndKey"]["secretName"] == certificate["secretName"]
    for name in ("telemetry-sink", "telemetry-adapter"):
        user = resource(documents, "KafkaUser", name)["spec"]
        secret_name = user["authentication"]["password"]["valueFrom"]["secretKeyRef"]["name"]
        secret = yaml.safe_load((ROOT / f"gitops/secrets/local/kafka/{secret_name}.yaml").read_text())
        assert secret["metadata"] == {"name": f"{name}-password", "namespace": "kafka"}
        assert "authorization" not in user
    for name, partitions in (("wearables-telemetry-v1", 9), ("wearables-telemetry-rejected-v1", 3), ("wearables-derived-v1", 3)):
        topic = resource(documents, "KafkaTopic", name)["spec"]
        assert (topic["partitions"], topic["replicas"]) == (partitions, 1)


def test_minikube_uses_chart_provisioning_for_both_databases():
    local = ROOT / "gitops/local/clickhouse"
    namespace = ("--namespace", "telemetry-local")
    postgres = render("platform/prod-postgres", *namespace, "-f", str(local / "postgres-values.yaml"), image=False)
    server = ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml"
    clickhouse = render_clickhouse(*namespace, "-f", str(server), "-f", str(local / "clickhouse-values.yaml"))
    assert resource(postgres, "Certificate")["spec"]["issuerRef"]["name"] == "wearables-internal-ca"
    assert resource(clickhouse, "Certificate")["spec"]["issuerRef"]["name"] == "wearables-internal-ca"
    provisioning = resource(postgres, "ConfigMap", "review-telemetry-provisioning")["data"]
    assert 'catalog=$(find_database "dblord"' in provisioning["provision.sh"]
    setup = resource(clickhouse, "ConfigMap", "review-setup")["data"]
    assert "grafana.sql" in setup
    sql = resource(clickhouse, "ConfigMap", "review-sql")["data"]
    assert "postgres.telemetry-local.svc.cluster.local" in sql["grafana-catalog.xml"]
    assert "kafka-kafka-bootstrap.kafka.svc.cluster.local:9095" in sql["007_kafka.sql"]
    adapter = container(resource(clickhouse, "Deployment"))
    assert adapter["image"] == "wearables-local/importservice:clickhouse-test"
    assert adapter["imagePullPolicy"] == "Never"
    env = {variable["name"]: variable.get("value", "") for variable in adapter["env"]}
    assert "@postgres.telemetry-local.svc.cluster.local/dblord?sslmode=verify-full" in env["TELEMETRY_CATALOG_DSN"]


@pytest.mark.parametrize("backend", ["influxdb", "clickhouse"])
@pytest.mark.parametrize("service", ["db-lord", "importservice"])
def test_minikube_readers_mount_postgres_ca_for_both_backends(service, backend):
    values = ROOT / f"gitops/local/clickhouse/{service}-values.yaml"
    documents = render(f"services/{service}", "-f", str(values), "--set", f"telemetryBackend={backend}", image=False)
    mount = {"name": "postgres-ca", "mountPath": "/etc/postgres-ca", "readOnly": True}
    assert mount in container(resource(documents, "Deployment"))["volumeMounts"]
    assert mount in container(resource(documents, "Job"))["volumeMounts"]


def test_postgres_requests_a_certificate_only_with_an_issuer():
    documents = render(
        "platform/prod-postgres",
        "--set",
        "tls.secretName=prod-postgres-tls",
        "--set",
        "tls.certificateIssuer=wearables-internal-ca",
        image=False,
    )
    certificate = resource(documents, "Certificate")
    assert certificate["spec"]["secretName"] == "prod-postgres-tls"
    assert "review.default.svc.cluster.local" in certificate["spec"]["dnsNames"]
    without = render("platform/prod-postgres", "--set", "tls.certificateIssuer=", image=False)
    assert not any(d["kind"] == "Certificate" for d in without)


def test_postgres_readiness_checks_the_service_listener():
    documents = render("platform/prod-postgres", image=False)
    postgres = container(resource(documents, "StatefulSet"))
    assert postgres["readinessProbe"]["exec"]["command"] == ["pg_isready", "-h", "127.0.0.1", "-U", "postgres"]


def test_production_postgres_serves_tls_to_the_clickhouse_clients():
    postgres = yaml.safe_load((ROOT / "gitops/apps/platform/prod-postgres/values.yaml").read_text())
    clickhouse = yaml.safe_load((ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml").read_text())
    assert postgres["tls"] == {"secretName": "prod-postgres-tls", "certificateIssuer": "wearables-internal-ca"}
    for client in (clickhouse["adapter"], clickhouse["grafanaCatalog"]):
        assert client["postgresCAConfigMapName"] == "wearables-internal-ca"
    assert clickhouse["grafanaCatalog"]["secretName"] == "clickhouse-grafana-catalog"


SWITCHED_CHARTS = ["services/importservice", "monitoring/grafana-proxy"]


def render_backend(chart, backend, *arguments, success=True):
    return render(chart, "--set", f"telemetryBackend={backend}", *arguments, image=False, success=success)


def env_values(deploy):
    return {entry["name"]: entry.get("value") for entry in container(deploy).get("env", [])}


def test_importer_backend_switch_changes_only_receipt_settings(monkeypatch):
    old, new = (render_backend("services/importservice", backend) for backend in ("influxdb", "clickhouse"))
    old_config, new_config = (resource(d, "ConfigMap")["data"] for d in (old, new))
    changed = {key for key in old_config.keys() | new_config.keys() if old_config.get(key) != new_config.get(key)}
    assert changed == {
        "TELEMETRY_STORAGE_BACKEND",
        "CLICKHOUSE_RECEIPT_URL",
        "CLICKHOUSE_RECEIPT_USER",
        "SSL_CERT_FILE",
    }
    old_deploy, new_deploy = (resource(d, "Deployment") for d in (old, new))
    assert container(new_deploy)["envFrom"][1:] == [{"secretRef": {"name": "importservice-telemetry"}}]
    assert container(new_deploy)["volumeMounts"] == [
        {"name": "telemetry-clickhouse-ca", "mountPath": "/etc/clickhouse-ca", "readOnly": True}
    ]
    assert new_deploy["spec"]["template"]["spec"]["volumes"] == [
        {"name": "telemetry-clickhouse-ca", "configMap": {"name": "wearables-internal-ca"}}
    ]
    assert container(old_deploy)["envFrom"] == container(new_deploy)["envFrom"][:1]
    assert "volumes" not in old_deploy["spec"]["template"]["spec"]
    for key, value in new_config.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLICKHOUSE_RECEIPT_PASSWORD", "synthetic")
    monkeypatch.setenv("INGEST_DATABASE_URL", "postgresql://example/ingestion")
    monkeypatch.setenv("JWT_SECRET", "synthetic-test-" + "x" * 32)
    monkeypatch.setenv("INGEST_ARCHIVE_KEY", base64.b64encode(b"a" * 32).decode())
    monkeypatch.setenv("INGEST_SIGNING_KEY", base64.b64encode(b"s" * 32).decode())
    Settings().validate()


def test_db_lord_always_gets_the_clickhouse_settings():
    deploy = resource(render("services/db-lord"), "Deployment")
    assert env_values(deploy) == {
        "TELEMETRY_SCOPE_ID": "8bec8899-facd-4a87-9f6e-35475f566afe",
        "CLICKHOUSE_URL": "https://clickhouse-telemetry.clickhouse.svc.cluster.local:8443",
        "CLICKHOUSE_USER": "telemetry_reader",
        "SSL_CERT_FILE": "/etc/clickhouse-ca/ca.crt",
    }
    assert {"secretRef": {"name": "db-lord-telemetry"}} in container(deploy)["envFrom"]
    assert deploy["spec"]["template"]["spec"]["volumes"] == [
        {"name": "telemetry-clickhouse-ca", "configMap": {"name": "wearables-internal-ca"}}
    ]


def test_db_lord_newest_values_are_off_by_default():
    off, on = (
        env_values(resource(render("services/db-lord", *arguments), "Deployment"))
        for arguments in ((), ("--set", "newestValues.enabled=true"))
    )
    assert on == {**off, "NEWEST_VALUES_ENABLED": "true"}


def test_grafana_proxy_backend_switch_moves_the_dashboards_and_restarts():
    old, new = (render_backend("monitoring/grafana-proxy", b) for b in ("influxdb", "clickhouse"))
    old_config, new_config = (resource(d, "ConfigMap")["data"] for d in (old, new))
    changed = {key for key in old_config if old_config[key] != new_config[key]}
    assert changed == {"GRAFANA_ALLOWED_DASHBOARD_IDS", "GRAFANA_TELEMETRY_DASHBOARD_IDS"}
    assert new_config["GRAFANA_TELEMETRY_DASHBOARD_IDS"] == old_config["GRAFANA_ALLOWED_DASHBOARD_IDS"]
    assert new_config["GRAFANA_TELEMETRY_BASE_URL"] == "http://grafana.grafana-telemetry.svc.cluster.local:3000"
    old_pod, new_pod = (resource(d, "Deployment")["spec"]["template"]["metadata"]["annotations"] for d in (old, new))
    assert old_pod["checksum/config"] != new_pod["checksum/config"]


def test_grafana_proxy_and_the_patient_grafana_use_the_same_path():
    proxy = yaml.safe_load((ROOT / "gitops/apps/monitoring/grafana-proxy/values.yaml").read_text())
    grafana = yaml.safe_load((ROOT / "gitops/apps/monitoring/grafana/values-telemetry.yaml").read_text())
    server = (ROOT / "services/backend/grafana-proxy/src/server.ts").read_text()
    path = server.split("const TELEMETRY_PATH = '")[1].split("'")[0]
    assert grafana["server"]["subPath"] == proxy["proxy"]["prefix"] + path


@pytest.mark.parametrize("chart", SWITCHED_CHARTS)
def test_backend_switch_rejects_unknown_values(chart):
    assert "telemetryBackend must be influxdb or clickhouse" in render_backend(chart, "postgres", success=False)


def test_backend_is_set_only_through_the_switch():
    error = render_backend("services/importservice", "influxdb", "--set", "env.TELEMETRY_STORAGE_BACKEND=clickhouse", success=False)
    assert "Set telemetryBackend instead" in error


def test_db_lord_reads_the_clickhouse_scope_of_the_server_values():
    db_lord = yaml.safe_load((ROOT / "gitops/apps/services/db-lord/values.yaml").read_text())
    clickhouse = yaml.safe_load((ROOT / "gitops/apps/platform/clickhouse-telemetry/values-server.yaml").read_text())
    assert db_lord["clickhouse"]["scopeId"] == clickhouse["scopeId"]


def render_apps(*arguments, success=True):
    command = [HELM, "template", "apps", str(ROOT / "gitops/setup/argocd/apps"), *arguments]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if not success:
        assert result.returncode != 0
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def production_apps_without(disabled):
    values = ROOT / "gitops/setup/argocd/apps/values.yaml"
    apps = yaml.safe_load(values.read_text())["apps"]
    for app in apps:
        if app["name"] == disabled:
            app["enabled"] = False
    return "apps=" + json.dumps(apps)


@pytest.mark.parametrize("backend", ["influxdb", "clickhouse"])
def test_argocd_passes_one_backend_switch_outside_the_ignored_parameters(backend):
    applications = render_apps("--set", f"telemetryBackend={backend}")
    # Kustomize apps (kustomize: true in values.yaml) have no helm block and get no backend switch.
    switched = {
        app["metadata"]["name"]: app["spec"]["source"]["helm"]["valuesObject"]
        for app in applications
        if app["kind"] == "Application"
        and "telemetryBackend" in app["spec"]["source"].get("helm", {}).get("valuesObject", {})
    }
    assert switched == dict.fromkeys(["importservice", "grafana-proxy"], {"telemetryBackend": backend})
    root = yaml.safe_load((ROOT / "gitops/setup/argocd/root-app.yaml").read_text())
    ignored = [pointer for rule in root["spec"]["ignoreDifferences"] for pointer in rule["jsonPointers"]]
    assert ignored == ["/spec/source/helm/parameters"]


def test_argocd_rejects_an_unknown_backend():
    assert "telemetryBackend must be" in render_apps("--set", "telemetryBackend=other", success=False)


@pytest.mark.parametrize(
    ("backend", "required"),
    [("influxdb", {"clickhouse-telemetry"}), ("clickhouse", {"clickhouse-telemetry", "grafana-telemetry"})],
)
def test_argocd_requires_the_production_telemetry_apps(backend, required):
    # db-lord always reads ClickHouse; the patient dashboards need their Grafana only after the switch.
    for name in ("clickhouse-telemetry", "grafana-telemetry"):
        arguments = ["--set-json", production_apps_without(name), "--set", f"telemetryBackend={backend}"]
        if name in required:
            assert f"The {name} application is required" in render_apps(*arguments, success=False)
        else:
            assert "grafana-proxy" in {app["metadata"]["name"] for app in render_apps(*arguments)}


@pytest.mark.parametrize("backend", ["influxdb", "clickhouse"])
def test_deployment_check_is_opt_in_and_preserves_the_migration_hook(backend):
    chart = "services/importservice"
    assert not any(d["metadata"]["name"].endswith(("-deployment-check", "-manual-check")) for d in render_backend(chart, backend))
    enable = ("--set", "deploymentCheck.enabled=true", "--set", "deploymentCheck.baseUrl=https://demo.example.test")
    assert "existingSecret is required" in render_backend(chart, backend, *enable, success=False)
    docs = render_backend(chart, backend, *enable, "--set", "deploymentCheck.existingSecret=synthetic-demo")
    assert resource(docs, "ConfigMap")["data"]["TELEMETRY_STORAGE_BACKEND"] == backend
    job = resource(docs, "Job", "review-deployment-check")
    jobs = [d for d in docs if d["kind"] == "Job"]
    assert {d["metadata"]["annotations"]["helm.sh/hook"] for d in jobs} == {
        "pre-install,pre-upgrade", "post-install,post-upgrade"
    }
    assert all("argocd.argoproj.io/hook" not in d["metadata"]["annotations"] for d in jobs)
    assert job["spec"]["activeDeadlineSeconds"] > 120
    assert job["spec"]["backoffLimit"] == 0
    check = container(job)
    assert check["image"] == container(resource(docs, "Deployment"))["image"]
    assert check["command"][-1] == "app.deployment_check"
    # The check uses public APIs. Only the services get telemetry credentials and CA mounts.
    assert "envFrom" not in check and "volumeMounts" not in check
    assert {e["name"] for e in check["env"]} == {
        "SMOKE_BASE_URL", "SMOKE_CASE_TOKEN", "SMOKE_PATIENT_ID", "SMOKE_EXPORT_TOKEN"
    }
    credentials = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in check["env"] if "valueFrom" in e}
    assert credentials == {key: {"name": "synthetic-demo", "key": key}
                           for key in ("SMOKE_CASE_TOKEN", "SMOKE_PATIENT_ID", "SMOKE_EXPORT_TOKEN")}

    assert not any(d["kind"] == "CronJob" for d in docs)
    manual = ("--set", "deploymentCheck.manualEnabled=true")
    assert "baseUrl is required" in render_backend(chart, backend, *manual, success=False)
    assert "existingSecret is required" in render_backend(chart, backend, *manual, "--set", "deploymentCheck.baseUrl=https://demo.example.test", success=False)
    config = ("--set", "deploymentCheck.baseUrl=https://demo.example.test", "--set", "deploymentCheck.existingSecret=synthetic-demo")
    manual_docs = render_backend(chart, backend, *manual, *config)
    assert not any(d["metadata"]["name"].endswith("-deployment-check") for d in manual_docs)
    cron = resource(manual_docs, "CronJob", "review-manual-check")
    assert cron["spec"]["suspend"] is True
    assert cron["metadata"]["annotations"] == {"argocd.argoproj.io/ignore-healthcheck": "true"}
    assert cron["spec"]["jobTemplate"]["spec"] == job["spec"] | {"ttlSecondsAfterFinished": 86400}
    both = render_backend(chart, backend, *manual, *config, "--set", "deploymentCheck.enabled=true")
    assert resource(both, "CronJob") == cron
    assert resource(both, "Job", "review-deployment-check") == job
