# Withings Health

- **Provider key:** `withings`
- **Auth:** OAuth 2.0 PKCE
- **Sync:** Periodic REST sync (webhooks currently logged only)
- **Backfill:** Up to 90 days (pre-link history supported)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | Withings Source |
|---|---|---|
| Weight & Body Fat | `BODY_MASS`, `BODY_FAT_PERCENTAGE` | Body measurements |
| Blood Pressure | `BLOOD_PRESSURE_SYSTOLIC`, `BLOOD_PRESSURE_DIASTOLIC` | Body measurements |
| Resting HR & Average HR | `RESTING_HEART_RATE`, `HEART_RATE` | Body measurements, sleep, daily activity |
| SpO2 & Temperature | `OXYGEN_SATURATION`, `BODY_TEMPERATURE`, `SKIN_TEMPERATURE` | Body measurements |
| Sleep & Sleep Score | `SLEEP`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE`, `SLEEP_SCORE` | Sleep summaries |
| Steps, Calories, Distance, Workouts | `STEP_COUNT`, `ACTIVE_ENERGY_BURNED`, `DISTANCE_WALKING_RUNNING`, `EXERCISE_TIME` | Daily activity, workouts |

## Device Model

- Fetches the user's device list during sync to map each measurement's device ID to its model name (for example Body+, BPM Connect, ScanWatch, Sleep Analyzer) in `sourceDeviceId`

## Notes

- Only real measurements are ingested; user goal records returned by the measurements endpoint are skipped
- Daily activity summaries are tagged with daily granularity to avoid midnight double-counting in the dashboard
