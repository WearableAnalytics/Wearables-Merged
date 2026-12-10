# FHIR Mapper + Validator

Kafka Streams service that normalizes incoming wearable payloads (`wearables-raw`), maps them to FHIR `Observation` resources, validates them, and writes Line Protocol (`wearables-lp`, consumed by ClickHouse/InfluxDB) or errors (`dlq`).

## Data Flow

```mermaid
flowchart LR
  A[Kafka wearables-raw] --> B[Numeric Normalizer]
  B --> C[FHIR Mapper & Validator]
  C -->|Valid| D[Kafka wearables-lp]
  D --> G[ClickHouse/InfluxDB]
  C -->|Receipt-backed| E[Kafka wearables-ingestion-results]
  C -->|Invalid/Error| F[Kafka dlq]
```

## Mapping Configuration

All measurement mappings live in:

- [`services/backend/fhir-mapper-validator/config/mapping.yaml`](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/services/backend/fhir-mapper-validator/config/mapping.yaml) ([Edit on GitHub](https://github.com/WearableAnalytics/Wearables-Merged/edit/main/services/backend/fhir-mapper-validator/config/mapping.yaml))

The file is baked into the container image at `/config/mapping.yaml` so `NumericMeasurementNormalizer` and the YAML rules stay in sync. See [Active Mappings](mappings.md) for the current list of metrics, codes and units.

### Updating Mappings

Mappings are versioned in Git (not stored in a database):

1. Open `/admin/fhir-mappings` in the web portal to view active metrics, recent DLQ errors or test payloads.
2. Add or edit metrics in the draft form and export the updated YAML.
3. Update `services/backend/fhir-mapper-validator/config/mapping.yaml`, run `mvn test` and commit the change.

Field-level contract details are documented in [Measurement Mapping](../../measurement-mapping.md).

## Internal Admin API

Exposed on `ADMIN_PORT` (default `8081`, ClusterIP `mapper-validator.kafka.svc.cluster.local:8081`, proxied to admins via `wearables-bff`):

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/internal/mapping` | Loaded mapping path, SHA-256 hash, parsed metrics and raw YAML |
| GET | `/internal/stats` | Counters (`mappedCount`, `dlqCount`, `validationFailedCount`) and last 50 DLQ errors |
| POST | `/internal/dry-run` | Run strict mapping and validation on a JSON payload without writing to Kafka |

## Environment Variables

- `MAPPING_YAML_PATH`: Path to the mapping YAML (default `config/mapping.yaml`, `/config/mapping.yaml` in container)
- `VALIDATION_FREQUENCY`: Validate every N-th message (`0` = validate all, default `100`)
- `ADMIN_PORT`: Port for the internal admin HTTP server (default `8081`, `0` disables it)
- `INPUT_TOPIC`/`OUTPUT_TOPIC`/`RESULTS_TOPIC`/`DLQ_TOPIC`: Kafka topics (`wearables-raw`, `wearables-lp`, `wearables-ingestion-results`, `dlq`)
- `INGEST_SIGNING_KEY`: Base64 32-byte HMAC key for receipt-backed ingestion envelopes
