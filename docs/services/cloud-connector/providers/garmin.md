# Garmin Connect

- **Provider key:** `garmin`
- **Auth:** OAuth 2.0 PKCE
- **Sync:** PUSH webhooks (no periodic REST polling) and async webhook backfill
- **Backfill:** Up to 90 days (requires higher Garmin developer tier and historical export consent)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | Source Summary |
|---|---|---|
| Heart Rate & Resting HR | `HEART_RATE`, `RESTING_HEART_RATE` | Daily summaries |
| HRV (RMSSD) | `HEART_RATE_VARIABILITY_RMSSD` | HRV summaries |
| SpO2 & Respiratory Rate | `BLOOD_OXYGEN`, `RESPIRATORY_RATE` | PulseOx and respiration |
| Stress & Body Battery | `STRESS_LEVEL`, `BODY_BATTERY` | Stress details |
| Skin Temperature & ECG | `BODY_TEMPERATURE`, `ELECTROCARDIOGRAM` | Skin temperature and ECG |
| Blood Pressure | `BLOOD_PRESSURE_SYSTOLIC`, `BLOOD_PRESSURE_DIASTOLIC` | Blood pressure summaries |
| Body Composition | `WEIGHT`, `BODY_FAT_PERCENTAGE`, `BODY_MASS_INDEX` | Body composition |
| VO2 Max | `VO2_MAX` | User metrics |
| Sleep & Sleep Score | `SLEEP_ASLEEP`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE`, `SLEEP_SCORE` | Sleep summaries |
| Steps, Calories, Distance, Flights | `STEPS`, `ACTIVE_ENERGY_BURNED`, `BASAL_ENERGY_BURNED`, `DISTANCE_WALKING_RUNNING`, `FLIGHTS_CLIMBED` | Daily summaries, epochs, activities |
| Workouts | `EXERCISE_TIME` | Activities (with sport, pace, and HR metadata) |

## Device Model

- Garmin Health API v2.1 reconciles multi-device data per user on Garmin's side and does not include a device model on general health summaries (dailies, sleep, HRV, PulseOx, respiration)
- Device model names are only provided on Activity API payloads and attached per item as `sourceDeviceId` alongside the item's local UTC offset

## Notes

- Daily summaries are tagged as daily granularity while epochs are 15-minute intervals, so the dashboard avoids double-counting daily and intraday totals
- Workout average and max heart rate are stored as metadata on `EXERCISE_TIME` instead of creating a synthetic heart-rate point at workout start
- Starter developer accounts cannot trigger historical backfill. The app automatically disables the backfill button when the required permission is missing
