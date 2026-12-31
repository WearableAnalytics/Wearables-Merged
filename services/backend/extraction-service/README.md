# extraction-service

Researcher-facing Extraction API. Reads telemetry from `db_lord` and exports it.

## Endpoints
- `GET /v1/measurements/types`: measurement types stored in ClickHouse
- `GET /v1/measurements`: paged JSON, newest first (follow `next_end` until `has_more` is false)
- `GET /v1/measurements/export.csv`: CSV file
- `GET /v1/measurements/export.parquet`: Parquet file, smaller and quicker to load for analysis
- `GET /v1/measurements/export.fhir`: FHIR `collection` Bundle of Observations, newest first. Each process runs one at a time, because all db_lord queries share 4 GB of ClickHouse memory
- `GET /docs`: Swagger UI, `GET /openapi.json`: OpenAPI document

All data endpoints take `measurement`, `patient_id`, `start` and `end`, all optional.
- `start` defaults to 2020-01-01. db_lord on its own only reads the last 24h.
- `patient_id` is the db-lord patient id.
- The same reading can be stored more than once (one copy per Telegraf pod that ingested it,
  told apart only by the `host` tag). Copies are removed from every response.
- ClickHouse writes the CSV and Parquet files, ordered by patient, measurement and time; db_lord and this
  service only pass them on. The download starts when the file is complete. They leave out the import's own
  `ingestion_*` fields, which `/v1/measurements` returns.
- This service builds the FHIR Bundle in a compressed and encrypted temporary file, whose key is only in memory, and starts the download when it is complete,
  so a failed export is an HTTP error and never a partial file. An export that takes longer than 270 seconds is
  stopped with a 504, because the BFF waits at most 300 seconds for a response.
- FHIR uses the point's `mapping_id` mapping from db_lord when it has one, otherwise
  `src/app/default_fhir_mapping.yaml` (a copy of the mapper-validator mapping in
  `gitops/apps/services/mapper-validator/templates/mappings-config-map.yaml`; keep them in sync).

## Access
The service has no auth of its own and is only reachable in the cluster. The Wearables BFF serves it
at `/api/extraction` (set `EXTRACTION_API_URL` on the BFF) for logged-in researchers and admins, or
with a personal API token created on the web app's API Access page as `Authorization: Bearer <token>`.
The Swagger UI is then at `/api/extraction/docs`.

## Configuration
Environment variables:
- `DB_LORD_BASE_URL` (default: `http://db-lord:8000`)
- `ROOT_PATH`: prefix the BFF serves the API under (`/api/extraction`), used by the Swagger UI
- `DEFAULT_START`, `PATIENT_WINDOW`, `DB_LORD_TIMEOUT_SECONDS`, `FHIR_DEFAULT_MAPPING_PATH`: see `src/app/settings.py`

## Run and test
`uv run uvicorn src.app.main:app --reload --port 8010`

`uv run pytest`

`uv run ruff check`, `uv run ruff format --check` and `uv run ty check` also run in CI. Older files with findings are
listed in `pyproject.toml`; remove a file from the lists when you clean it up.

The image installs the versions from `uv.lock`, so commit the lock file with every dependency change.
