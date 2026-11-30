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

1. Register the study application in the [Polar AccessLink portal](https://admin.polaraccesslink.com). Use the project's real application details. Register the exact connector callback URL configured by `OAUTH_REDIRECT_URI`, including its public path (typically `/cloud/callback`).
2. Supply `POLAR_CLIENT_ID` and `POLAR_CLIENT_SECRET` to the connector at runtime. Use the local environment or the cloud-connector Kubernetes Secret. Polar receives the participant's approval on its own website. The connector registers an opaque member ID with AccessLink and saves the verified Polar user ID against the authenticated study participant. A Polar account can belong to one active study participant in this deployment.
3. For automatic delivery, expose the connector's HTTPS webhook URL to Polar. AccessLink supports one webhook per application. Check existing registrations with the project owner first. From `services/backend/cloud-connector` with its Python dependencies installed, run the following with the client credentials in the environment. The command creates a new webhook and saves its signing key once to a new, owner-readable private file.

   ```sh
   python -m app.register_polar_webhook https://YOUR-STUDY-HOST/cloud/webhooks/polar /private/path/polar-webhook.key
   ```

4. Supply that file's value as `POLAR_WEBHOOK_SECRET` and restart the connector. Keep the key separate from the OAuth client secret. During registration the endpoint accepts Polar's initial PING. Data notifications require a signature over the original request bytes.
5. In Wearables, link the study QR code, then open **Account → Data sources → Connect cloud provider → Connect Polar Flow → Sign in to Polar Flow**. After consent, open **Active cloud connections → Send historical data** under Polar Flow. Select 7 days, 28 days or **Choose a specific day**. The connector uses the linked band time zone for the selected date and limits the range to the active link. This also works independently of webhook setup. A previously linked account with a missing or incorrect Polar ID should be disconnected and linked again.
6. Sync the participant's band to Flow. Verify the selected day under **Case → General data → Stored readings**, with the case, source and time window selected. The app reports the number of readings accepted for processing. The connector can retain batches in its outbox while Kafka is unavailable. Verify storage separately in the dashboard.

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

## Historical Backfill & Downtime Recovery

Each provider defines its own `max_backfill_days` and day presets (`backfill_day_options`), exposed via `GET /providers` so the mobile app uses automatically:

- **Oura, Google Health, Whoop, Withings:** Chunked REST backfill up to 90 days (pre link history supported), plus periodic background sync from `last_synced_at` to catch up after server downtime
- **Polar:** Chunked REST backfill up to 28 days (Sleep window, post registration only) plus periodic background sync
- **Garmin:** Async webhook backfill up to 90 days (requires higher Garmin tier and `HISTORICAL_DATA_EXPORT` consent)
