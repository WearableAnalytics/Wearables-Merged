# API Endpoints

## Public/App Endpoints

Served on port 8000 locally and routed under `/cloud/*` in Kubernetes:

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| GET | `/health` | None | Service health check |
| GET | `/providers` | None | List registered providers and backfill capabilities (`max_backfill_days`, `backfill_day_options`, pre-auth) |
| POST | `/auth/{provider_name}/login` | JWT | Start OAuth 2.0 PKCE and return `authorization_url` (optional `redirect_uri`, `return_url`, `allow_pre_auth`) |
| GET | `/callback` | None | OAuth callback (exchanges code, links patient, returns redirect/HTML or `?format=json`) |
| GET | `/auth/{provider_name}/callback` | None | Provider-scoped OAuth callback alias |
| GET | `/connections` | JWT | List linked accounts and sync preferences for the authenticated patient (optional `?provider=...`, tokens omitted) |
| PUT | `/connections/preferences` | JWT | Save patient sync mode preference (`local_health_sync_enabled`) |

| POST | <code>/connections/{provider_name}<br>/{patient_id}/refresh</code> | JWT | Refresh stored OAuth access token |
| PUT | <code>/connections/{provider_name}<br>/{patient_id}/pre-auth</code> | JWT | Toggle pre-link historical data consent |
| DELETE | <code>/connections/{provider_name}<br>/{patient_id}</code> | JWT | Deregister at provider and delete local link |
| POST | `/sync/{provider_name}` | JWT | Fetch provider data and publish to Kafka |
| POST | `/sync/{provider_name}/history` | JWT | Trigger historical backfill (chunked REST pull or webhook backfill) |
| GET | `/webhooks/{provider_name}` | Provider-specific | Handle provider GET endpoint verification challenges |
| POST | `/webhooks/{provider_name}` | Provider-specific | Verify & ingest push payloads, verification handshakes, or notify-only REST pulls (Kafka fast path with disk outbox fallback) |

## Cluster-Internal Admin Endpoints

Served on `INTERNAL_PORT` (8001), not exposed via Traefik:

- `GET /health`: Internal health probe
- `GET /connections` or `GET /internal/connections` (optional `?provider=...`): Read-only list of all patient links without tokens (via `kubectl port-forward`)
- `GET /outbox` or `GET /internal/outbox`: Disk outbox queue stats
- `GET /garmin/readiness` or `GET /internal/garmin/readiness`: Garmin config flags and outbox status

## Example Sync Request

If already OAuth-linked, `credentials` can be omitted (auto-lookup and token refresh run automatically):

```http
POST /sync/garmin
Authorization: Bearer <jwt>
Content-Type: application/json

{
  "patient_id": "01a17e07-a10d-7a7c-aa23-2a0da2297b39",
  "credentials": {
    "token": "PROVIDER_ACCESS_TOKEN"
  }
}
```
