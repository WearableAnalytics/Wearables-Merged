"""Install local service credentials and prepare the ingestion database."""

import argparse
import base64
import json
import os
import secrets
import subprocess
from pathlib import Path
from urllib.parse import quote

PROFILE = "wearables-clickhouse-charts"
NAMESPACE = "telemetry-local"
POSTGRES = "postgres.telemetry-local.svc.cluster.local"
DEV_SECRETS = Path("gitops/secrets/local")


def kube(*args, data=None, capture=False, namespace=NAMESPACE):
    return subprocess.run(
        ("kubectl", "--context", PROFILE, "-n", namespace, *args),
        input=data,
        check=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def apply(manifest, *, namespace=NAMESPACE):
    kube("apply", "--server-side", "-f", "-", namespace=namespace, data=json.dumps(manifest).encode())


def create_configmap(name, *, files):
    manifest = kube("create", "configmap", name, *files, "--dry-run=client", "-o", "json", capture=True)
    apply(json.loads(manifest))


def secret(name, values, *, namespace=NAMESPACE):
    apply(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name, "namespace": namespace},
            "type": "Opaque",
            "stringData": values,
        },
        namespace=namespace,
    )


def secret_value(name, key):
    manifest = json.loads(kube("get", "secret", name, "-o", "json", capture=True))
    return base64.b64decode(manifest["data"][key]).decode()


def dev_secret(path, **overrides):
    manifest = json.loads(subprocess.check_output(
        ("kubectl", "--kubeconfig", os.devnull, "patch", "--local", "-f", str(DEV_SECRETS / path),
         "--type", "merge", "-p", "{}", "-o", "json")
    ))
    manifest["metadata"]["namespace"] = NAMESPACE
    manifest["stringData"].update(overrides)
    apply(manifest)


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise ValueError("Credential directory must be private")


def prepare_credentials():
    for path in (
        "prod-postgres/prod-postgres-secret.yaml",
        "prod-postgres/telemetry-postgres-logins.yaml",
        "importservice/ingestion-signing.yaml",
        "importservice/importservice-secrets.yaml",
        "importservice/importservice-telemetry.yaml",
        "db-lord/db-lord-telemetry.yaml",
        "extraction-service/extraction-service-secrets.yaml",
        "clickhouse/clickhouse-telemetry-users.yaml",
        "clickhouse/clickhouse-telemetry-kafka.yaml",
        "clickhouse/clickhouse-grafana-catalog.yaml",
        "clickhouse/telemetry-adapter-credentials.yaml",
        "grafana-telemetry/grafana-clickhouse.yaml",
    ):
        dev_secret(path)
    dev_secret(
        "db-lord/db-lord-secrets.yaml",
        POSTGRES_SERVER=POSTGRES,
        PGSSLMODE="verify-full",
        PGSSLROOTCERT="/etc/postgres-ca/ca.crt",
    )


def prepare_ingestion(state):
    private_directory(state)
    credentials = state / "ingestion.json"
    if not credentials.exists():
        credentials.write_text(json.dumps({
            "migration": secrets.token_hex(32),
            "runtime": secrets.token_hex(32),
            "archive": base64.b64encode(secrets.token_bytes(32)).decode(),
        }))
    values = json.loads(credentials.read_text())
    influx_token = secret_value("db-lord-secrets", "INFLUX_TOKEN")
    # The ingestion database is provisioned separately from the clinical catalog.
    kube(
        "exec", "-i", "postgres-0", "--", "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1",
        "-v", f"migration={values['migration']}", "-v", f"runtime={values['runtime']}",
        data=rb"""
SELECT 'CREATE ROLE wearables_migrate LOGIN' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'wearables_migrate')\gexec
SELECT 'CREATE ROLE wearables_ingest LOGIN' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'wearables_ingest')\gexec
ALTER ROLE wearables_migrate PASSWORD :'migration';
ALTER ROLE wearables_ingest PASSWORD :'runtime';
SELECT 'CREATE DATABASE wearables_ingestion OWNER wearables_migrate' WHERE NOT EXISTS
    (SELECT FROM pg_database WHERE datname = 'wearables_ingestion')\gexec
""",
    )
    for name, role, key, extra in (
        ("importservice-migration", "wearables_migrate", "migration", {}),
        (
            "importservice-ingestion", "wearables_ingest", "runtime",
            {"INGEST_ARCHIVE_KEY": values["archive"], "INFLUXDB_TOKEN": influx_token},
        ),
    ):
        dsn = (
            f"postgresql://{role}:{quote(values[key], safe='')}@{POSTGRES}/wearables_ingestion"
            "?sslmode=verify-full&sslrootcert=/etc/postgres-ca/ca.crt"
        )
        secret(name, {"INGEST_DATABASE_URL": dsn, **extra})


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("credentials", "ingestion"))
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    if args.phase == "credentials":
        prepare_credentials()
    else:
        prepare_ingestion(args.state)
