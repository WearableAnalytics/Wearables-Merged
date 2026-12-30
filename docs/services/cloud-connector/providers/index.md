# Providers & Limits

All providers are registered in `services/backend/cloud-connector/app/providers/__init__.py`.

## Implemented Providers

| Provider | Ecosystem | Auth | Sync & Webhooks | Details |
|---|---|---|---|---|
| `garmin` | [Garmin Connect](https://developer.garmin.com/gc-developer-program/overview/) | OAuth 2.0 PKCE | PUSH webhooks and async backfill | [Garmin](garmin.md) |
| `polar` | [Polar AccessLink v3](https://www.polar.com/accesslink-api/#polar-accesslink-api) | OAuth 2.0 + registration | Signed notifications and periodic REST sync | [Polar](polar.md) |
| `google_health` | [Google Health](https://developers.google.com/health) (Pixel Watch, Fitbit, Health Connect) | OAuth 2.0 PKCE | REST sync and notify-only webhooks | [Google Health](google-health.md) |
| `oura` | [Oura Ring Cloud v2](https://cloud.ouraring.com/v2/docs/) | OAuth 2.0 PKCE | REST sync and HMAC-SHA256 webhooks | [Oura](oura.md) |
| `whoop` | [WHOOP v2](https://developer.whoop.com/api) | OAuth 2.0 PKCE | REST sync and v2 webhooks | [WHOOP](whoop.md) |
| `withings` | [Withings Health](https://developer.withings.com/) | OAuth 2.0 PKCE | REST sync (webhooks currently logged only) | [Withings](withings.md) |

Credentials use `<PROVIDER>_CLIENT_ID` and `<PROVIDER>_CLIENT_SECRET`.

## Supported Metrics Matrix

The table below lists metrics currently parsed by Cloud Connector. Individual provider APIs may expose additional data types (for example extended scale metrics, ECG waveforms, or daily strain cycles) that are not ingested yet.

| Metric | Garmin | Polar | Google Health | Oura | WHOOP | Withings |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| Heart Rate | Yes | Yes | Yes | Yes | Yes | Yes |
| Resting Heart Rate | Yes | - | Yes | Yes | Yes | Yes |
| HRV (RMSSD) | Yes | Yes | Yes | Yes | Yes | - |
| SpO2 | Yes | - | Yes | Yes | Yes | Yes |
| Respiratory Rate | Yes | Yes | Yes | - | - | - |
| Blood Pressure | Yes | - | - | - | - | Yes |
| Body/Skin Temperature | Yes | Yes | Yes | - | Yes | Yes |
| Blood Glucose | - | - | Yes | - | - | - |
| ECG | Yes | - | - | - | - | - |
| Sleep Total & Stages | Yes | Yes | Yes | Yes | Yes | Yes |
| Sleep Score | Yes | Yes | Yes | Yes | Yes | Yes |
| Steps | Yes | Yes | Yes | Yes | - | Yes |
| Active/Basal Calories | Yes | Yes | Yes | Yes | Yes | Yes |
| Distance | Yes | Yes | Yes | Yes | Yes | Yes |
| Flights Climbed | Yes | - | Yes | - | - | - |
| Workouts/Activities | Yes | Yes | Yes | Yes | Yes | Yes |
| VO2 Max | Yes | - | Yes | Yes | - | - |
| Stress/Body Battery/Recovery | Yes | - | - | Yes | Yes | - |
| Weight/Body Fat/BMI | Yes | - | Yes | - | - | Yes |

## How Cloud Data Is Mapped

1. Each provider converts API or webhook payloads into the shared ingest format (instantaneous, cumulative, or duration points) and attaches the extracted device model and metadata (provider, granularity, workout details, local UTC offset)
2. Cloud Connector publishes these payloads to Kafka (`wearables-raw`), falling back to a local disk outbox if Kafka is unreachable
3. The FHIR Mapper maps every raw metric key through `mapping.yaml` to FHIR Observation codes, canonical units and storage tags. See [Active Mappings](../../fhir-mapper-validator/mappings.md) for all LOINC codes and units

## Provider Limits & Production Requirements

Most provider APIs have rate limits alongside testing caps and production approval steps:

| Provider | Scope | Testing Limit | Production Requirement |
|---|---|---|---|
| [Garmin](https://developer.garmin.com/gc-developer-program/overview/) | Garmin Devices (+ Activities & Sleep) | 1000 Users | Approval and/or Contract |
| [Polar](https://www.polar.com/accesslink-api/#security) | Watches & Straps | No User Limit, rate-limited (shared quota) | Register AccessLink client + participant auth |
| [Google Health](https://support.google.com/cloud/answer/10311615#zippy=%2Ctesting) | Pixel Watch, Fitbit (+ Health Connect) | 100 Users | Unlimited (App Verification & Security) |
| [Oura](https://cloud.ouraring.com/v2/docs#section/Getting-Started/Common-Questions) | Oura Ring | 10 Users | Unlimited (Approval) |
| [WHOOP](https://developer.whoop.com/docs/developing/rate-limiting) | WHOOP Strap | 10 Users | Tiered up to Unlimited |
| [Withings](https://developer.withings.com/developer-guide/v3/withings-solutions/withings-api-plans) | Scales, Blood Pressure, Watches | Sandbox Limit *(check Withings console)* | Unlimited (Review) |

For setup and cluster verification steps, see the [Polar Flow runbook](../../../runbooks/polar-flow.md) and [Google Health runbook](../../../runbooks/google-health.md).

## Historical Backfill & Downtime Recovery

Each provider exposes its backfill window and day presets via `GET /providers` so the mobile app adapts automatically:

- **Oura, Google Health, WHOOP, Withings:** Chunked REST backfill up to 90 days (pre-link history supported), plus periodic background sync with gap-fill on delayed app syncs and a staggered 12h reconciliation catch-up (at least 48h lookback, up to 90 days)
- **Polar:** Chunked REST backfill up to 28 days (post-registration only) plus periodic background sync
- **Garmin:** Async webhook backfill up to 90 days (requires higher Garmin tier and historical export consent)
