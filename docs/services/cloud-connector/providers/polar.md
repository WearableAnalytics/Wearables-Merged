# Polar Flow (AccessLink v3)

- **Provider key:** `polar`
- **Auth:** OAuth 2.0 + AccessLink user registration
- **Sync:** Signed webhook notifications and periodic REST sync
- **Backfill:** Up to 28 days (post-registration only)
- **Runbook:** [Polar Flow runbook](../../../runbooks/polar-flow.md)

## Supported Metrics

See [Active Mappings](../../fhir-mapper-validator/mappings.md) for FHIR codes and units.

| Metric | Raw Type | AccessLink Source |
|---|---|---|
| Heart Rate | `HEART_RATE` | Continuous heart rate |
| Respiratory Rate | `RESPIRATORY_RATE` | Nightly Recharge |
| HRV (RMSSD) | `HEART_RATE_VARIABILITY_RMSSD` | Nightly Recharge |
| Sleep Stages & In Bed | `SLEEP_IN_BED`, `SLEEP_DEEP`, `SLEEP_LIGHT`, `SLEEP_REM`, `SLEEP_AWAKE` | Sleep |
| Sleep Score & Skin Temp | `SLEEP_SCORE`, `SKIN_TEMPERATURE` | Sleep |
| Steps, Calories, Distance | `STEPS`, `ACTIVE_ENERGY_BURNED`, `DISTANCE_DELTA` | Daily activity |
| Workouts | `WORKOUT_ELAPSED_TIME`, `WORKOUT_MEAN_HR`, `WORKOUT_MAX_HR`, `ACTIVE_ENERGY_BURNED`, `DISTANCE_WALKING_RUNNING` | Exercises |

## Device Model

- Uses the device name from exercise or summary payloads (for example Polar 360 or Polar Vantage) as `sourceDeviceId`, falling back to device ID if no model name is returned

## Notes

- AccessLink only provides data recorded after the participant registers with the client (no pre-link history)
- Large continuous heart-rate day bundles are split into smaller batches so they stay within Kafka message size limits
- Cluster webhooks stay disabled until the Polar client credentials and webhook secret are configured
