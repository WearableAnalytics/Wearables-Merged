"""Render opt-in server manifests and Helm values without contacting Kubernetes."""

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[3]
APPS = ROOT / "gitops/apps"
SQL = ROOT / "deploy/local/clickhouse"
CH = "clickhouse-telemetry.clickhouse.svc.cluster.local"
GRAFANA_NS = "grafana-telemetry"
KAFKA_CA = "telemetry-kafka-ca"
CLICKHOUSE_CA = "telemetry-clickhouse-ca"
POSTGRES_CA = "telemetry-postgres-ca"


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def image_values(reference, pull_policy):
    repo, separator, tag = reference.rpartition(":")
    if not separator or not repo or not tag or tag == "latest" or "@" in reference:
        raise ValueError(
            f"Use a pinned repository:tag image reference, got {reference}"
        )
    # Locally built candidates are loaded onto the nodes; registry images are pulled.
    policy = "Never" if repo.startswith("wearables-local/") else "IfNotPresent"
    return {"image": {"repository": repo, "tag": tag, pull_policy: policy}}


def ca_mounts(*certificates):
    return {
        "extraVolumes": [
            {"name": name, "configMap": {"name": name}} for name, _ in certificates
        ],
        "extraVolumeMounts": [
            {"name": name, "mountPath": path, "readOnly": True}
            for name, path in certificates
        ],
    }


def render(output, directory, release, chart, namespace, values):
    folder = output / directory
    folder.mkdir(exist_ok=True)
    values_file = folder / f"{release}.values.json"
    write_json(values_file, values)
    with (folder / f"{release}.yaml").open("w") as stream:
        subprocess.run(
            [
                "helm",
                "template",
                release,
                str(APPS / chart),
                "--namespace",
                namespace,
                "--values",
                str(values_file),
            ],
            check=True,
            stdout=stream,
        )


