# Polar Flow Setup, Coverage & Operations

Polar Flow stays disabled until `POLAR_CLIENT_ID`, `POLAR_CLIENT_SECRET`, and `POLAR_WEBHOOK_SECRET` are provisioned in `cloud-connector-secrets`. Once those keys are added, Kubernetes refreshes the mounted secret and Polar Flow becomes active automatically without a restart or extra flag (direct Polar Bluetooth works independently).

## Setup & Verification

1. Use a project-owned AccessLink client in the [Polar portal](https://admin.polaraccesslink.com). Register the exact OAuth redirect URL, normally `https://wearables.charite.de/cloud/callback`.
2. Provision `POLAR_CLIENT_ID` and `POLAR_CLIENT_SECRET` via the [Sealed Secrets workflow](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/secrets/README.md#4-change-or-rotate-a-value):

   ```sh
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_CLIENT_ID
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_CLIENT_SECRET
   ```

3. Deploy the Polar receiver behind the shared cloud-connector ingress (`https://wearables.charite.de/cloud/webhooks/polar`). From `services/backend/cloud-connector`, register the webhook once to obtain the signing key:

   ```sh
   python -m app.register_polar_webhook https://wearables.charite.de/cloud/webhooks/polar /private/path/polar-webhook.key
   ```

4. Seal the returned webhook key and verify the active registration:

   ```sh
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_WEBHOOK_SECRET < /private/path/polar-webhook.key
   ./gitops/secrets/seal.sh check
   python -m app.register_polar_webhook --check https://wearables.charite.de/cloud/webhooks/polar /private/path/polar-webhook.key
   ```

5. In Wearables, link the study QR code, then open **Account → Data sources → Connect cloud provider → Connect Polar Flow → Sign in to Polar Flow**. For manual history, open **Active cloud connections → Send historical data** (7 days, 28 days, or specific day).
6. For Polar, both the day picker and range buttons call `POST /sync/polar/history` (`polar_date` ISO calendar date or `days` rolling window; `POST /sync/polar` remains available for earlier app versions).

## Coverage

| Flow data | Imported measurements |
|---|---|
| Continuous heart rate | Timestamped heart-rate samples |
| Sleep | Sleep window, light/deep/REM/awake totals, sleep score and nightly skin-temperature summary |
| Activity summary | Steps, active calories and distance estimated from steps |
| Completed exercise | Elapsed time, distance, energy, mean and maximum heart rate |
| Nightly Recharge | Time-stamped HRV and breathing samples within the sleep window |

Time-only samples use the device time zone supplied at linking (`POLAR_DEVICE_TIMEZONE` fallback defaults to `Europe/Berlin`).

## Operations & Verification

- Signed notifications are acknowledged after recording work in the connection store, with backoff retries for fetches and Kafka delivery. Completed notification markers are retained for 14 days.
- Run one connector process on a persistent, access-controlled volume; a multi-replica deployment would need a shared transactional store.
- Connected regression test: `POLAR_TEST_STACK=1 python -m pytest tests/test_polar_flow.py` (with `INGEST_TEST_INFLUX_TOKEN` matching `services/backend/importservice/tests/compose.yaml`).
- **Verification logs:** Local integration tests (2026-11-29/30) and local TLS/replay checks (2026-12-06) passed for all five subscribed event types (18 observations stored). Live end-to-end Polar delivery requires cluster deployment, webhook registration and a fresh Flow sync.
