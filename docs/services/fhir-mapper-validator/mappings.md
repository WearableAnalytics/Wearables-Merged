# Active FHIR Mappings

This page is **automatically generated** from the FHIR mapping:

- **Repository file:** [services/backend/fhir-mapper-validator/config/mapping.yaml](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/services/backend/fhir-mapper-validator/config/mapping.yaml)
- **Edit on GitHub:** [Open in GitHub editor](https://github.com/WearableAnalytics/Wearables-Merged/edit/main/services/backend/fhir-mapper-validator/config/mapping.yaml)
- **Numeric Contract:** wearables-numeric/2
- **Code systems:** LOINC (`http://loinc.org/`), Custom (`https://wearableanalytics.github.io/fhir/CodeSystem/measurement`)

Total active measurement mappings: **54**

## Instantaneous (31 metrics)

| Raw Type | Key | Code | Unit | Display | System |
|---|---|---|---|---|---|
| `SKIN_CONTACT` | skin-contact | skin-contact | 1 | Skin contact detected | Custom |
| `PPI_ERROR_ESTIMATE` | ppi-error-estimate | ppi-error-estimate | ms | PPI error estimate | Custom |
| `PULSE_TO_PULSE_INTERVAL` | pulse-to-pulse-interval | pulse-to-pulse-interval | ms | Optical pulse-to-pulse interval | Custom |
| `SKIN_TEMPERATURE` | skin-temperature | skin-temperature | Cel | Skin temperature | Custom |
| `WORKOUT_MEAN_HR` | workout-mean-hr | workout-mean-hr | /min | Workout mean heart rate | Custom |
| `WORKOUT_MAX_HR` | workout-max-hr | workout-max-hr | /min | Workout maximum heart rate | Custom |
| `HEART_RATE_VARIABILITY_SDNN` | heart-rate-variability-sdnn | 80404-7 | ms | Heart Rate Variability Standard Deviation | LOINC |
| `HEART_RATE` | heart-rate | 8867-4 | /min | Heart Rate (bpm) | LOINC |
| `RESTING_HEART_RATE` | resting-heart-rate | 40443-4 | /min | Resting heart rate (bpm) | LOINC |
| `WALKING_HEART_RATE` | walking-heart-rate | 69001-6 | /min | Walking / Standing heart rate | LOINC |
| `RESPIRATORY_RATE` | respiratory-rate | 76528-9 | /min | Breath rate spontaneous | LOINC |
| `HEART_RATE_VARIABILITY_RMSSD` | heart-rate-variability-rmssd | hrv-rmssd | ms | Heart rate variability RMSSD | Custom |
| `BASAL_METABOLIC_RATE` | basal-metabolic-rate | basal-metabolic-rate | kcal/d | Basal metabolic rate | Custom |
| `VO2_MAX` | vo2-max | 94122-9 | mL/kg/min | Oxygen consumption (VO2)/Body weight [Volume Rate Content] --peak during exercise | LOINC |
| `STRESS_LEVEL` | stress-level | stress-level | 1 | Stress level | Custom |
| `BODY_BATTERY` | body-battery | body-battery | % | Body battery | Custom |
| `DISTANCE_DELTA` | distance-delta | distance-delta | m | Distance delta | Custom |
| `HEART_RATE_VARIABILITY` | heart-rate-variability | 80404-7 | ms | Heart Rate Variability Standard Deviation | LOINC |
| `OXYGEN_SATURATION` | oxygen-saturation | 2708-6 | % | Oxygen saturation in Arterial blood | LOINC |
| `BLOOD_OXYGEN` | blood-oxygen | 2708-6 | % | Oxygen saturation in Arterial blood | LOINC |
| `WEIGHT` | weight | 29463-7 | kg | Body weight | LOINC |
| `BODY_MASS_INDEX` | body-mass-index | 39156-5 | kg/m2 | Body mass index (BMI) [Ratio] | LOINC |
| `ELECTROCARDIOGRAM` | electrocardiogram | 11524-6 | /min | EKG study | LOINC |
| `RECOVERY_SCORE` | recovery-score | recovery-score | 1 | Recovery score | Custom |
| `SLEEP_SCORE` | sleep-score | sleep-score | 1 | Sleep score | Custom |
| `SLEEP_SESSION` | sleep-session | sleep-session | min | Sleep session duration | Custom |
| `BMI` | bmi | 39156-5 | kg/m2 | Body mass index (BMI) [Ratio] | LOINC |
| `BODY_FAT_PERCENTAGE` | body-fat-percentage | 41982-0 | % | Percentage of body fat Measured | LOINC |
| `BODY_FAT` | body-fat | 41982-0 | % | Percentage of body fat Measured | LOINC |
| `BLOOD_GLUCOSE` | blood-glucose | 2339-0 | mg/dL | Glucose [Mass/volume] in Blood | LOINC |
| `BODY_TEMPERATURE` | body-temperature | 8310-5 | Cel | Body temperature | LOINC |

## Cumulative (10 metrics)

| Raw Type | Key | Code | Unit | Display | System |
|---|---|---|---|---|---|
| `ACTIVITY_MET` | activity-met | activity-met | 1 | Activity metabolic equivalent | Custom |
| `DISTANCE_DELTA` | distance-delta | distance-delta | m | Distance covered | Custom |
| `STEPS` | steps | 55423-8 | 1 | Number of steps taken pedometer | LOINC |
| `FLIGHTS_CLIMBED` | flights-climbed | 100304-5 | 1 | Flights climbed | LOINC |
| `FLOORS_CLIMBED` | floors-climbed | 100304-5 | 1 | Flights climbed | LOINC |
| `ACTIVE_ENERGY_BURNED` | active-energy-burned | 93819-1 | kcal | Calories burned during activity | LOINC |
| `BASAL_ENERGY_BURNED` | basal-energy-burned | 55424-6 | kcal | Calories burned pedometer | LOINC |
| `TOTAL_CALORIES_BURNED` | total-calories-burned | 41981-2 | kcal | Calories burned total | LOINC |
| `DISTANCE_WALKING_RUNNING` | distance-walking-running | 93817-5 | m | Running distance | LOINC |
| `DISTANCE_CYCLING` | distance-cycling | distance-cycling | m | Cycling distance | Custom |

## Duration (13 metrics)

| Raw Type | Key | Code | Unit | Display | System |
|---|---|---|---|---|---|
| `EXERCISE_TIME` | exercise-time | 74009-2 | min | Exercise Duration / Exercise Frequency | LOINC |
| `SLEEP_IN_BED` | sleep-in-bed | 103213-5 | min | Duration in bed | LOINC |
| `SLEEP_AWAKE` | sleep-awake | 93828-2 | min | Nighttime awakening duration | LOINC |
| `SLEEP_ASLEEP` | sleep-asleep | 93832-4 | min | Sleep duration | LOINC |
| `SLEEP` | sleep | 93832-4 | min | Sleep duration | LOINC |
| `SLEEP_DEEP` | sleep-deep | 93831-6 | min | Deep sleep duration | LOINC |
| `SLEEP_REM` | sleep-rem | 93829-0 | min | REM sleep duration | LOINC |
| `SLEEP_ASLEEP_CORE` | sleep-asleep-core | 93830-8 | min | Light sleep duration | LOINC |
| `SLEEP_ASLEEP_DEEP` | sleep-asleep-deep | 93831-6 | min | Deep sleep duration | LOINC |
| `SLEEP_ASLEEP_REM` | sleep-asleep-rem | 93829-0 | min | REM sleep duration | LOINC |
| `SLEEP_LIGHT` | sleep-light | 93830-8 | min | Light sleep duration | LOINC |
| `WORKOUT_ELAPSED_TIME` | workout-elapsed-time | workout-elapsed-time | min | Workout elapsed duration | Custom |
| `WORKOUT_ACTIVE_TIME` | workout-active-time | workout-active-time | min | Workout active duration | Custom |
