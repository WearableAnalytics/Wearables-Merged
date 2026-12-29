# Data Analytics Layer (aka. ML Pipeline) 

## Deployment

### Prerequisites

#### Tools
- Kubernetes cluster with `kubectl` configured
- Helm 3
- Docker (for building images)

#### Input and output destinations
The following should be deployed first from the main platrofm:
- Kafka cluster reachable from within the cluster
- InfluxDB reachable from within the cluster

### 1. Spark jobs image

CI builds the image `ghcr.io/wearableanalytics/wearables-streaming-ml-pipeline` from `spark_jobs/Dockerfile` (`.github/workflows/publish-images.yml`, linux/amd64) on every change under `spark_jobs/`, and publishes it on `main` as `latest` and as the commit SHA. Pull requests only build it.

By hand, e.g. to test an image before the merge: `./build.sh` (needs `docker login ghcr.io` with a token that may write packages). The cluster nodes are amd64: on another machine (e.g. Apple Silicon) use `docker buildx build --platform linux/amd64 -f spark_jobs/Dockerfile -t ghcr.io/wearableanalytics/wearables-streaming-ml-pipeline:latest --push .` instead.

### 2. Runtime Secrets

The Secrets of this stack are SealedSecrets in [`gitops/secrets/prod`](../../secrets/README.md), deployed by the Argo CD application `secrets`. To add or change a value use `gitops/secrets/seal.sh`.

### 3. Deploy with Argo CD

Production runs the stack as Argo CD applications (production only, `gitops/setup/argocd/apps/values.yaml`), synced automatically from `main`:

| Application | Path | Namespace |
|---|---|---|
| `ml-argo-workflows` | `argo/` (Kustomize) | `ml-pipeline-argo` |
| `ml-postgres-setup` | `SCRIPTS/postgres_setup/` (Kustomize) | `prod-postgres` |
| `ml-seaweedfs` | `seaweedfs/` (Helm release `seaweedfs`) | `ml-pipeline-seaweedfs` |
| `ml-seaweedfs-setup` | `SCRIPTS/seaweedfs_setup/` (Kustomize) | `ml-pipeline-seaweedfs` |
| `ml-lakefs` | `lakefs/` (Helm release `lakefs`) | `ml-pipeline-lakefs` |
| `ml-lakefs-setup` | `SCRIPTS/lakefs_setup/` (Kustomize, with the commit cron) | `ml-pipeline-lakefs` |
| `ml-spark-operator` | `spark-operator/` (Helm release `spark-operator`) | `ml-pipeline-spark-operator` |
| `ml-spark-jobs` | `spark_jobs/` (Kustomize) | `ml-pipeline-spark-jobs` |

The setup Workflows (Postgres users and databases, SeaweedFS buckets, lakeFS admin, repository and branch) are Argo CD Sync hooks: they run again on every sync of their application and are idempotent. The applications sync in parallel and retry until their dependencies are up. On the first deployment, or after a new image:

- An `ml-*-setup` application ended `Failed` (its dependency was not up within the retries): sync it again, in the Argo CD UI or with `kubectl -n argocd patch application <name> --type merge -p '{"operation":{"initiatedBy":{"username":"admin"},"sync":{}}}'`.
- The SparkApplications ended `FAILED` (lakeFS was not ready yet), or a new image was pushed (`latest`, pulled on every start): `kubectl delete sparkapplication --all -n ml-pipeline-spark-jobs`. Argo CD creates them again.

MLflow, Feast, KServe, the notebook and the silver-to-prediction job were removed: nothing used them yet. They can be restored from the git history.

`deploy.sh` and `teardown.sh` are outdated and kept only for reference. Locally the stack is installed by [`gitops/local/setup-ml-local.sh`](../../local/README.md) (step 17).

### Teardown

Remove the `ml-*` entries from `gitops/setup/argocd/apps/values.yaml`. Production does not delete the resources of a removed application (`deleteResources: false`), so then, in this order:

1. Run the Postgres teardown Workflow while Argo Workflows still runs; it drops the lakefs and seaweedfs users and databases: `kubectl create -f SCRIPTS/teardown/teardown-postgres_setup-workflow.yaml`, and wait until it has `Succeeded` (`kubectl get workflows -n prod-postgres`).
2. Delete the namespaces `ml-pipeline-*`.

## Gold layer (v1)

