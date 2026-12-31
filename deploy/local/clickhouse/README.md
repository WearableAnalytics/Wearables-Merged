# Local ClickHouse telemetry

Run from `deploy/local` with a fresh Compose project and synthetic credentials.
Compose and Helm initialize fresh ClickHouse volumes from the
[same SQL files](../../../gitops/apps/platform/clickhouse-telemetry/sql/init).

```bash
python3 init_env.py --env-file /tmp/wearables-clickhouse.env
compose=(docker compose --env-file /tmp/wearables-clickhouse.env
  -p wearables-clickhouse-foundation)
"${compose[@]}" up -d --wait --pull never clickhouse postgres
"${compose[@]}" exec -T clickhouse bash -ec \
  'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery' \
  < clickhouse/tests/foundation.sql
```

`clickhouse/tests/read_path.sql`, on another fresh volume, and
`clickhouse/tests/reader_provenance.sql` check the read table the same way.
`clickhouse/tests/derived.sql`, on a fresh volume, checks the plugin results.
`clickhouse/tests/readings.sql`, on a fresh volume, checks which readings count as copies, and
`clickhouse/tests/readings_feed.sql` what is kept of a message.

## Default stack

`docker compose up` in `deploy/local` starts ClickHouse, the telemetry adapter and
two one-shot services:

- `clickhouse-setup` applies `sql/migrations` and creates the logins `telemetry_reader` (db_lord) and
  `telemetry_verifier` (importer) from
  [users.sql](../../../gitops/apps/platform/clickhouse-telemetry/sql/users.sql).
  `sql/init` creates only their roles. `init_env.py` generates the passwords.
- `telemetry-catalog` creates the scope, dataset and bucket alias in PostgreSQL after
  the db_lord migrations.

`TELEMETRY_SCOPE_ID` in the env file replaces the default scope.

## Typed ingestion

`analytics.telemetry_kafka` defines the JSONEachRow message schema; the Kafka key
is `point_id`.

The adapter reads the bucket alias from PostgreSQL. It uses the mapper's patient
reference for both receipt-backed and cloud telemetry. A new adapter group starts at
the end of each source partition, so readings from before its first start are only in
InfluxDB.

Telegraf and the adapter both consume `wearables-lp`. The importer checks receipts with
the `telemetry_verifier` login, or in InfluxDB with `TELEMETRY_STORAGE_BACKEND=influxdb`.
Receipts not confirmed within `INGEST_OBSERVATION_GIVE_UP` seconds (default 7 days) are
recorded as `storage_unverified` and counted in `importservice_storage_unverified_total`.

## db_lord reader

db_lord reads ClickHouse with the `telemetry_reader` login. Writes go through
importservice. The fixture below inserts its rows directly, so it runs as
`telemetry_admin`.

```bash
"${compose[@]}" build db-lord
docker run --rm --pull never --network wearables-clickhouse-foundation_default \
  --env-file /tmp/wearables-clickhouse.env \
  -e TELEMETRY_SCOPE_ID="$(cat /proc/sys/kernel/random/uuid)" \
  -e POSTGRES_SERVER=postgres -e POSTGRES_DB=db_lord \
  -e CLICKHOUSE_URL=http://clickhouse:8123 -e CLICKHOUSE_USER=telemetry_admin \
  -v "$PWD/clickhouse/tests/readers.py:/app/fixture.py:ro" \
  wearables-clickhouse-foundation-db-lord sh -ec \
  'export LEGACY_OPERATOR_TOKEN="$DATABASE_OPERATOR_TOKEN"; /app/.venv/bin/python fixture.py'
```

For the Grafana reader, see the [patient dashboard setup](../../../observability/grafana-clickhouse/README.md).
