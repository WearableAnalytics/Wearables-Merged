"""Render opt-in server manifests and Helm values without contacting Kubernetes."""

import argparse
import json
import re
import subprocess
import tomllib
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[3]
APPS = ROOT / "gitops/apps"
SQL = ROOT / "deploy/local/clickhouse"
CH = "clickhouse-telemetry.clickhouse.svc.cluster.local"
GRAFANA_NS = "grafana-telemetry"
# trust-manager ConfigMap (gitops/apps/platform/internal-ca) for the certificates
# of ClickHouse, the Kafka telemetry listener and Postgres.
INTERNAL_CA = "wearables-internal-ca"
POSTGRES_CA = INTERNAL_CA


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
    """Mount (volume name, ConfigMap, path) entries."""
    return {
        "extraVolumes": [
            {"name": name, "configMap": {"name": config_map}}
            for name, config_map, _ in certificates
        ],
        "extraVolumeMounts": [
            {"name": name, "mountPath": path, "readOnly": True}
            for name, _, path in certificates
        ],
    }


def render(output, directory, release, chart, namespace, values, extra_values=()):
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
                *(argument for path in extra_values for argument in ("--values", str(path))),
                "--values",
                str(values_file),
            ],
            check=True,
            stdout=stream,
        )


def render_package(config, output):
    # The catalog UUIDs are set in git (clickhouse-telemetry values-server.yaml).
    server_values = (APPS / "platform/clickhouse-telemetry/values-server.yaml").read_text()
    scope = UUID(re.search(r"^scopeId: (\S+)$", server_values, re.MULTILINE).group(1))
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
    journal_database = config["journal_database"]
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", journal_database):
        raise ValueError("journal_database must be a PostgreSQL database name")
    # Recorded at the cutover boundary (deploy/local/clickhouse/CUTOVER.md).
    cutover = config["cutover"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", cutover["adapter_group"]):
        raise ValueError("cutover.adapter_group must be a Kafka group name")
    if not cutover["source_generation"].strip():
        raise ValueError("cutover.source_generation must not be empty")
    offsets = {str(int(p)): int(o) for p, o in cutover["start_offsets"].items()}
    if not offsets or min(offsets.values()) < 0:
        raise ValueError("cutover.start_offsets needs a non-negative offset per partition")
    images = config["images"]
    image = {
        "importservice": image_values(images["importservice"], "pullPolicy"),
        "db-lord": image_values(images["db-lord"], "pullPolicy"),
        "mapper-validator": image_values(images["mapper-validator"], "imagePullPolicy"),
        "extraction-service": image_values(images["extraction-service"], "pullPolicy"),
        "grafana-proxy": image_values(images["grafana-proxy"], "pullPolicy"),
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "01-prerequisites").mkdir()
    # This overlay requires review of the cluster-wide ACLs for existing clients.
    write_json(
        output / "01-prerequisites/kafka-acls.values.json",
        {
            "kafka": {"authorization": {"type": "simple"}},
        },
    )
    write_json(
        output / "01-prerequisites/postgres-tls.values.json",
        {"tls": {"secretName": "prod-postgres-tls", "certificateIssuer": INTERNAL_CA}},
    )

    # Argo CD deploys clickhouse-telemetry; this renders its cutover values for review.
    clickhouse = {
        "storage": {"className": config["storage_class"]},
        "kafkaBroker": broker,
        "landingSql": (SQL / "init/001_telemetry.sql").read_text(),
        "ingestionSql": (SQL / "migrations/002_kafka.sql").read_text(),
        "readersSql": (SQL / "init/003_readers.sql").read_text(),
        "migrations": {
            path.stem: path.read_text()
            for path in sorted((SQL / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
            if path.stem != "002_kafka"
        },
        "grafanaCatalog": {"secretName": "clickhouse-grafana-catalog"},
    }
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
                "journal": {"database": journal_database},
                "group": cutover["adapter_group"],
                "sourceGeneration": cutover["source_generation"],
                "startOffsets": json.dumps(offsets, separators=(",", ":")),
            },
        },
        [APPS / "platform/clickhouse-telemetry/values-server.yaml"],
    )

    ch_ca = ("telemetry-clickhouse-ca", INTERNAL_CA, "/etc/clickhouse-ca")
    kafka_ca = ("telemetry-kafka-ca", INTERNAL_CA, "/etc/kafka-ca")
    pg_ca = ("telemetry-postgres-ca", POSTGRES_CA, "/etc/postgres-ca")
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
