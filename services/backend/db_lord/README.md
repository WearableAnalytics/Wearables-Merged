# db-lord

This feature branch keeps the existing registration, approval and email-link login flow and adds persistent staff authority. See [accounts and permissions](../../../docs/accounts-and-permissions.md) for setup, scope and checks.

Backend service for managing wearable domain entities and telemetry.

- REST API (FastAPI)
- GraphQL API (Strawberry)
- PostgreSQL 18 for relational/domain data
- ClickHouse for telemetry time-series data (read only)

## What This Service Does

- Manages patients, cases, devices, wearables, contexts.
- Allows users to query telemetry data.
- Tracks temporal assignments between cases and hardware.
- Stores FHIR mappings and dot dependency files needed to map stored telemetry data to FHIR format.
- Exposes GraphQL with nested Relay connections.

## Architecture

The codebase follows a layered architecture:

1. API Layer (`app/api`)

- REST routers and GraphQL router wiring
- Request dependencies and context creation
- Error-to-HTTP translation
- streaming config

2. Service Layer (`app/services`)

- Business workflow orchestration
- Transaction boundaries for writes (`async with <session>.begin()`)

3. Repository Layer (`app/db/*/repos`)

- Postgres repositories for relational data
- ClickHouse repository for telemetry queries (`app/db/clickhouse`)

4. Data Model / Schemas

- SQLAlchemy ORM models (`app/db/postgres/orm.py`)
- Pydantic request/response schemas (`app/schemas`)
- Strawberry GraphQL types/inputs (`app/graphql`)

## Request and Data Flow

### REST flow

`router -> dependency injection -> service -> repo -> database`

- Routers are thin and mostly call service methods.
- Services own write transactions.
- Repositories do query/build/update work and avoid commits.

### GraphQL flow

- Root resolvers use request-scoped session factory + dataloaders.
- Nested list fields use Relay connections with keyset pagination.
- Connection batching is implemented in `app/graphql/connection_batching.py`.

### Telemetry flow

`REST/GraphQL telemetry query -> TelemetryService -> ClickHouseTelemetryRepo -> analytics.readings`

- db_lord only reads telemetry. importservice's telemetry adapter and Kafka write it to ClickHouse.
- Window reads use `limit`, `has_more`, and `next_end`.
- Stream endpoints are the full-range/export path for telemetry reads. ClickHouse builds the JSON lines and db_lord passes them on unchanged.
- Exact copies of a reading count once. Readings that differ in their source, end, value or unit are all returned (`clickhouse-telemetry/sql/init/005_readings.sql`).
- `patient_id` filters by the patient stored with each reading, not by a tag.
- `max_points` on `/telemetry/stream` reduces momentary series (`category` tag `measurements.instantaneous`) to the lowest and highest reading per time step. Steps, energy, sleep and other readings are returned in full.
- `/telemetry/export.csv` and `/telemetry/export.parquet` return a file that ClickHouse writes, without the import's own `ingestion_record_id`, which the JSON endpoints return. ClickHouse finishes the file on its disk before the response starts, so a failed export is an HTTP error and never a partial file. Each db_lord process runs one export at a time, because all db_lord queries share 4 GB of ClickHouse memory; `CLICKHOUSE_EXPORT_TIMEOUT_SECONDS` limits its duration and `CLICKHOUSE_EXPORT_MEMORY_BYTES` its memory. ClickHouse sorts large exports on its disk, so it needs free space for the sorted data and for the file.
- `bucket` names a dataset alias in `telemetry.bucket_alias`. It defaults to `TELEMETRY_DEFAULT_BUCKET`. Each db_lord process keeps an alias's dataset for 60 seconds.

## Data Model (Relational)

Main entities:

- `Patient`
- `Case` (belongs to patient)
- `Device`
- `Wearable`
- `Context`
- `FHIRMapping`
- `DotDependencyFile` (belongs to mapping)

Association tables:

- `CaseDevice` (temporal assignment: `assigned_from`, `assigned_to`)
- `CaseWearable` (temporal assignment: `assigned_from`, `assigned_to`)
- `CaseContext` (many-to-many)

Important relational constraints:

