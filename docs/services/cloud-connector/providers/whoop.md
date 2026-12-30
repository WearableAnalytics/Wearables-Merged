# WHOOP (API v2)

- **Provider key:** `whoop`
- **Auth:** OAuth 2.0 PKCE
- **Sync:** Periodic REST sync and v2 webhook signature verification with event fetch
- **Backfill:** Up to 90 days (pre-link history supported)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | WHOOP v2 Collection |
|---|---|---|
| Heart Rate & Resting HR | `HEART_RATE`, `RESTING_HEART_RATE` | Workouts, recovery |
| HRV, SpO2 & Skin Temp | `HEART_RATE_VARIABILITY`, `OXYGEN_SATURATION`, `SKIN_TEMPERATURE` | Recovery |
| Recovery & Sleep Score | `RECOVERY_SCORE`, `SLEEP_SCORE` | Recovery, sleep |
| Sleep Stages | `SLEEP`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE` | Sleep |
| Calories, Distance & Workouts | `ACTIVE_ENERGY_BURNED`, `DISTANCE_WALKING_RUNNING`, `EXERCISE_TIME` | Workouts |

## Device Model

- Extracts device metadata from recovery, sleep, workout, and webhook payloads into `sourceDeviceId` when provided by the API

## Notes

- WHOOP developer apps start at a 10-member cap until tiered production approval is granted
- Workout energy returned in kilojoules is converted to kcal during parsing
