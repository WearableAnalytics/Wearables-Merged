# Configuration & Local Development

## Configuration

All environment variables are listed in `services/backend/cloud-connector/.env.example`, `app/config.py`, and the Helm chart (`gitops/apps/services/cloud-connector/values.yaml`):

- `PUBLIC_BASE_URL` and `OAUTH_REDIRECT_URI`: Base URL and OAuth callback (for example `http://localhost/cloud/callback` locally or `https://wearables.charite.de/cloud/callback` in the cluster)
- `JWT_SECRET` and `JWT_ISSUER`: Must match `wearables-bff` for JWT-protected routes
- `CLOUD_CONNECTOR_STORAGE_PATH`: Path to persistent JSON connection store (default `/data/connections.json`)
- `CLOUD_CONNECTOR_OUTBOX_DIR`: Persistent disk outbox directory used when Kafka is unreachable
- `CLOUD_CONNECTOR_PERIODIC_SYNC_ENABLED` and `CLOUD_CONNECTOR_PERIODIC_SYNC_INTERVAL_SECONDS`: Periodic REST sync and downtime catch-up for pull providers (default enabled, every 15 min), with `CLOUD_CONNECTOR_PERIODIC_SYNC_GAP_FILL_THRESHOLD_MINUTES` (default `30`), `CLOUD_CONNECTOR_PERIODIC_SYNC_RECONCILE_INTERVAL_HOURS` (default `12.0`), and `CLOUD_CONNECTOR_PERIODIC_SYNC_RECONCILE_LOOKBACK_DAYS` (default `90`) for delayed app-sync gap-fill and reconciliation
- `GARMIN_BACKFILL_ENABLED` and `GARMIN_ALLOW_PRE_AUTH_HISTORY`: Enable Garmin webhook backfill and optional pre link history (requires higher Garmin tier)
- `GOOGLE_HEALTH_USE_RECONCILE`: Use Google Health API v4 `:reconcile` for merged totals (default `true`)
- `GOOGLE_HEALTH_WEBHOOK_SECRET`: Self-generated Bearer token echoed by Google Health API v4 webhook pings and `{"type": "verification"}` handshakes
- `OURA_WEBHOOK_VERIFICATION_TOKEN`: Self-generated verification token echoed during Oura's `GET /webhooks/oura` challenge handshake; when set, enforces `x-oura-signature` HMAC-SHA256 verification on incoming `POST` webhooks
- `KAFKA_BOOTSTRAP_SERVERS` and `KAFKA_TOPIC`: Target Kafka broker and raw topic (`wearables-raw`)

## Provider Webhook Setup

- **Garmin:** In Garmin's [Endpoint Configuration](https://apis.garmin.com/tools/endpoints), enable `ACTIVITY`, `COMMON`, and `HEALTH` pointing to `https://wearables.charite.de/cloud/webhooks/garmin` (local dev: `<tunnel-url>/webhooks/garmin`).
- **Polar Flow:** Disabled in cluster deployments until `POLAR_CLIENT_ID`, `POLAR_CLIENT_SECRET`, and `POLAR_WEBHOOK_SECRET` are provisioned in `cloud-connector-secrets` and registered at `https://wearables.charite.de/cloud/webhooks/polar` (see the [Polar Flow runbook](../../runbooks/polar-flow.md)).
- **Google Health (v4):** Optional on top of the 15-minute REST sync. Set `GOOGLE_HEALTH_WEBHOOK_SECRET` in `cloud-connector-secrets` and register a subscriber on `https://health.googleapis.com/v4/projects/<PROJECT_NUMBER>/subscribers` pointing to `https://wearables.charite.de/cloud/webhooks/google_health` (see the [Google Health runbook](../../runbooks/google-health.md)).
- **Oura:** Optional on top of periodic sync. Set `OURA_WEBHOOK_VERIFICATION_TOKEN` in `cloud-connector-secrets`, then register webhook subscriptions via `POST https://api.ouraring.com/v2/webhook/subscription` (headers `x-client-id` and `x-client-secret`) pointing to `https://wearables.charite.de/cloud/webhooks/oura` for supported `data_type` values (`sleep`, `daily_activity`, `daily_readiness`, `workout`, `daily_spo2`, `vo2_max`; `create` and `update`. Oura has no dedicated `heartrate` webhook, so any ping triggers a full pull including heart rate; `cloud-connector` automatically renews subscriptions within 30 days of their 90-day expiry).

## Local Development & Tests

```bash
cd services/backend/cloud-connector
cp .env.example .env

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
pytest -q tests/
```

For local webhook testing, it is recommended to set up a `cloudflared` tunnel to expose the local webhook endpoint to the internet.