- Device and wearable temporal overlap prevention via exclusion constraints.
- Check constraints enforcing `assigned_to > assigned_from` when `assigned_to` is set.
- Additional connection/query indexes for keyset and grouped pagination paths.

## Telemetry Model (ClickHouse)

Each reading has:

- `measurement`
- `timestamp`
- `tags`: the codes of the measurement type from `analytics.measurement_types`, the unit and the mapping version. `source-key` identifies the data source. The FHIR mapper sets `device-id` and `device-id-reference` to the patient
- `fields`: the value, the source and all other details as JSON

`GET /telemetry/measurements` and `telemetryMeasurements` list the measurements with their fields, tags, sources and time range from `analytics.patient_measurements`, which ClickHouse updates on every insert.

Unknown query parameters of the telemetry endpoints filter by the tag or text field of that name.

## Project Structure

```text
app/
  api/              # REST + GraphQL routers, dependencies, error handling
  core/             # settings, domain exceptions
  db/
    postgres/       # SQLAlchemy engine, ORM models, Postgres repos
    clickhouse/     # telemetry queries
  graphql/          # schema, types, resolvers, connections, batching
  schemas/          # Pydantic I/O models
  services/         # business services
  telemetry/        # telemetry shared constants, tag helpers, and types
alembic/            # DB migrations
tests/              # unit, integration, smoke
```

## Local Development

### Prerequisites

- Python 3.14+
- `uv`
- Docker (for Postgres, ClickHouse and integration tests)

### Install dependencies

```bash
uv sync --all-groups
```

### Start dependencies

```bash
docker compose up --build
```

Telemetry reads also need a dataset alias for the scope in `docker-compose.yaml`:

```bash
docker compose exec -T db psql -U postgres -d wearables <<'SQL'
INSERT INTO telemetry.scope (id, code) VALUES ('8bec8899-facd-4a87-9f6e-35475f566afe', 'local');
INSERT INTO telemetry.dataset (scope_id, id, code) SELECT id, gen_random_uuid(), 'local' FROM telemetry.scope;
INSERT INTO telemetry.bucket_alias (scope_id, dataset_id, alias) SELECT scope_id, id, 'measurements' FROM telemetry.dataset;
SQL
```

### Run migrations

```bash
uv run alembic upgrade head
```

### Run API locally

```bash
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## API Surface

- REST base routes:
  - `/patients`
  - `/cases`
  - `/devices`
  - `/wearables`
  - `/contexts`
  - `/fhir-mappings`
  - `/telemetry`
  - `/graphql`
- `POST /telemetry/newest`: newest vitals of up to 64 patients.
  Needs `NEWEST_VALUES_ENABLED=true`, otherwise 404. Without ClickHouse 503
- Health:
  - `/livez` (liveness)
  - `/readyz` (readiness: 503 without PostgreSQL; `degraded` with 200 without ClickHouse, when only telemetry fails)

FastAPI docs are available at `/docs`. 
GraphiQL is enabled when `ENVIRONMENT != "production"`.

## Migrations

Apply latest:

```bash
uv run alembic upgrade head
```

Create migration:

```bash
uv run alembic revision -m "describe_change"
```

Create autogen migration:

```bash
uv run alembic revision --autogenerate -m "describe_change"
```

Notes:

- Autogenerate requires reachable configured Postgres.
- Keep schema changes and migration files aligned.

## Testing

Quick commands:

```bash
# full suite
uv run pytest -q

# unit + smoke only
uv run pytest -m "not integration" -q

# integration only
uv run pytest -m integration -q
```

See `tests/README.md` for detailed fixture/test conventions.

## Configuration

Main settings live in `app/core/config.py` and are loaded from `.env`.

- Postgres connection + pool tuning
- ClickHouse connection, scope and default dataset alias
- GraphQL safety/performance limits
- Healthcheck timeouts
- Error payload detail mode (`ERRORS_INCLUDE_TECHNICAL_DETAILS`)

## Operational Notes

- DB connection budget warning is emitted at startup based on:
  - `WEB_CONCURRENCY * (DB_POOL_SIZE + DB_MAX_OVERFLOW)`
- GraphQL GET queries are disabled in production mode.