`spark_jobs/jobs/silver_to_gold.py` is a batch job. It reads silver (lakeFS `lake-silver`, branch `main`) and recomputes five Delta tables in lakeFS `lake-gold`, branch `processed`: `gold_daily`, `gold_weekly`, `gold_baseline`, `gold_features` and `gold_hourly`. The wide tables are for ML; `gold_features` is the same daily features as a long table for the LLM worker. The CronWorkflow `gold-nightly` (`spark_jobs/gold-nightly-workflow.yaml`) runs the job at 02:00 UTC, then commits `processed` and merges it into `main`, then runs gold-to-vitals. Each step starts only when the one before it succeeded: a failed or late gold run leaves `main` and the worker's tables as they were, and the workflow ends `Failed` in the Argo Workflows UI (namespace `ml-pipeline-spark-jobs`). The two jobs are defined in `silver-to-gold-app.yaml` and `gold-to-vitals-app.yaml`, suspended so they never start on their own; to run the chain now: `argo submit -n ml-pipeline-spark-jobs --from cronwf/gold-nightly`. If the commit succeeded but the merge failed, merge by hand (`lakectl merge lakefs://lake-gold/processed lakefs://lake-gold/main`): a retried commit step finds nothing to commit and fails. Every row has `patient_id`, `source_platform` (the platforms its data came from, sorted and comma separated) and `gold_run_at` (the start of the run, UTC). Clock times are local to `GOLD_TIMEZONE` (default `Europe/Berlin`, where the patients are). Windows use each patient's own dates, never today's date. Gold holds **complete days only**: no day on or after the local date of the run, because at the nightly run that day is 2 hours old and its night is still going on (its steps and sleep would look far too low); the next night's run adds it.

`spark_jobs/jobs/gold_to_vitals.py` (the last step of `gold-nightly`, skipped while its parameter `send-to-vitals` is `"false"`, the default until prod has the `llm_serving` database and `VITALS_DSN`/`VITALS_DB_PASSWORD`) sends gold to the LLM worker: it reads `gold_features` and `gold_daily` at the current lakeFS commit of `lake-gold/main` and replaces the rows of the worker's `vitals` tables (database `llm_serving`, connection `VITALS_DSN` without the password, plus `VITALS_DB_PASSWORD`, the Shared Value `LLM_SERVING_DB_PASSWORD`, both in `spark-pipeline-secrets`) in one transaction. This is the pipeline's only interface to the worker. It refuses a batch that would remove 80% or more of the patients now in the tables (a broken gold would otherwise make them disappear from the worker without an error), and keeps the old rows; for an intended large drop, such as the end of a study, run it once with `VITALS_ALLOW_PATIENT_DROP=true`. It sends patients, one watch per patient, sleep episodes and every row of `gold_features`: each gold feature is the worker catalog metric of the same name (`services/analytics/llm-worker/llm_worker/vitals/catalog.yaml`, version 2), except `steps_total` (`steps`) and `resting_hr` (`rhr`). Value, coverage, n and the baseline are copied as gold computed them. A metric is offered (evaluable for the worker) once the patient has a value of it; activity metrics come from the `steps` series, `rhr` and `awake_hr` from `hr`, `spo2`, `resp_rate` and `hrv_rmssd` from their own series, and the sleep metrics and `hrv_sdnn` as vendor summaries. `last_complete_night` is the patient's latest gold day. **A new gold feature needs its catalog entry first**: the worker's reader stops on a metric it does not know.

