# Providers & Limits

Registered in `services/backend/cloud-connector/app/providers/__init__.py`.

## Implemented Providers

| Provider Key | Ecosystem | Auth Flow | Sync & Webhooks |
|---|---|---|---|
| `garmin` | [Garmin Connect](https://developer.garmin.com/gc-developer-program/overview/) | OAuth 2.0 PKCE | PUSH webhooks (primary) + REST backfill or `mock_data` (HR, HRV, sleep, SpO2, stress, ECG, activities) |
| `polar` | [Polar AccessLink v3](https://www.polar.com/accesslink-api/#polar-accesslink-api) | OAuth 2.0 + user registration | Signed notifications and shared history imports for heart rate, sleep, activity, workouts and nightly recovery |
| `google_health` | [Google Health](https://developers.google.com/health) (Fitbit, Pixel Watch & Health Connect) | OAuth 2.0 PKCE | REST sync (sleep stages, 24/7 & resting HR, activities, SpO2, respiration; Pub/Sub pings currently logged only) |
| `oura` | [Oura Ring Cloud v2](https://cloud.ouraring.com/v2/docs/) | OAuth 2.0 PKCE | REST sync (sleep stages, readiness, resting HR, HRV, continuous HR, workouts, SpO2; webhooks currently logged only) |
| `whoop` | [WHOOP v2](https://developer.whoop.com/api) | OAuth 2.0 PKCE | REST sync (recovery, HRV, skin temp, sleep stages, workouts, cycles) + v2 webhook parsing |
| `withings` | [Withings Health](https://developer.withings.com/) | OAuth 2.0 PKCE | REST sync (body weight, body fat, blood pressure, resting HR, SpO2, temperature, sleep, workouts; webhooks currently logged only) |

Credentials use `<PROVIDER>_CLIENT_ID` and `<PROVIDER>_CLIENT_SECRET`.

## Provider Limits & Production Requirements

Most provider APIs have rate limits alongside different testing limits and production approvals (links go to the respective provider, limit or verification docs):

| Provider | Scope | Testing Limit | Production Requirement |
|---|---|---|---|
| [Garmin](https://developer.garmin.com/gc-developer-program/overview/) | Garmin Devices (+ Activities & Sleep) | 1000 Users | Approval and/or Contract |
| [Polar](https://www.polar.com/accesslink-api/#security) | Watches & Straps | Shared application quota | Register an AccessLink client and obtain participant authorization |
| [Google Health](https://support.google.com/cloud/answer/10311615#zippy=%2Ctesting) | Fitbit, Pixel (+ Health Connect) | 100 Users | Unlimited (App Verification & Security) |
| [Oura](https://cloud.ouraring.com/v2/docs#section/Getting-Started/Common-Questions) | Oura Ring | 10 Users | Unlimited (Approval) |
| [Whoop](https://developer.whoop.com/docs/developing/rate-limiting) | Whoop Strap | 10 Users | Tiered up to Unlimited |
| [Withings](https://developer.withings.com/developer-guide/v3/withings-solutions/withings-api-plans) | Scales, Blood Pressure, Watches | Sandbox Limit *(check Withings console)* | Unlimited (Review) |

## Polar Flow setup and verification

Cluster deployments show **Polar Flow is unavailable for this study** until the connector can read the project's client ID, client secret and webhook signing key. Direct Polar Bluetooth remains available. The registration PING is available during setup. The mounted secret refreshes through Kubernetes, so adding the three keys needs no additional enable switch or connector restart.

1. Use a project-owned AccessLink client in the [Polar portal](https://admin.polaraccesslink.com). Register the exact OAuth redirect URL, normally `https://wearables.charite.de/cloud/callback`. This callback completes participant sign-in. Polar sends measurement notifications to a different URL in step 3.
2. Use the existing [Sealed Secrets workflow](../../../gitops/secrets/README.md#4-change-or-rotate-a-value) for `cloud-connector/cloud-connector-secrets`. The two OAuth key names already exist in the production manifest. Use their project-owned values for registration. To provision or replace them, run the following from the repository root and supply values at the hidden prompts.

   ```sh
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_CLIENT_ID
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_CLIENT_SECRET
   ```

3. Deploy the Polar receiver behind the shared cloud-connector ingress. The cluster webhook is `https://wearables.charite.de/cloud/webhooks/polar`. Use the intended environment's hostname and client credentials. From `services/backend/cloud-connector`, run the command below with its Python dependencies installed. It checks Polar's registry and sends a harmless PING to the receiver before requesting the client's single webhook. An existing subscription or a generic HTTP 200 from an older connector stops creation. Polar sends its own PING during creation and returns the signing key once. The command saves the key to a new private file.

   ```sh
   python -m app.register_polar_webhook https://wearables.charite.de/cloud/webhooks/polar /private/path/polar-webhook.key
   ```

4. From the repository root seal the key returned by Polar, then submit the encrypted manifest through the usual GitOps review and release process.

   ```sh
   ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets POLAR_WEBHOOK_SECRET < /private/path/polar-webhook.key
   ./gitops/secrets/seal.sh check
   ```

   Wait for the secret update to reach the running connector. During initial setup the receiver only acknowledges PING until the signing key is installed. It then verifies HMAC-SHA256 over the original bytes for both PING and data events. Verify the active registration, callback URL, required event subscriptions and installed key using the command below. It sends a signed test PING and leaves the subscription unchanged.

   ```sh
   python -m app.register_polar_webhook --check https://wearables.charite.de/cloud/webhooks/polar /private/path/polar-webhook.key
   ```
5. In Wearables, link the study QR code, then open **Account → Data sources → Connect cloud provider → Connect Polar Flow → Sign in to Polar Flow**. After consent, open **Active cloud connections → Send historical data** under Polar Flow. Select 7 days, 28 days or **Choose a specific day**. The connector uses the linked band time zone for the selected date and limits the range to the active link. For local Compose runs using environment variables, manual history also works with only the OAuth credentials. Cluster deployments require all three keys. A previously linked account with a missing or incorrect Polar ID should be disconnected and linked again.
6. Sync the participant's band to Flow. Verify the selected day under **Case → General data → Stored readings**, with the case, source and time window selected. The app reports the number of readings accepted for processing. The connector can retain batches in its outbox while Kafka is unavailable. Verify storage separately in the dashboard.

For a live webhook acceptance test, sync a new supported measurement after linking the test participant. Confirm a matching event in the connector's persistent queue for that connection, then its completion after Kafka acknowledgement, and the reading for the same case in the dashboard. A history import or periodic sync can also populate the dashboard, so the queue entry is needed to attribute delivery to the webhook.

### Coverage

| Flow data | Imported measurements |
|---|---|
| Continuous heart rate | Timestamped heart-rate samples |
| Sleep | Sleep window, light/deep/REM/awake totals, sleep score and available nightly skin-temperature summary |
| Activity summary | Steps, active calories and distance estimated from steps |
| Completed exercise | Elapsed time, distance, energy, mean and maximum heart rate |
| Nightly Recharge | Time-stamped HRV and breathing samples within the known sleep window |

Polar controls which records are available by device, endpoint, consent and date. A linked account can have days with no readings. Nightly skin temperature is a daily summary assigned to its local calendar date. Time-only samples use the device time zone supplied by the phone at linking. `POLAR_DEVICE_TIMEZONE` is the fallback for older clients and defaults to Europe/Berlin. Re-link when the band changes time zone. Historical device-local times from travel may need independent offset information.

### Operations

The connector acknowledges a signed notification after recording its work in the existing connection store. Its worker fetches only from configured Polar endpoints, retries failed fetches and Kafka deliveries with backoff, and checks the link again before publishing. Stable source record IDs survive replays. The store retains completed notification markers for 14 days during active delivery. A patient disconnect removes queued events along with the link. Delivery is at least once: a crash after Kafka acknowledgement can cause a repeated publication.

Run one connector process on a persistent, access-controlled volume. The existing JSON store holds OAuth tokens and pending work. Use encrypted storage for a deployment. A multi-replica deployment would need a shared transactional store. If Polar deactivates its webhook after prolonged delivery failures, check and reactivate the registered webhook in AccessLink.

The connected regression test uses synthetic Polar API responses and real Kafka, Java/FHIR mapping, Telegraf and InfluxDB. It uses the isolated compose stack in `services/backend/importservice/tests/compose.yaml` (Kafka, InfluxDB and Telegraf) and a packaged mapper JAR. From the connector directory run `POLAR_TEST_STACK=1 python -m pytest tests/test_polar_flow.py` with the same `INGEST_TEST_INFLUX_TOKEN` as that stack. A live acceptance run also requires a registered client, an authorized Flow account, a band synced to that account and a reachable webhook.

### Local verification on 29 November 2026

The local integration test submitted the same synthetic Flow day twice. All 18 expected observations appeared through the case dashboard's stored-readings query with their dates and case identity. The connector tests also exercised a signed event, a restart with pending work, a failed publication followed by a retry, and disconnect during a provider outage. The Flutter tests and the unsigned iOS release build passed. A subsequent local test on 30 November verified real Flow authorization and imported an actual Flow day through the shared history endpoint. The case dashboard query returned all eight readings. Delivery from Polar to a public HTTPS webhook remains to be tested.

### HTTPS verification on 6 December 2026

The shared public cluster URL answered a diagnostic PING with the generic connector response. On the Polar branch, a local TLS test verified initial registration PING handling, rejection of unsigned data, and persistence of one work item after replaying a signed notification. The connected regression used synthetic AccessLink responses for all five subscribed event types. After replay, the case dashboard query returned the 18 expected observations through Kafka, the Java mapper, Telegraf and InfluxDB. End-to-end verification with a notification sent by Polar still requires deployment, registration and a fresh Flow sync.

## Historical Backfill & Downtime Recovery

Each provider defines its own `max_backfill_days` and day presets (`backfill_day_options`), exposed via `GET /providers` so the mobile app uses automatically:

- **Oura, Google Health, Whoop, Withings:** Chunked REST backfill up to 90 days (pre link history supported), plus periodic background sync from `last_synced_at` to catch up after server downtime
- **Polar:** Chunked REST backfill up to 28 days (Sleep window, post registration only) plus periodic background sync
- **Garmin:** Async webhook backfill up to 90 days (requires higher Garmin tier and `HISTORICAL_DATA_EXPORT` consent)
