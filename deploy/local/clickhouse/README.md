# Local ClickHouse telemetry

Run from `deploy/local` with a fresh Compose project and synthetic credentials.
Compose and Helm initialize fresh ClickHouse volumes from the
[same SQL files](../../../gitops/apps/platform/clickhouse-telemetry/sql/init).

```bash
python3 init_env.py --env-file /tmp/wearables-clickhouse.env
compose=(docker compose --env-file /tmp/wearables-clickhouse.env
  -p wearables-clickhouse-foundation --profile clickhouse)
"${compose[@]}" up -d --wait --pull never clickhouse postgres
"${compose[@]}" exec -T clickhouse bash -ec \
  'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery' \
  < clickhouse/tests/foundation.sql
```

`clickhouse/tests/read_path.sql`, on another fresh volume, and
`clickhouse/tests/reader_provenance.sql` check the read table the same way.

## ClickHouse logins

`sql/init` creates only roles. Set `CLICKHOUSE_DB_LORD_PASSWORD` and
`CLICKHOUSE_RECEIPT_PASSWORD` in the env file, then create the logins
`telemetry_reader` and `telemetry_verifier` in the running ClickHouse:

```bash
env_value() { sed -n "s/^$1=//p" /tmp/wearables-clickhouse.env; }
"${compose[@]}" exec -T \
  -e READER_PASSWORD="$(env_value CLICKHOUSE_DB_LORD_PASSWORD)" \
  -e RECEIPT_PASSWORD="$(env_value CLICKHOUSE_RECEIPT_PASSWORD)" clickhouse bash -ec \
  ': "${READER_PASSWORD:?}" "${RECEIPT_PASSWORD:?}"
   clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" \
     --param_reader="$READER_PASSWORD" --param_receipt="$RECEIPT_PASSWORD" --multiquery' \
  < "$(git rev-parse --show-toplevel)/gitops/apps/platform/clickhouse-telemetry/sql/users.sql"
```

## Typed ingestion

This needs `kafka` and `kafka-init`, the db_lord Alembic migrations, and a scope,
dataset and bucket alias in PostgreSQL. With `TELEMETRY_SCOPE_ID` set to a new
UUID in the env file:

```bash
"${compose[@]}" run --rm --no-deps --build --entrypoint /app/.venv/bin/alembic db-lord upgrade head
"${compose[@]}" exec -T postgres psql -U postgres -d db_lord -v ON_ERROR_STOP=1 \
  -v scope="$(env_value TELEMETRY_SCOPE_ID)" <<'SQL'
INSERT INTO telemetry.scope (id, code) VALUES (:'scope', 'local');
INSERT INTO telemetry.dataset (scope_id, id, code) VALUES (:'scope', gen_random_uuid(), 'local');
INSERT INTO telemetry.bucket_alias (scope_id, alias, dataset_id)
SELECT scope_id, 'measurements', id FROM telemetry.dataset WHERE scope_id = :'scope';
SQL
```

`analytics.telemetry_kafka` defines the JSONEachRow message schema; the Kafka key
is `point_id`.

The adapter is configured with `TELEMETRY_CATALOG_DSN`, `TELEMETRY_SCOPE_ID` and
a stable `TELEMETRY_SOURCE_GENERATION`. Its PostgreSQL login needs `USAGE` on the
`telemetry` schema and `SELECT` on `telemetry.bucket_alias`. It uses the mapper's
patient reference for both receipt-backed and cloud telemetry. A new adapter
group starts at the end of each source partition. The adapter starts with
`--profile clickhouse-ingestion up -d --build telemetry-adapter`.

Telegraf and the adapter both consume `wearables-lp`. With
`TELEMETRY_STORAGE_BACKEND=clickhouse` the importer checks receipts with the
`telemetry_verifier` login. Receipts not confirmed within
`INGEST_OBSERVATION_GIVE_UP` seconds (default 7 days) are recorded as
`storage_unverified` and counted in `importservice_storage_unverified_total`.

## db_lord reader

With `TELEMETRY_STORAGE_BACKEND=clickhouse` and `TELEMETRY_SCOPE_ID` set, db_lord
reads ClickHouse with the `telemetry_reader` login. The scope's bucket aliases
must already exist in PostgreSQL. In this mode db_lord rejects `POST /telemetry`
and `/telemetry/batch` with 400; writes go through importservice. The fixture inserts its rows directly, so it
runs as `telemetry_admin`.

```bash
"${compose[@]}" build db-lord
docker run --rm --pull never --network wearables-clickhouse-foundation_default \
  --env-file /tmp/wearables-clickhouse.env \
  -e TELEMETRY_STORAGE_BACKEND=clickhouse \
  -e TELEMETRY_SCOPE_ID="$(cat /proc/sys/kernel/random/uuid)" \
  -e POSTGRES_SERVER=postgres -e POSTGRES_DB=db_lord \
  -e CLICKHOUSE_URL=http://clickhouse:8123 -e CLICKHOUSE_USER=telemetry_admin \
  -e INFLUX_BUCKET=measurements \
  -v "$PWD/clickhouse/tests/readers.py:/app/fixture.py:ro" \
  wearables-clickhouse-foundation-db-lord sh -ec \
  'export LEGACY_OPERATOR_TOKEN="$DATABASE_OPERATOR_TOKEN"; /app/.venv/bin/python fixture.py'
```

For the Grafana reader, see the [patient dashboard setup](../../../observability/grafana-clickhouse/README.md).

## Research release fixture

The fixture checks publication, retry after rollback, late writes to staging
and consent withdrawal. It runs as `telemetry_admin` and passes the snapshot UUID
from `authorized_generation` to the queries as `generation`. The ClickHouse
volume must contain the research schema; on an older volume, apply
[001_research.sql](../../../gitops/apps/platform/clickhouse-telemetry/sql/migrations/001_research.sql)
first.

```bash
"${compose[@]}" run --rm --no-deps --build --entrypoint /app/.venv/bin/alembic db-lord upgrade head
"${compose[@]}" run --rm --no-deps -e CLICKHOUSE_PASSWORD --entrypoint /app/.venv/bin/python \
  -v "$PWD/clickhouse/tests/research.py:/app/fixture.py:ro" \
  -v "$PWD/clickhouse/research:/fixtures/queries:ro" \
  db-lord /app/fixture.py
```