**Inputs.** The job reads these silver rows:
- `steps` (cumulative): counted in the clock hour its period starts.
- `heart-rate` (bpm): averaged per clock hour.
- Asleep intervals: `sleep-asleep`, `sleep`, `sleep-light`, `sleep-deep`, `sleep-rem`, `sleep-asleep-core`, `sleep-asleep-deep`, `sleep-asleep-rem`.
- In-bed intervals: `sleep-in-bed`.
- Night signals (instantaneous; readings outside a plausible range are dropped): SpO2 `oxygen-saturation`, `blood-oxygen` (%; Apple's HealthKit sends a fraction, so values ≤ 1 are multiplied by 100), breathing rate `respiratory-rate` (/min), HRV RMSSD `heart-rate-variability-rmssd` and `heart-rate-variability` (Oura, WHOOP and Google Health send RMSSD under that name; ms), HRV SDNN `heart-rate-variability-sdnn` (Apple; ms).

Duplicates count once. Overlapping intervals are merged. Old silver rows without `period_end` use start + value minutes as the end.

**One device per measure.** A patient may wear several devices at once (a watch and a ring, a phone in the pocket). Summing them would count a walk or a night twice, so per patient and day one device (`source_device_id`) delivers each measure: steps from the non-phone device with the most steps that calendar day (phone steps never count in gold_daily); asleep intervals from the device with the most asleep minutes in the sleep day; in-bed intervals from the device with the most in-bed minutes (often the phone, while the watch records asleep). Heart rate and the night signals are averaged, so all devices count.

**Terms.**
- **Worn hour:** an hour with steps > 0 or a heart rate.
- **Valid day:** 10 or more worn hours. On a valid day, an hour without steps counts as 0 steps, because sources send no zero-step hours. The activity features are null on other days.
- **Asleep hour:** an hour with 30 or more asleep minutes.
- **Sleep day D:** runs from 12:00 on D-1 to 12:00 on D, the night that ends on the morning of D. Intervals that cross noon are split there.

### gold_daily (patient × day D)

| Feature | Definition | Unit | Valid when |
|---|---|---|---|
| `wear_hours` | worn hours of calendar day D (quality flag) | h | D has steps or HR |
| `steps_total` | sum of hourly steps of D | steps | valid day |
| `active_hours` | hours of D with ≥ 250 steps | h | valid day |
| `sedentary_wake_hours` | hours 06:00–22:00 of D that are worn, have < 250 steps and are not asleep hours | h | valid day |
| `night_steps` | steps 00:00–05:00 of D | steps | valid day |
| `acrophase_hour` | peak of a 24 h cosine fitted by least squares to the 24 hourly steps (hour midpoints): atan2(Σx·sin, Σx·cos)·24/2π | clock hour [0, 24) | valid day, steps not all 0 |
| `iv_steps` | intradaily variability: (Σ(x_h − x_{h−1})²/23) / (Σ(x_h − mean)²/24) over the 24 hours | – | valid day, steps not constant |
| `awake_hr` | mean of the hourly mean HR over the hours of D that are not asleep hours | bpm | valid day |
| `sleep_minutes` | minutes in asleep intervals in sleep day D | min | any asleep record (else null, not 0) |
| `inbed_minutes` | minutes in in-bed or asleep intervals in sleep day D | min | any in-bed record |
| `sleep_efficiency` | sleep_minutes / inbed_minutes | 0–1 | both present |
| `bedtime`, `wake_time` | start and end of the main sleep episode (asleep intervals joined across gaps ≤ 60 min; the longest), as hours from 00:00 of D: −1.5 = 22:30 the evening before | h | any asleep record |
| `sleep_midpoint` | (bedtime + wake_time) / 2 | h from 00:00 of D | any asleep record |
| `resting_hr` | 10th percentile of the HR readings inside the main sleep episode (the worker catalog's `rhr`) | bpm | an HR reading in the main sleep |
| `resting_hr_coverage` | share of the clock hours the main sleep episode touches that have an HR reading inside it (quality flag) | 0–1 | a main sleep episode |
| `spo2`, `resp_rate`, `hrv_rmssd`, `hrv_sdnn` | mean of that signal's readings inside the main sleep episode, its end included (a vendor's one value per night is often stamped there). Compare each HRV measure only with itself | %, /min, ms, ms | a reading in the main sleep |
| `spo2_n`, `resp_rate_n`, `hrv_rmssd_n`, `hrv_sdnn_n` | number of those readings (quality flags; many of these signals come as a few spot readings or one value per night) | count | a main sleep episode (0 without readings) |

### gold_weekly (patient × day D, window D−6..D)

| Feature | Definition | Unit | Valid when |
|---|---|---|---|
| `valid_days` | valid days in the window | days | always |
| `is_steps` | interdaily stability: var(p_h) / var(x), where p_h is the mean steps of hour h over the valid days and x is all their hourly steps (population variances) | 0–1 | ≥ 4 valid days |
| `l5`, `m10` | mean steps per hour of the least active 5 / most active 10 consecutive hours of p (wrapping around midnight) | steps/h | ≥ 4 valid days |
| `ra` | (m10 − l5) / (m10 + l5) | 0–1 | ≥ 4 valid days, m10 + l5 > 0 |
| `sleep_midpoint_sd` | sample standard deviation of sleep_midpoint | h | ≥ 3 values |
| `resting_hr_rmssd` | √mean((resting_hr(d) − resting_hr(d−1))²) over consecutive days both in the window | bpm | ≥ 3 pairs |

### gold_baseline (patient × day D, baseline D−28..D−1)

For every gold_daily feature except the quality flags (`wear_hours`, `resting_hr_coverage`, `<signal>_n`), the table has:
- `<feature>_diff`: feature(D) − baseline mean.
- `<feature>_z`: `_diff` / max(baseline sample standard deviation, the feature's floor `MIN_SCALE` in `silver_to_gold.py`). The floor keeps z small when a patient's values barely vary (10 more steps after 28 identical days is no deviation); `steps_total` and `resting_hr` use the worker catalog's `min_scale`.

Both need a value on D and at least 14 values in the baseline. `acrophase_hour` is a clock time and uses circular statistics: the mean of the angles, the shortest way around the clock as `_diff` (23:30 → 00:30 is +1 h, not −23 h) and the circular standard deviation.

### gold_features (patient × day D × feature: the long table for the LLM worker)

One row per gold_daily day and feature (the same features as gold_baseline). A new feature is new rows, not new columns.

| Column | Definition |
|---|---|
| `feature`, `value` | the gold_daily feature and its value (null = none that day) |
| `n` | readings behind the value, for the night signals (`<signal>_n`); otherwise null |
| `coverage` | how complete the day is, 0–1; the worker counts a value below 0.6 as missing. Activity features and `awake_hr`: `wear_hours` / 24 (a step count from under ~14.5 worn hours shows as no data). `resting_hr`: `resting_hr_coverage`. Sleep features and the other night signals: 1 with a value, else 0 |
| `baseline_median`, `baseline_scale`, `baseline_n`, `z` | the worker's baseline over D−28..D−1 (at least 14 values): median, scale = max(1.4826 × MAD, `MIN_SCALE`), z = (value − median) / scale. Robust to a few odd days, unlike gold_baseline's mean and SD. `acrophase_hour` takes each baseline value the shortest way around the clock from D's value |

### gold_hourly (patient × calendar day D, OpenMHC layout)

One row per patient and day with any observed cell, stored exactly like OpenMHC's `daily_hourly_hf` (shape, channel order, units, mask and fill), so OpenMHC models and their normalization statistics work unchanged:
- `values`: 19 × 24 doubles, `values[channel][hour]`, 0.0 where not observed (never NaN).
- `mask`: 19 × 24, **1 = missing, 0 = observed** (OpenMHC's convention).
- `wear_hours`: hours of D with at least one heart-rate reading. Unlike `gold_daily.wear_hours`, steps do not count.

A reading counts as phone when its `source_device_id` (a silver column) contains "phone", in any case; otherwise, and when the id is missing, it counts as watch. Cumulative readings fall in the hour they start.

| idx | OpenMHC channel | silver measurement | value of the hour | observed when |
|---|---|---|---|---|
| 0 | hk_iphone StepCount | `steps`, phone | sum (count) | a reading |
| 1 | hk_iphone DistanceWalkingRunning | `distance-walking-running`, phone | sum (m) | a reading |
| 2 | hk_iphone FlightsClimbed | `flights-climbed`, any device | sum (count) | a reading |
| 3 | hk_watch StepCount | `steps`, watch | sum (count) | a reading |
| 4 | hk_watch DistanceWalkingRunning | `distance-walking-running`, watch | sum (m) | a reading |
| 5 | hk_watch HeartRate | `heart-rate` | mean bpm / 60 (beats/s) | a reading |
| 6 | hk_watch ActiveEnergyBurned | `active-energy-burned` (kcal) | kcal × 1000 / 60 (cal/min) | a reading |
| 7 | sleep:asleep | asleep intervals | 1 if any minute of the hour is in an interval, else 0 | every hour of a day the intervals touch |
| 8 | sleep:inbed | `sleep-in-bed` | same | same |
| 9–18 | workout:* | none: silver has no workout type | 0.0 (mask 1) | never |

OpenMHC stores heart rate in beats per second (although the channel is labelled bpm) and hourly active energy in calories per minute; the means in its `normalization_stats_hourly.json` agree.

## Further Reading
- [`project_architecture.md`](project_architecture.md) — Folder structure, Kubernetes namespaces, secret management, and detailed architecture overview
