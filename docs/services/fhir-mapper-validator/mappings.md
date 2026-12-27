# Active FHIR Mappings

This page is **automatically generated** from the FHIR mapping:

- **Repository file:** [`services/backend/fhir-mapper-validator/config/mapping.yaml`](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/services/backend/fhir-mapper-validator/config/mapping.yaml)
- **Edit on GitHub:** [Open in GitHub editor](https://github.com/WearableAnalytics/Wearables-Merged/edit/main/services/backend/fhir-mapper-validator/config/mapping.yaml)
- **Numeric Contract:** `wearables-numeric/2`

Total active measurement mappings: **53**

## `measurements.instantaneous` (30 metrics)

| Raw Type | Key | Code | Canonical Unit | Display | System |
|---|---|---|---|---|---|
| `POLAR_SKIN_CONTACT` | `polar-skin-contact` | `polar-skin-contact` | `1` | Polar skin contact detected | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `POLAR_PPI_ERROR_ESTIMATE` | `polar-ppi-error-estimate` | `polar-ppi-error-estimate` | `ms` | Polar PPI error estimate | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `PULSE_TO_PULSE_INTERVAL` | `pulse-to-pulse-interval` | `pulse-to-pulse-interval` | `ms` | Optical pulse-to-pulse interval | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `SKIN_TEMPERATURE` | `skin-temperature` | `skin-temperature` | `Cel` | Skin temperature | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `POLAR_WORKOUT_MEAN_HR` | `polar-workout-mean-hr` | `polar-workout-mean-hr` | `/min` | Polar workout mean heart rate | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `POLAR_WORKOUT_MAX_HR` | `polar-workout-max-hr` | `polar-workout-max-hr` | `/min` | Polar workout maximum heart rate | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `HEART_RATE_VARIABILITY_SDNN` | `heart-rate-variability-sdnn` | `80404-7` | `ms` | Heart Rate Variability Standard Deviation | `http://loinc.org/` |
| `HEART_RATE` | `heart-rate` | `8867-4` | `/min` | Heart Rate (bpm) | `http://loinc.org/` |
| `RESTING_HEART_RATE` | `resting-heart-rate` | `40443-4` | `/min` | Resting heart rate (bpm) | `http://loinc.org/` |
| `WALKING_HEART_RATE` | `walking-heart-rate` | `69001-6` | `/min` | Walking / Standing heart rate | `http://loinc.org/` |
| `RESPIRATORY_RATE` | `respiratory-rate` | `76528-9` | `/min` | Breath rate spontaneous | `http://loinc.org/` |
| `HEART_RATE_VARIABILITY_RMSSD` | `heart-rate-variability-rmssd` | `hrv-rmssd` | `ms` | Heart rate variability RMSSD | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `BASAL_METABOLIC_RATE` | `basal-metabolic-rate` | `basal-metabolic-rate` | `kcal/d` | Basal metabolic rate | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `VO2_MAX` | `vo2-max` | `94122-9` | `mL/kg/min` | Oxygen consumption (VO2)/Body weight [Volume Rate Content] --peak during exercise | `http://loinc.org/` |
| `STRESS_LEVEL` | `stress-level` | `stress-level` | `1` | Stress level | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `BODY_BATTERY` | `body-battery` | `body-battery` | `%` | Body battery | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `DISTANCE_DELTA` | `distance-delta` | `distance-delta` | `m` | Distance delta | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `HEART_RATE_VARIABILITY` | `heart-rate-variability` | `80404-7` | `ms` | Heart Rate Variability Standard Deviation | `http://loinc.org/` |
| `OXYGEN_SATURATION` | `oxygen-saturation` | `2708-6` | `%` | Oxygen saturation in Arterial blood | `http://loinc.org/` |
| `BLOOD_OXYGEN` | `blood-oxygen` | `2708-6` | `%` | Oxygen saturation in Arterial blood | `http://loinc.org/` |
| `WEIGHT` | `weight` | `29463-7` | `kg` | Body weight | `http://loinc.org/` |
| `BODY_MASS_INDEX` | `body-mass-index` | `39156-5` | `kg/m2` | Body mass index (BMI) [Ratio] | `http://loinc.org/` |
| `RECOVERY_SCORE` | `recovery-score` | `recovery-score` | `1` | Recovery score | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `SLEEP_SCORE` | `sleep-score` | `sleep-score` | `1` | Sleep score | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `SLEEP_SESSION` | `sleep-session` | `sleep-session` | `min` | Sleep session duration | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |
| `BMI` | `bmi` | `39156-5` | `kg/m2` | Body mass index (BMI) [Ratio] | `http://loinc.org/` |
| `BODY_FAT_PERCENTAGE` | `body-fat-percentage` | `41982-0` | `%` | Percentage of body fat Measured | `http://loinc.org/` |
| `BODY_FAT` | `body-fat` | `41982-0` | `%` | Percentage of body fat Measured | `http://loinc.org/` |
| `BLOOD_GLUCOSE` | `blood-glucose` | `2339-0` | `mg/dL` | Glucose [Mass/volume] in Blood | `http://loinc.org/` |
| `BODY_TEMPERATURE` | `body-temperature` | `8310-5` | `Cel` | Body temperature | `http://loinc.org/` |

## `measurements.cumulative` (10 metrics)

| Raw Type | Key | Code | Canonical Unit | Display | System |
|---|---|---|---|---|---|
| `POLAR_ACTIVITY_MET` | `polar-activity-met` | `polar-activity-met` | `1` | Polar activity metabolic equivalent | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `DISTANCE_DELTA` | `distance-delta` | `distance-delta` | `m` | Distance covered | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `STEPS` | `steps` | `55423-8` | `1` | Number of steps taken pedometer | `http://loinc.org/` |
| `FLIGHTS_CLIMBED` | `flights-climbed` | `100304-5` | `1` | Flights climbed | `http://loinc.org/` |
| `FLOORS_CLIMBED` | `floors-climbed` | `100304-5` | `1` | Flights climbed | `http://loinc.org/` |
| `ACTIVE_ENERGY_BURNED` | `active-energy-burned` | `93819-1` | `kcal` | Calories burned during activity | `http://loinc.org/` |
| `BASAL_ENERGY_BURNED` | `basal-energy-burned` | `55424-6` | `kcal` | Calories burned pedometer | `http://loinc.org/` |
| `TOTAL_CALORIES_BURNED` | `total-calories-burned` | `41981-2` | `kcal` | Calories burned total | `http://loinc.org/` |
| `DISTANCE_WALKING_RUNNING` | `distance-walking-running` | `93817-5` | `m` | Running distance | `http://loinc.org/` |
| `DISTANCE_CYCLING` | `distance-cycling` | `distance-cycling` | `m` | Cycling distance | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types` |

## `measurements.duration` (13 metrics)

| Raw Type | Key | Code | Canonical Unit | Display | System |
|---|---|---|---|---|---|
| `EXERCISE_TIME` | `exercise-time` | `74009-2` | `min` | Exercise Duration / Exercise Frequency | `http://loinc.org/` |
| `SLEEP_IN_BED` | `sleep-in-bed` | `103213-5` | `min` | Duration in bed | `http://loinc.org/` |
| `SLEEP_AWAKE` | `sleep-awake` | `93828-2` | `min` | Nighttime awakening duration | `http://loinc.org/` |
| `SLEEP_ASLEEP` | `sleep-asleep` | `93832-4` | `min` | Sleep duration | `http://loinc.org/` |
| `SLEEP` | `sleep` | `93832-4` | `min` | Sleep duration | `http://loinc.org/` |
| `SLEEP_DEEP` | `sleep-deep` | `93831-6` | `min` | Deep sleep duration | `http://loinc.org/` |
| `SLEEP_REM` | `sleep-rem` | `93829-0` | `min` | REM sleep duration | `http://loinc.org/` |
| `SLEEP_ASLEEP_CORE` | `sleep-asleep-core` | `93830-8` | `min` | Light sleep duration | `http://loinc.org` |
| `SLEEP_ASLEEP_DEEP` | `sleep-asleep-deep` | `93831-6` | `min` | Deep sleep duration | `http://loinc.org/` |
| `SLEEP_ASLEEP_REM` | `sleep-asleep-rem` | `93829-0` | `min` | REM sleep duration | `http://loinc.org/` |
| `SLEEP_LIGHT` | `sleep-light` | `93830-8` | `min` | Light sleep duration | `http://loinc.org` |
| `WORKOUT_ELAPSED_TIME` | `workout-elapsed-time` | `workout-elapsed-time` | `min` | Workout elapsed duration | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
| `WORKOUT_ACTIVE_TIME` | `workout-active-time` | `workout-active-time` | `min` | Workout active duration | `https://wearableanalytics.github.io/fhir/CodeSystem/measurement` |
