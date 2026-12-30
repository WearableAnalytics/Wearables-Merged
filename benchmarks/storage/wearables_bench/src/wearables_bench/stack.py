"""Start, reset and remove the local Compose stack that the benchmarks run against.

The stack is the repository's own ``deploy/local`` with ClickHouse as telemetry store. It uses a separate
Compose project and env file, so an existing development stack keeps its volumes. The ports are the same,
so only one of the two can run at a time.
"""

import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

PROJECT = "wearables-bench"
PROFILES = ("clickhouse", "clickhouse-ingestion")
SERVICES = (
    "traefik",
    "importservice",
    "fhir-mapper-validator",
    "telemetry-adapter",
    "extraction-service",
    "wearables-bff",
)
USERS_SQL = Path("gitops/apps/platform/clickhouse-telemetry/sql/users.sql")
CATALOG = """
INSERT INTO telemetry.scope (id, code) VALUES (:'scope', 'local') ON CONFLICT DO NOTHING;
INSERT INTO telemetry.dataset (scope_id, id, code)
SELECT :'scope', gen_random_uuid(), 'local'
WHERE NOT EXISTS (SELECT FROM telemetry.dataset WHERE scope_id = :'scope');
INSERT INTO telemetry.bucket_alias (scope_id, alias, dataset_id)
SELECT scope_id, :'alias', id FROM telemetry.dataset WHERE scope_id = :'scope' LIMIT 1
ON CONFLICT DO NOTHING;
"""
# Every topic between the importer and ClickHouse, including the mapper's internal one.
UPLOAD_TOPICS = {
    "wearables-raw",
    "mapper-validator-flat-repartition",
    "wearables-ingestion-results",
    "wearables-lp",
    "wearables-telemetry-v1",
}
ADAPTER_GROUP = "wearables-telemetry-adapter-v1"
COMMAND_SECONDS = 1800  # the slowest command builds every image
MEMORY_LIMIT = re.compile(r"(max_memory_usage_for_user = )\d+")
TELEMETRY_TABLES = (
    *("readings", "measurement_types", "patient_measurements", "receipt_index", "telemetry_sink_rejects"),
    "bench_landed",
)
# The readings do not name their upload or when they arrived, so record both here.
LANDED = """
CREATE TABLE IF NOT EXISTS analytics.bench_landed
    (patient_id UUID, upload String, readings UInt64, at DateTime64(6, 'UTC')) ENGINE = MergeTree ORDER BY patient_id;
CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.bench_landed_feed TO analytics.bench_landed AS
SELECT patient_id, string_fields['ingestion_upload_id'] AS upload, count() AS readings, max(landed_at) AS at
FROM analytics.telemetry_messages GROUP BY patient_id, upload;
"""


def read_env(path: Path) -> dict[str, str]:
    values = dotenv_values(path, interpolate=False, encoding="utf-8")
    return {key: value for key, value in values.items() if value is not None}


def raise_memory(sql: str, gigabytes: float) -> str:
    """Replace the memory that ClickHouse grants the services together."""
    sql, found = MEMORY_LIMIT.subn(rf"\g<1>{int(gigabytes * 2**30)}", sql)
    if not found:
        raise ValueError(f"{USERS_SQL} has no max_memory_usage_for_user")
    return sql


