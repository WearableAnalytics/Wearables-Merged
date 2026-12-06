# Configuration & Local Development

## Configuration

All environment variables are listed in `services/backend/cloud-connector/.env.example`, `app/config.py`, and the Helm chart (`gitops/apps/services/cloud-connector/values.yaml`):

- `PUBLIC_BASE_URL` and `OAUTH_REDIRECT_URI`: Base URL and OAuth callback (for example `http://localhost/cloud/callback` locally or `https://wearables.charite.de/cloud/callback` in the cluster)
- `JWT_SECRET` and `JWT_ISSUER`: Must match `wearables-bff` for JWT-protected routes
- `CLOUD_CONNECTOR_STORAGE_PATH`: Path to persistent JSON connection store (default `/data/connections.json`)
- `CLOUD_CONNECTOR_OUTBOX_DIR`: Persistent disk outbox directory used when Kafka is unreachable
- `CLOUD_CONNECTOR_PERIODIC_SYNC_ENABLED` and `CLOUD_CONNECTOR_PERIODIC_SYNC_INTERVAL_SECONDS`: Periodic REST sync and downtime catch-up for pull providers (default enabled, every 15 min)
- `GARMIN_BACKFILL_ENABLED` and `GARMIN_ALLOW_PRE_AUTH_HISTORY`: Enable Garmin webhook backfill and optional pre link history (requires higher Garmin tier)
- `KAFKA_BOOTSTRAP_SERVERS` and `KAFKA_TOPIC`: Target Kafka broker and raw topic (`wearables-raw`)

## Garmin Webhook Setup

When registering an app in Garmin's [Endpoint Configuration](https://apis.garmin.com/tools/endpoints), log in with the Client ID and Client Secret, set the webhook URL, and check **enabled** for the `ACTIVITY`, `COMMON`, and `HEALTH` endpoints:

- Cluster: `https://wearables.charite.de/cloud/webhooks/garmin`
- Local dev: `<tunnel-url>/webhooks/garmin`

## Polar webhook setup

The same HTTPS ingress routes `https://wearables.charite.de/cloud/webhooks/polar` to the Polar handler. The participant signs in through the separate OAuth callback at `/cloud/callback`. Polar Flow is disabled in cluster deployments until all three project credentials (`POLAR_CLIENT_ID`, `POLAR_CLIENT_SECRET` and `POLAR_WEBHOOK_SECRET`) are projected from the existing cloud-connector SealedSecret. Register the webhook once per project AccessLink client after deploying the Polar receiver to obtain the signing key. The [Polar setup and verification guide](providers.md#polar-flow-setup-and-verification) covers registration, signing-key installation and a test with a new Flow event.

## Local Development & Tests

```bash
cd services/backend/cloud-connector
cp .env.example .env

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
pytest -q tests/
```

For local webhook testing, it is recommended to set up a `cloudflared` tunnel to expose the local webhook endpoint to the internet.
