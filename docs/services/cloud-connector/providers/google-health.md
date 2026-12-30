# Google Health (Pixel Watch, Fitbit & Health Connect)

- **Provider key:** `google_health` (app alias `fitbit`)
- **Auth:** OAuth 2.0 PKCE (Google Cloud OAuth Consent Screen in Production mode)
- **Sync:** Google Health API v4 REST sync (with `:reconcile` enabled by default) and optional notify-only webhooks
- **Backfill:** Up to 90 days (pre-link history supported)
- **Runbook:** [Google Health runbook](../../../runbooks/google-health.md)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | Google Health v4 Data Type |
|---|---|---|
| Heart Rate & Resting HR | `HEART_RATE`, `RESTING_HEART_RATE` | Heart rate, daily resting HR |
| HRV & SpO2 | `HEART_RATE_VARIABILITY`, `OXYGEN_SATURATION` | Daily HRV, SpO2 |
| Respiratory Rate | `RESPIRATORY_RATE` | Daily respiratory rate |
| Blood Glucose & Body Temp | `BLOOD_GLUCOSE`, `BODY_TEMPERATURE` | Blood glucose, body temperature |
| Weight & Body Fat | `WEIGHT`, `BODY_FAT_PERCENTAGE` | Weight, body fat |
| VO2 Max | `VO2_MAX` | VO2 max and run VO2 max |
| Sleep & Sleep Score | `SLEEP`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE`, `SLEEP_SCORE` | Sleep |
| Steps, Distance, Calories, Flights | `STEPS`, `DISTANCE_WALKING_RUNNING`, `ACTIVE_ENERGY_BURNED`, `FLIGHTS_CLIMBED` | Steps, distance, active calories, floors |
| Workouts | `EXERCISE_TIME` | Exercise (with sport/activity metadata) |

## Device Model

- Extracts manufacturer and model from the data source (for example Pixel Watch 4 or Fitbit Charge 6) into `sourceDeviceId`
- When hardware fields are missing for synced third-party apps, falls back to the source app package (for example Garmin Connect with watch form factor becomes Garmin Watch)
- Phone form factors are not appended to brand names. The rebranded Fitbit app package is ignored as an app-only fallback, but keeping actual Fitbit hardware models

## Notes

- Google Health v4 returns 64-bit integer fields as strings in JSON. Numeric parsing handles both strings and numbers
- Keeping the Google Cloud OAuth Consent Screen in Testing mode causes refresh tokens to expire after 7 days. Switching to Production mode removes this limit (up to 100 users with an unverified-app warning before formal Google verification)