class Stack:
    def __init__(self, repo: Path, env_file: Path, project: str = PROJECT) -> None:
        self.repo, self.env_file, self.project = repo.resolve(), env_file.resolve(), project

    def _compose(self, *args: str, stdin: str | None = None, capture: bool = False) -> str:
        profiles = [part for name in PROFILES for part in ("--profile", name)]
        done = subprocess.run(
            ["docker", "compose", "--env-file", str(self.env_file), "-p", self.project, *profiles, *args],
            cwd=self.repo / "deploy/local",
            env=os.environ | {"COMPOSE_PROJECT_NAME": self.project},
            input=stdin,
            stdout=subprocess.PIPE if capture else None,
            text=True,
            check=True,
            timeout=COMMAND_SECONDS,
        )
        return done.stdout or ""

    def _clickhouse(self, sql: str, *params: str) -> None:
        client = 'exec clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery "$@"'
        self._compose("exec", "-T", "clickhouse", "bash", "-ec", client, "bash", *params, stdin=sql)

    def _postgres(self, database: str, sql: str, **variables: str) -> None:
        assignments = [part for key, value in variables.items() for part in ("-v", f"{key}={value}")]
        psql = (
            "env",
            "PGOPTIONS=-c client_min_messages=warning",
            "psql",
            "-X",
            "-q",
            "-U",
            "postgres",
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
            *assignments,
        )
        self._compose("exec", "-T", "postgres", *psql, stdin=sql)

    def _prepare_env(self) -> dict[str, str]:
        """Let the repository create its own credentials, then add what the ClickHouse path needs."""
        self.env_file.parent.mkdir(parents=True, exist_ok=True)
        script = self.repo / "deploy/local/init_env.py"
        command = [sys.executable, str(script), "--env-file", str(self.env_file)]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        values = read_env(self.env_file)
        wanted = {
            "TELEMETRY_STORAGE_BACKEND": "clickhouse",
            "TELEMETRY_SCOPE_ID": str(uuid4()),
            "TELEMETRY_SOURCE_GENERATION": "bench-v1",
            "CLICKHOUSE_DB_LORD_PASSWORD": secrets.token_hex(32),
            "CLICKHOUSE_RECEIPT_PASSWORD": secrets.token_hex(32),
            "TELEMETRY_CATALOG_DSN": (
                f"host=postgres dbname=db_lord user=postgres password={values['POSTGRES_PASSWORD']}"
            ),
        }
        missing = {key: value for key, value in wanted.items() if not values.get(key)}
        if missing:
            with self.env_file.open("a", encoding="utf-8", newline="\n") as out:
                out.write("".join(f"{key}='{value}'\n" for key, value in missing.items()))
        return values | missing

    def up(self, *, build: bool = True, query_memory: float | None = None) -> None:
        values = self._prepare_env()
        if build:
            # The extraction service's image contains a generated copy of the measurement mapping.
            subprocess.run([sys.executable, str(self.repo / "scripts/sync-measurement-mapping.py")], check=True)
            built = [name for name in (*SERVICES, "db-lord", "ingestion-migrate") if name != "traefik"]
            self._compose("build", "--quiet", *built)
        self._compose("up", "-d", "--wait", "clickhouse", "postgres")
        users = (self.repo / USERS_SQL).read_text(encoding="utf-8")
        passwords = (
            f"--param_reader={values['CLICKHOUSE_DB_LORD_PASSWORD']}",
            f"--param_receipt={values['CLICKHOUSE_RECEIPT_PASSWORD']}",
        )
        self._clickhouse(users, *passwords)
        self._compose("up", "-d", "--wait", "db-lord")
        alias = values.get("INFLUX_BUCKET") or "measurements"
        self._postgres("db_lord", CATALOG, scope=values["TELEMETRY_SCOPE_ID"], alias=alias)
        self._compose("up", "-d", "--wait", *SERVICES)
        if query_memory is not None:
            # Last, because the Compose file sets the users up as well and would restore the platform's limit.
            self._clickhouse(raise_memory(users, query_memory), *passwords)

    def reset(self) -> None:
        """Empty the telemetry store, the patients and the upload archive of this project's stack."""
        self.stop_queries()
        self._clickhouse(LANDED + "".join(
                f"SYSTEM START MERGES analytics.{name}; TRUNCATE TABLE analytics.{name};\n" for name in TELEMETRY_TABLES
            ))
        self._postgres("db_lord", "TRUNCATE public.patients CASCADE;")
        self.reset_uploads()

    def stop_queries(self) -> None:
        """Stop queries of an interrupted load or step. They would go on without anyone waiting for them."""
        self._clickhouse(
            "KILL QUERY WHERE (query LIKE '%wearables_bench.%' OR user = 'telemetry_reader') "
            "AND query_id != queryID() SYNC FORMAT Null;"
        )

    def reset_uploads(self) -> None:
        """Empty the upload archive, including uploads that the platform is still working on."""
        # The running importer holds row locks in changing order, which can deadlock with TRUNCATE.
        # The telemetry adapter refuses to start at a deleted message, so its position moves while it is stopped.
        self._compose("--progress", "quiet", "stop", "importservice", "telemetry-adapter")
        self._drop_messages()
        self._postgres(
            "wearables_ingestion",
            "TRUNCATE ingestion.uploads, ingestion.upload_records, ingestion.records, ingestion.outbox, "
            "ingestion.events;",
        )
        self._compose("--progress", "quiet", "up", "-d", "--wait", "importservice", "telemetry-adapter")

    def _drop_messages(self) -> None:
        """Delete what is still queued in Kafka. The consumers go on at the new end of each topic."""
        tool = "/opt/kafka/bin/kafka-{}.sh --bootstrap-server localhost:9092 "
        described = self._compose(
            "exec", "-T", "kafka", "bash", "-ec", tool.format("topics") + "--describe", capture=True
        )
        partitions = re.findall(r"Topic: (\S+)\s+Partition: (\d+)", described)
        queued = [
            {"topic": topic, "partition": int(number), "offset": -1}
            for topic, number in partitions
            if topic in UPLOAD_TOPICS
        ]
        command = tool.format("delete-records") + "--offset-json-file /dev/stdin"
        content = json.dumps({"partitions": queued, "version": 1})
        self._compose("exec", "-T", "kafka", "bash", "-ec", command, stdin=content, capture=True)
        command = tool.format("consumer-groups") + f"--group {ADAPTER_GROUP} --topic wearables-lp "
        command += "--reset-offsets --to-latest --execute"
        self._compose("exec", "-T", "kafka", "bash", "-ec", command, capture=True)

    def down(self) -> None:
        """Remove this project's containers, volumes and locally built images, and its credentials."""
        self._compose("down", "--volumes", "--remove-orphans", "--rmi", "local")
        self.env_file.unlink()

    def containers(self) -> dict[str, str]:
        """Return {container name: service} of the running stack."""
        label = f"label=com.docker.compose.project={self.project}"
        command = ["docker", "ps", "--filter", label, "--format", "{{json .}}"]
        lines = subprocess.run(command, check=True, capture_output=True, text=True).stdout.splitlines()
        names = [json.loads(line)["Names"] for line in lines]
        return {name: name.removeprefix(f"{self.project}-").rsplit("-", 1)[0] for name in names}

    def describe(self) -> dict[str, str | bool]:
        """Identify the platform version under test."""

        def git(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True).stdout.strip()

        changes = git("status", "--porcelain", "--untracked-files=no")
        return {"commit": git("rev-parse", "HEAD"), "ref": git("describe", "--all"), "changed": bool(changes)}
