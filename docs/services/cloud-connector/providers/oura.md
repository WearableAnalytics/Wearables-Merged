# Oura Ring (Cloud API v2)

- **Provider key:** `oura`
- **Auth:** OAuth 2.0 PKCE
- **Sync:** Periodic REST sync and optional HMAC-SHA256 notify-only webhooks
- **Backfill:** Up to 90 days (pre-link history supported)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | Oura v2 Collection |
|---|---|---|
| Heart Rate & Resting HR | `HEART_RATE`, `RESTING_HEART_RATE` | Heart rate (5-min intervals), sleep |
| HRV & SpO2 | `HEART_RATE_VARIABILITY`, `OXYGEN_SATURATION` | Sleep, daily SpO2 |
| VO2 Max | `VO2_MAX` | VO2 max |
| Sleep, Sleep Score & Readiness | `SLEEP`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE`, `SLEEP_SCORE`, `RECOVERY_SCORE` | Sleep, daily sleep, daily readiness |
| Steps, Calories, Distance | `STEPS`, `ACTIVE_ENERGY_BURNED`, `DISTANCE_WALKING_RUNNING` | Daily activity, workouts |
| Workouts | `EXERCISE_TIME` | Workouts (with sport, calories, and distance metadata) |

## Device Model

- Queries the ring configuration endpoint and formats hardware type and design into readable labels (for example Gen 3 Horizon or Gen 5) stored in `sourceDeviceId`

## Notes

- Oura treats end dates as exclusive on date-filtered endpoints, so sync requests pad the end date by one day to avoid cutting off same-day records
- Oura has no dedicated heart-rate webhook, so any incoming webhook ping also triggers a recent heart-rate pull
- Webhook subscriptions expire after 90 days and are renewed automatically once within 30 days of expiry
- Older tokens missing the SpO2 scope do not abort the rest of the sync as long as other endpoints succeed
- Daily summary endpoints report midnight UTC totals and do not advance intraday gap-fill watermarks