def render_package(config, output):
    scope = UUID(config["scope"])
    dataset = UUID(config["dataset"])
    broker = config["kafka_bootstrap"]
    host = config["public_host"]
    if not re.fullmatch(r"[a-zA-Z0-9.-]+:[0-9]+", broker):
        raise ValueError("kafka_bootstrap must be a service hostname and port")
    port = int(broker.rsplit(":", 1)[1])
    if not 1 <= port <= 65535 or port in {9092, 9093, 9094}:
        raise ValueError(
            "Choose a telemetry listener port distinct from the existing broker listeners"
        )
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", host):
        raise ValueError("public_host must be a hostname")
    prediction = urlsplit(config["prediction_influx_url"])
    if (
        prediction.scheme not in {"http", "https"}
        or not prediction.hostname
        or prediction.username is not None
    ):
        raise ValueError(
            "prediction_influx_url must be an HTTP endpoint without embedded credentials"
        )
    images = config["images"]
    image = {
        "importservice": image_values(images["importservice"], "pullPolicy"),
        "db-lord": image_values(images["db-lord"], "pullPolicy"),
        "mapper-validator": image_values(images["mapper-validator"], "imagePullPolicy"),
        "extraction-service": image_values(images["extraction-service"], "pullPolicy"),
        "grafana-proxy": image_values(images["grafana-proxy"], "pullPolicy"),
        "grafana": image_values(images["grafana"], "imagePullPolicy"),
    }
    output.mkdir(parents=True, exist_ok=False)
    contexts = {
        "importservice": "services/backend/importservice",
        "db-lord": "services/backend/db_lord",
        "mapper-validator": "services/backend/fhir-mapper-validator",
        "extraction-service": "services/backend/extraction-service",
        "grafana-proxy": "services/backend/grafana-proxy",
        "grafana": "observability/grafana-clickhouse",
    }
    (output / "images.tsv").write_text(
        "".join(f"{images[name]}\t{context}\n" for name, context in contexts.items())
    )
    render(
        output,
        "01-prerequisites",
        "kafka",
        "platform/kafka",
        "kafka",
        {
            "telemetry": {"enabled": True, "listener": {"port": port}},
        },
    )
    # This overlay requires review of the cluster-wide ACLs for existing clients.
    write_json(
        output / "01-prerequisites/kafka-acls.values.json",
        {
            "kafka": {"authorization": {"type": "simple"}},
        },
    )
    write_json(
        output / "01-prerequisites/postgres-tls.values.json",
        {"tls": {"secretName": "prod-postgres-tls"}},
    )
    (output / "01-prerequisites/kafka-users.yaml").write_text(
        (ROOT / "gitops/local/clickhouse/kafka-users.yaml").read_text()
    )

    clickhouse = {
        "storage": {"className": config["storage_class"]},
        "backup": {"enabled": True},
        "kafkaBroker": broker,
        "landingSql": (SQL / "init/001_telemetry.sql").read_text(),
        "ingestionSql": (SQL / "migrations/002_kafka.sql").read_text(),
        "readersSql": (SQL / "init/003_readers.sql").read_text(),
        "scopeId": str(scope),
        "datasetId": str(dataset),
        "migrations": {
            path.stem: path.read_text()
            for path in sorted((SQL / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
            if path.stem != "002_kafka"
        },
        "grafanaCatalog": {
            "secretName": "clickhouse-grafana-catalog",
            "postgresCAConfigMapName": POSTGRES_CA,
        },
    }
    render(
        output,
        "01-prerequisites",
        "clickhouse-telemetry",
        "platform/clickhouse-telemetry",
        "clickhouse",
        clickhouse,
    )
    render(
        output,
        "02-cutover",
        "clickhouse-telemetry",
        "platform/clickhouse-telemetry",
        "clickhouse",
        {
            **clickhouse,
            "adapter": {
                "enabled": True,
                "image": images["importservice"],
                "imagePullPolicy": image["importservice"]["image"]["pullPolicy"],
                "postgresCAConfigMapName": POSTGRES_CA,
            },
        },
    )

    ch_ca = (CLICKHOUSE_CA, "/etc/clickhouse-ca")
    kafka_ca = (KAFKA_CA, "/etc/kafka-ca")
    pg_ca = (POSTGRES_CA, "/etc/postgres-ca")
    render(
        output,
        "02-cutover",
        "importservice",
        "services/importservice",
        "importservice",
        {
            **image["importservice"],
            **ca_mounts(ch_ca, kafka_ca, pg_ca),
            "migration": ca_mounts(pg_ca),
            "kafkaSecuritySecret": {"name": "telemetry-importer-kafka"},
            "clickhouseSecret": "importservice-telemetry",
            "env": {
                "KAFKA_BOOTSTRAP_SERVERS": broker,
                "TELEMETRY_STORAGE_BACKEND": "clickhouse",
                "CLICKHOUSE_RECEIPT_URL": f"https://{CH}:8443",
                "CLICKHOUSE_RECEIPT_USER": "telemetry_verifier",
                "SSL_CERT_FILE": "/etc/clickhouse-ca/ca.crt",
            },
        },
    )
    render(
        output,
        "02-cutover",
        "db-lord",
        "services/db-lord",
        "db-lord",
        {
            **image["db-lord"],
            **ca_mounts(ch_ca, kafka_ca, pg_ca),
            "migration": ca_mounts(pg_ca),
            "extraSecretRefs": ["db-lord-telemetry"],
            "env": {
                "TELEMETRY_STORAGE_BACKEND": "clickhouse",
                "TELEMETRY_SCOPE_ID": str(scope),
                "CLICKHOUSE_URL": f"https://{CH}:8443",
                "CLICKHOUSE_USER": "telemetry_reader",
                # Below the liveness probe's restart threshold (20 s delay + 3 x 20 s).
                "CLICKHOUSE_STARTUP_WAIT_SECONDS": "60",
                "TELEMETRY_KAFKA_BROKERS": broker,
                "TELEMETRY_AUTO_REGISTER_CASES": "true",
                "SSL_CERT_FILE": "/etc/clickhouse-ca/ca.crt",
            },
        },
    )
    render(
        output,
        "02-cutover",
        "mapper-validator",
        "services/mapper-validator",
        "kafka",
        {
            **image["mapper-validator"],
            **ca_mounts(kafka_ca),
            "envs": {"brokerEnv": broker},
            "kafkaSecuritySecret": {"name": "telemetry-mapper-kafka"},
        },
    )
    render(
        output,
        "02-cutover",
        "extraction-service",
        "services/extraction-service",
        "extraction-service",
        image["extraction-service"],
    )
    render(
        output,
        "02-cutover",
        "grafana",
        "monitoring/grafana",
        GRAFANA_NS,
        {
            **image["grafana"],
            "ingress": {"enabled": False, "host": host},
            "server": {"subPath": "/proxy"},
            "persistence": {"storageClassName": config["storage_class"]},
            "extraDashboardsConfigMap": "telemetry-patient-dashboards",
            "telemetryDatasource": {
                "enabled": True,
                "host": CH,
                "jwtPublicKeyConfigMap": "grafana-staff-jwt",
            },
            "influxDatasource": {
                "enabled": True,
                "name": "influxdb-ml",
                "uid": "bfe6rwjx4ikg0a",
                "url": config["prediction_influx_url"],
                "bucket": config.get("prediction_influx_bucket", "ml_predictions"),
                "secretName": "grafana-prediction-influx",
            },
        },
    )
    render(
        output,
        "02-cutover",
        "grafana-proxy",
        "monitoring/grafana-proxy",
        "monitoring",
        {
            **image["grafana-proxy"],
            "ingress": {"host": host},
            "grafana": {
                "baseUrl": f"http://grafana.{GRAFANA_NS}.svc.cluster.local:3000",
                "pathPrefix": "/proxy",
                "dashboardDatasource": "wearables-telemetry",
            },
        },
    )

    # Tables, views and functions come from the db_lord Alembic migrations.
    (output / "scope.sql").write_text(f"""BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'telemetry_grafana_catalog') THEN
        CREATE ROLE telemetry_grafana_catalog NOLOGIN;
    END IF;
END
$$;
GRANT USAGE ON SCHEMA telemetry TO telemetry_grafana_catalog;
GRANT SELECT ON telemetry.grafana_staff, telemetry.grafana_patients, telemetry.grafana_grants
TO telemetry_grafana_catalog;
INSERT INTO telemetry.scope (id, code) VALUES ('{scope}', 'wearables') ON CONFLICT DO NOTHING;
INSERT INTO telemetry.dataset (scope_id, id, code)
VALUES ('{scope}', '{dataset}', 'wearables') ON CONFLICT DO NOTHING;
INSERT INTO telemetry.bucket_alias (scope_id, dataset_id, alias)
VALUES ('{scope}', '{dataset}', 'measurements') ON CONFLICT DO NOTHING;
INSERT INTO telemetry.grafana_access_policy (scope_id, mode)
VALUES ('{scope}', 'approved_staff') ON CONFLICT DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM telemetry.bucket_alias
        WHERE scope_id = '{scope}' AND alias = 'measurements' AND dataset_id = '{dataset}'
    ) THEN
        RAISE EXCEPTION 'The measurements alias belongs to a different dataset';
    END IF;
END
$$;
COMMIT;
""")
    dashboards = output / "dashboards"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "observability/grafana-clickhouse/build_dashboards.py"),
            str(dashboards),
        ],
        check=True,
    )
    prediction_dashboard = ROOT / "observability/dashboards/ml-dash-2026-04-11.json"
    (dashboards / prediction_dashboard.name).write_text(
        prediction_dashboard.read_text()
    )
    write_json(
        output / "02-cutover/telemetry-patient-dashboards.json",
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": "telemetry-patient-dashboards",
                "namespace": GRAFANA_NS,
            },
            "data": {
                path.name: path.read_text()
                for path in sorted(dashboards.glob("*.json"))
            },
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.config.open("rb") as file:
        config = tomllib.load(file)
    render_package(config, args.output.resolve())


if __name__ == "__main__":
    main()
