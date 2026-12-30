"""
Batch: Delta Silver -> five Delta Gold tables (via LakeFS). Recomputes everything on every run (the data is small).

Input: silver (lake-silver, branch main: the committed state). Output: lake-gold, branch processed, merged to main by
the gold-nightly CronWorkflow (gold-nightly-workflow.yaml) once this job succeeded. The feature logic is in pure functions on DataFrames
(build_gold), so it can be tested without S3; main() only reads and writes.

Every gold row has patient_id (silver device_id), source_platform (the platforms its data came from, sorted and
comma separated, null if unknown) and gold_run_at (start of the job run, UTC). All clock times are local times in the
time zone GOLD_TIMEZONE (default Europe/Berlin, where the patients are; silver holds UTC). All windows are based on
each patient's own dates, never on today's date.

Complete days only: gold has no day D on or after the local date of gold_run_at. At the 02:00 run, day D is 2 hours
old and its night (sleep day D, which ends at noon) is still going on: such a row would show far too few steps and
far too little sleep. Day D is computed in the next night's run.

One device per measure: a patient may wear several devices at once. Summing them would count a walk or a night twice,
so per patient and day one device delivers each of these (the source_device_id, missing ids form one device):
  steps   the non-phone device with the most steps on calendar day D (see steps below)
  asleep  the device with the most asleep minutes in sleep day D
  in bed  the device with the most in-bed minutes in sleep day D (may differ from asleep: a phone often records in
          bed, a watch asleep)
Heart rate and the other night signals are averaged, not summed, so readings of all devices count.

Silver rows used (measurement names from fhir-mapper-validator mapping.yaml):
  steps          cumulative step count; counted in the clock hour its period starts (v1 expects periods of at most 1 h).
                 gold_daily and gold_weekly use watch steps only: a phone carried on the same walk would count it twice.
                 A reading is from the phone when its source_device_id contains "phone" (any case), otherwise from the
                 watch (also when the id is missing). Of several watches (e.g. a watch and a ring), only the one with the
                 most steps that day counts. gold_hourly keeps phone and watch, in separate channels
  heart-rate     instantaneous, bpm; averaged per clock hour
  asleep         duration, one of ASLEEP below; an interval from period_start to period_end
  in bed         duration, sleep-in-bed
  night signals  instantaneous, see NIGHT_SIGNALS: SpO2 (oxygen-saturation, blood-oxygen; %, Apple's fractions
                 times 100), breathing rate (respiratory-rate, /min), HRV RMSSD (heart-rate-variability-rmssd and
                 heart-rate-variability, which Oura, WHOOP and Google Health send as RMSSD; ms) and HRV SDNN
                 (heart-rate-variability-sdnn, Apple; ms). Readings outside NIGHT_SIGNALS' plausible range are dropped
gold_hourly also uses distance-walking-running (m), flights-climbed and active-energy-burned (kcal).
Duplicates (same patient, measurement, time, period end, platform and source device) count once: the last ingested row. Rows from
before silver had period_start / period_end use event_time as the start and, for durations, start + value minutes
as the end. Overlapping sleep intervals are merged first, so no minute is counted twice.

Hours and days
  hour h of day D   the clock hour [h:00, h+1:00) of calendar day D; steps(h) = sum of watch steps (one device),
                    hr(h) = mean heart rate
  worn hour         steps(h) > 0 or hr(h) present. A missing steps(h) cannot be told from "no steps" (sources send no
                    zero-step hours), so on a valid day an hour without steps counts as 0 steps
  valid day         wear_hours >= MIN_WEAR_HOURS (10); the activity features are null on other days
  asleep hour       an hour with >= 30 minutes inside asleep intervals
  sleep day D       from 12:00 on D-1 to 12:00 on D (noon to noon): the night that ends on the morning of D. Intervals
                    crossing noon are split there

gold_daily (one row per patient and day D; activity features use calendar day D, sleep features sleep day D)
  wear_hours            hours of D that are worn (0-24). Quality flag, always filled when D has steps or heart rate
  steps_total           sum of steps(h) over D. Steps. Valid day only
  active_hours          hours of D with steps(h) >= ACTIVE_STEPS (250). Hours. Valid day only
  sedentary_wake_hours  hours 06:00-22:00 of D that are worn, have steps(h) < 250 and are not asleep hours. Valid day only
  night_steps           sum of steps(h) for 00:00-05:00 of D (hours 0-4). Steps. Valid day only
  acrophase_hour        time of the peak of a 24 h cosine fitted by least squares to the 24 hourly steps of D (hour
                        midpoints h+0.5): atan2(sum x*sin, sum x*cos) * 24 / 2pi, in [0, 24). Clock hours. Valid day
                        with any steps only
  iv_steps              intradaily variability of the 24 hourly steps x_0..x_23 of D:
                        (sum_{h=1..23} (x_h - x_{h-1})^2 / 23) / (sum_h (x_h - mean)^2 / 24). ~0 smooth, ~2 random.
                        Valid day with non-constant steps only
  awake_hr              mean of the hourly mean heart rate over the hours of D that are not asleep hours. Bpm. Valid
                        day only
  sleep_minutes         minutes inside asleep intervals in sleep day D. Null if D has no asleep record (not 0)
  inbed_minutes         minutes inside in-bed or asleep intervals in sleep day D. Null if D has no in-bed record
  sleep_efficiency      sleep_minutes / inbed_minutes, 0-1. Null if either is null
  bedtime, wake_time    start and end of the main sleep episode of sleep day D, as hours from 00:00 of D: -1.5 is
                        22:30 the evening before, 7.25 is 07:15. Episode: asleep intervals with gaps of at most
                        EPISODE_GAP_MINUTES (60) joined; the main one is the longest (start to end)
  sleep_midpoint        (bedtime + wake_time) / 2, same unit
  resting_hr            10th percentile of the heart-rate readings inside the main sleep episode of sleep day D (the
                        worker catalog's rhr). Bpm. Null if the episode has no reading
  resting_hr_coverage   share of the clock hours the main sleep episode touches that have a heart-rate reading inside
                        the episode, 0-1. How complete resting_hr is (the worker's coverage). Null without an episode
  spo2, resp_rate,      mean of the readings of that night signal inside the main sleep episode of sleep day D, its
  hrv_rmssd, hrv_sdnn   end included (a vendor's one value per night is often stamped there). Null without a reading.
                        Units as above. The two HRV measures differ: compare each only with itself
  <signal>_n            the number of those readings (0 with an episode but no reading, null without an episode).
                        Quality flags: many of these signals come as a few spot readings or one value per night

gold_weekly (one row per patient and day D with a gold_daily row; the window is the 7 days D-6..D)
  valid_days            valid days in the window. is_steps, l5, m10 and ra need >= MIN_WEEK_DAYS (4)
  is_steps              interdaily stability over the hourly steps x of the valid days: var(p_h) / var(x), with p_h the
                        mean of hour h over those days (population variances). 0-1, 1 = same pattern every day
  l5, m10               mean steps per hour of the least active 5 / most active 10 consecutive hours of the profile p
                        (wrapping around midnight). Steps per hour
  ra                    relative amplitude (m10 - l5) / (m10 + l5), 0-1. Null if m10 + l5 = 0
  sleep_midpoint_sd     sample standard deviation of sleep_midpoint over the window. Hours. Needs >= 3 values
  resting_hr_rmssd      root mean square of the day-to-day changes resting_hr(d) - resting_hr(d-1), for pairs of
                        calendar-consecutive days both inside the window. Bpm. Needs >= 3 pairs

gold_baseline (one row per patient and day D with a gold_daily row; the baseline is the 28 days D-28..D-1)
  <feature>_diff        feature(D) - mean of the feature over the baseline days. Needs >= MIN_BASELINE_DAYS (14)
                        values in the baseline and a value on D
  <feature>_z           <feature>_diff / max(sample standard deviation over the baseline days, MIN_SCALE[feature]).
                        Same minimum. The floor keeps z small when a patient's values barely vary: 10 more steps after
                        28 identical days is no deviation
  for every feature in BASELINE_FEATURES (all gold_daily features except the quality flags). acrophase_hour is a clock
  time, so it uses circular statistics: the mean is the angle of the mean of the unit vectors (hour * 2pi / 24), the
  diff the shortest way around the clock in [-12, 12) (23.5 -> 0.5 is +1, not -23) and the spread the circular standard
  deviation sqrt(-2 ln R) * 24 / 2pi (R = length of the mean vector).

gold_features (one row per patient, gold_daily day D and feature in BASELINE_FEATURES: gold_daily as a long table,
for the LLM worker. A new feature is new rows, not new columns; the feature names are the worker catalog's metrics,
except steps_total (steps) and resting_hr (rhr))
  value            the gold_daily value; null = no value that day
  n                the number of readings behind it, for the night signals (<signal>_n); otherwise null
  coverage         how complete the day is, 0-1 (the worker treats a value below 0.6 as missing): activity features
                   and awake_hr wear_hours / 24; resting_hr resting_hr_coverage (0 without an episode); sleep features
                   and the other night signals 1 with a value, else 0 (they are not readings over the day)
  baseline_median  the worker's baseline: median of the feature over the 28 days D-28..D-1, with at least
  baseline_scale   MIN_BASELINE_DAYS (14) values there (else null). scale = max(1.4826 * MAD, MIN_SCALE[feature]),
  baseline_n       n = the number of values there. Unlike gold_baseline (mean and standard deviation, for ML),
  z                this is robust to a few odd days. z = (value - median) / scale. acrophase_hour: each baseline value
                   is taken as the shortest way around the clock from the value of D, so the median, the MAD and z
                   do not jump at midnight; without a value on D it has no baseline

gold_hourly (one row per patient and calendar day D with any observed cell; stored exactly like OpenMHC's
daily_hourly_hf: same shape, channel order, units, mask and fill, so OpenMHC models and their normalization stats
apply unchanged)
  values      19 x 24 doubles, values[channel][hour]; 0.0 where not observed (never NaN)
  mask        19 x 24 tinyints: 1 = missing, 0 = observed (OpenMHC's convention). The same for every channel
  wear_hours  hours of D with at least one heart-rate reading (0-24). Unlike gold_daily.wear_hours, steps do not count
  Phone and watch are told apart as for gold_daily steps. Cumulative readings fall in the hour they start, like gold_daily.
  idx  OpenMHC channel                     silver measurement              value of the hour            observed
  0    hk_iphone StepCount                 steps, phone                    sum, count                   a reading
  1    hk_iphone DistanceWalkingRunning    distance-walking-running, phone sum, m                       a reading
  2    hk_iphone FlightsClimbed            flights-climbed, any device     sum, count                   a reading
  3    hk_watch StepCount                  steps, watch                    sum, count                   a reading
  4    hk_watch DistanceWalkingRunning     distance-walking-running, watch sum, m                       a reading
  5    hk_watch HeartRate                  heart-rate                      mean bpm / 60 = beats/s (*)  a reading
  6    hk_watch ActiveEnergyBurned         active-energy-burned            kcal * 1000 / 60 = cal/min(*) a reading
  7    sleep:asleep                        ASLEEP                          1 if any minute of the hour  every hour of
  8    sleep:inbed                         IN_BED                          is in an interval, else 0    a day the
                                                                                                        channel's
                                                                                                        intervals touch
  9-18 workout:*                           none: silver has no workout type, so always missing (mask 1, 0.0)
  (*) The OpenMHC release stores heart rate in beats per second (although the channel says bpm) and hourly active
  energy as calories per minute; its normalization_stats_hourly.json means (1.24, ~380) agree.
"""
import math
import os
from collections.abc import Callable
from datetime import datetime, timezone

from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F

STEPS = "steps"
HEART_RATE = "heart-rate"
ASLEEP = ("sleep-asleep", "sleep", "sleep-light", "sleep-deep", "sleep-rem",
          "sleep-asleep-core", "sleep-asleep-deep", "sleep-asleep-rem")
IN_BED = ("sleep-in-bed",)
DISTANCE = "distance-walking-running"
FLIGHTS = "flights-climbed"
ACTIVE_ENERGY = "active-energy-burned"

ACTIVE_STEPS = 250
MIN_WEAR_HOURS = 10
# Night signals: averaged over the readings inside the main sleep (see gold_daily below). name -> (silver
# measurements, plausible range after unit conversion). Apple's HealthKit sends SpO2 as a fraction (0.97), the others
# as percent (97): values <= 1 are multiplied by 100. heart-rate-variability (no suffix) comes from Oura, WHOOP and
# Google Health, which all report RMSSD; Apple reports SDNN, as heart-rate-variability-sdnn.
NIGHT_SIGNALS = {
    "spo2": (("oxygen-saturation", "blood-oxygen"), (70.0, 100.0)),
    "resp_rate": (("respiratory-rate",), (4.0, 60.0)),
    "hrv_rmssd": (("heart-rate-variability-rmssd", "heart-rate-variability"), (1.0, 300.0)),
    "hrv_sdnn": (("heart-rate-variability-sdnn",), (1.0, 300.0)),
}
SPO2 = NIGHT_SIGNALS["spo2"][0]

ASLEEP_HOUR_MINUTES = 30
EPISODE_GAP_MINUTES = 60
WAKE_HOURS = (6, 22)
NIGHT_HOURS = (0, 5)
MIN_WEEK_DAYS = 4
MIN_MIDPOINTS = 3
MIN_RHR_PAIRS = 3
BASELINE_DAYS = 28
MIN_BASELINE_DAYS = 14

# The smallest spread a z divides by, per feature, in its unit: roughly the day-to-day noise a clinician would not
# call a change. steps_total and resting_hr as the worker's catalog (min_scale of steps and rhr).
MIN_SCALE = {
    "steps_total": 1500.0, "active_hours": 1.0, "sedentary_wake_hours": 1.0, "night_steps": 200.0,
    "acrophase_hour": 1.0, "iv_steps": 0.1, "sleep_minutes": 30.0, "inbed_minutes": 30.0, "sleep_efficiency": 0.03,
    "awake_hr": 3.0, "bedtime": 0.5, "wake_time": 0.5, "sleep_midpoint": 0.5, "resting_hr": 2.0,
    "spo2": 1.0, "resp_rate": 0.8, "hrv_rmssd": 4.0, "hrv_sdnn": 4.0,
}
BASELINE_FEATURES = list(MIN_SCALE)
CIRCULAR_FEATURES = {"acrophase_hour"}  # clock hours in [0, 24)
NIGHT_COUNTS = [f"{s}_n" for s in NIGHT_SIGNALS]
DAILY_COLUMNS = ["patient_id", "day", "source_platform", "gold_run_at", "wear_hours", *BASELINE_FEATURES,
                 "resting_hr_coverage", *NIGHT_COUNTS]
ACTIVITY_FEATURES = ["steps_total", "active_hours", "sedentary_wake_hours", "night_steps", "acrophase_hour",
                     "iv_steps", "awake_hr"]
MAD_SCALE = 1.4826
FEATURE_COLUMNS = ["patient_id", "day", "feature", "value", "n", "coverage", "baseline_median", "baseline_scale",
                   "baseline_n", "z", "source_platform", "gold_run_at"]
HOURLY_COLUMNS = ["patient_id", "day", "source_platform", "gold_run_at", "wear_hours", "values", "mask"]
OPENMHC_HOURS, OPENMHC_CHANNELS, HR_CHANNEL = 24, 19, 5
WEEKLY_COLUMNS = ["patient_id", "day", "source_platform", "gold_run_at", "valid_days",
                  "is_steps", "l5", "m10", "ra", "sleep_midpoint_sd", "resting_hr_rmssd"]


# --- small helpers -------------------------------------------------------------------------------------------------
def _minutes(start: Column, end: Column) -> Column:
    return (F.unix_micros(end) - F.unix_micros(start)) / 60_000_000


def _hours_from_midnight(ts: Column, day: Column) -> Column:
    return (F.unix_micros(ts) - F.unix_micros(day.cast("timestamp"))) / 3_600_000_000


def _sleep_day(ts: Column) -> Column:
    """The sleep day (noon to noon) a moment belongs to: the date of the following noon."""
    return F.date_add(F.to_date(ts - F.expr("INTERVAL 12 HOURS")), 1)


def _noon(day: Column) -> Column:
    return F.to_timestamp(F.concat(day.cast("string"), F.lit(" 12:00:00")))


def _is_phone() -> Column:
    return F.lower(F.coalesce("source_device_id", F.lit(""))).contains("phone")


def _device() -> Column:
    return F.coalesce("source_device_id", F.lit(""))


def _top_device(rows: DataFrame, keys: list, amount: str) -> DataFrame:
    """rows restricted to the device with the largest sum of amount per key (ties: the smaller device id)."""
    totals = rows.groupBy(*keys, "_device").agg(F.sum(amount).alias("_total"))
    best = Window.partitionBy(*keys).orderBy(F.col("_total").desc(), "_device")
    chosen = totals.withColumn("_rn", F.row_number().over(best)).filter("_rn = 1").select(*keys, "_device")
    return rows.join(chosen, [*keys, "_device"]).drop("_device")


def _platforms(c: Column) -> Column:
    """Sorted, comma-separated distinct platforms of an array column; null if none."""
    return F.nullif(F.concat_ws(",", F.array_sort(F.array_distinct(c))), F.lit(""))


def _merge(intervals: DataFrame, keys: list, gap_minutes: float = 0, sum_col: str | None = None) -> DataFrame:
    """Joins intervals (start, end) per key that overlap or are at most gap_minutes apart."""
    order = Window.partitionBy(*keys).orderBy("start", "end")
    prev_end = F.max("end").over(order.rowsBetween(Window.unboundedPreceding, -1))
    flagged = intervals.withColumn(
        "_new", F.when(prev_end.isNull() | (_minutes(prev_end, F.col("start")) > gap_minutes), 1).otherwise(0))
    grouped = flagged.withColumn("_grp", F.sum("_new").over(order.rowsBetween(Window.unboundedPreceding, 0)))
    aggs = [F.min("start").alias("start"), F.max("end").alias("end")]
    if sum_col:
        aggs.append(F.sum(sum_col).alias(sum_col))
    return grouped.groupBy(*keys, "_grp").agg(*aggs).drop("_grp")


def _hours_touched(start: Column, end: Column) -> Column:
    """Start of every clock hour that the interval [start, end) touches."""
    return F.sequence(F.date_trunc("hour", start), end - F.expr("INTERVAL 1 MICROSECOND"), F.expr("INTERVAL 1 HOUR"))


def _split_by_sleep_day(intervals: DataFrame) -> DataFrame:
    """One row per interval and sleep day it touches, cut at noon; adds sleep_day and minutes."""
    last = F.col("end") - F.expr("INTERVAL 1 MICROSECOND")
    return (
        intervals
        .withColumn("sleep_day", F.explode(F.sequence(_sleep_day(F.col("start")), _sleep_day(last))))
        .withColumn("start", F.greatest("start", _noon(F.date_sub("sleep_day", 1))))
        .withColumn("end", F.least("end", _noon(F.col("sleep_day"))))
        .filter(F.col("end") > F.col("start"))
        .withColumn("minutes", _minutes(F.col("start"), F.col("end")))
    )


# --- feature steps ---------------------------------------------------------------------------------------------------
def events(silver: DataFrame) -> DataFrame:
    """Silver -> deduplicated readings: patient_id, measurement, start, end, value, source_platform."""
    for c in ("period_start", "period_end", "source_platform", "source_device_id"):  # silver from before these columns
        if c not in silver.columns:
            silver = silver.withColumn(c, F.lit(None).cast("timestamp" if c.startswith("period") else "string"))
    latest = Window.partitionBy("device_id", "measurement", "event_time", "period_end", "source_platform",
                                "source_device_id") \
        .orderBy(F.col("ingestion_timestamp").desc())
    start = F.coalesce("period_start", "event_time")
    return (
        silver
        .filter((F.coalesce("device_id", F.lit("")) != "") & F.col("value").isNotNull())
        .withColumn("_rn", F.row_number().over(latest)).filter("_rn = 1")
        .select(
            F.col("device_id").alias("patient_id"), "measurement", start.alias("start"),
            F.coalesce("period_end", F.timestamp_seconds(F.unix_micros(start) / 1_000_000 + F.col("value") * 60))
            .alias("end"),
            "value", "source_platform", "source_device_id",
        )
    )


def sleep_intervals(ev: DataFrame, measurements) -> DataFrame:
    """Merged intervals of the given measurements, split by sleep day, from one device per patient and sleep day: the
    one with the most minutes."""
    rows = (ev.filter(F.col("measurement").isin(*measurements) & (F.col("end") > F.col("start")))
            .select("patient_id", _device().alias("_device"), "start", "end"))
    per_device = _split_by_sleep_day(_merge(rows, ["patient_id", "_device"]))
    return _top_device(per_device, ["patient_id", "sleep_day"], "minutes")


def bed_or_asleep_intervals(asleep: DataFrame, in_bed: DataFrame) -> DataFrame:
    """The union of the chosen asleep and in-bed intervals (asleep also counts as in bed), per sleep day."""
    keys = ["patient_id", "sleep_day"]
    both = asleep.select(*keys, "start", "end").unionByName(in_bed.select(*keys, "start", "end"))
    return _merge(both, keys).withColumn("minutes", _minutes(F.col("start"), F.col("end")))


def hourly_grid(ev: DataFrame, asleep: DataFrame) -> DataFrame:
    """24 rows per patient and calendar day with steps or heart rate: day, hod, steps, hr, asleep_min, worn, x."""
    def per_hour(name, agg, rows=ev):
        return (rows.filter(F.col("measurement") == name)
                .groupBy("patient_id", F.to_date("start").alias("day"), F.hour("start").alias("hod")).agg(agg))

    watch_steps = (ev.filter((F.col("measurement") == STEPS) & ~_is_phone())  # watch only: no double count
                   .withColumn("_device", _device()).withColumn("_day", F.to_date("start")))
    watch_steps = _top_device(watch_steps, ["patient_id", "_day"], "value")  # one watch (a watch and a ring: once)
    steps = per_hour(STEPS, F.sum("value").alias("steps"), watch_steps)
    hr = per_hour(HEART_RATE, F.avg("value").alias("hr"))
    hours = _hours_touched(F.col("start"), F.col("end"))
    asleep_h = (
        asleep.withColumn("h", F.explode(hours))
        .withColumn("m", _minutes(F.greatest("start", "h"), F.least("end", F.col("h") + F.expr("INTERVAL 1 HOUR"))))
        .groupBy("patient_id", F.to_date("h").alias("day"), F.hour("h").alias("hod")).agg(F.sum("m").alias("asleep_min"))
    )
    days = steps.select("patient_id", "day").union(hr.select("patient_id", "day")).distinct()
    return (
        days.withColumn("hod", F.explode(F.sequence(F.lit(0), F.lit(23))))
        .join(steps, ["patient_id", "day", "hod"], "left")
        .join(hr, ["patient_id", "day", "hod"], "left")
        .join(asleep_h, ["patient_id", "day", "hod"], "left")
        .withColumn("asleep_min", F.coalesce("asleep_min", F.lit(0.0)))
        .withColumn("worn", (F.col("steps") > 0) | F.col("hr").isNotNull())
        .withColumn("x", F.coalesce("steps", F.lit(0.0)))
    )


def activity_daily(grid: DataFrame) -> DataFrame:
    by_hod = Window.partitionBy("patient_id", "day").orderBy("hod")
    t = (F.col("hod") + 0.5) * (2 * math.pi / 24)
    wake = (F.col("hod") >= WAKE_HOURS[0]) & (F.col("hod") < WAKE_HOURS[1])
    sedentary = wake & F.col("worn") & (F.col("x") < ACTIVE_STEPS) & (F.col("asleep_min") < ASLEEP_HOUR_MINUTES)
    night = (F.col("hod") >= NIGHT_HOURS[0]) & (F.col("hod") < NIGHT_HOURS[1])
    a = (
        grid.withColumn("d2", F.pow(F.col("x") - F.lag("x").over(by_hod), 2))
        .groupBy("patient_id", "day").agg(
            F.sum(F.col("worn").cast("int")).alias("wear_hours"),
            F.sum("x").alias("steps_total"),
            F.sum((F.col("x") >= ACTIVE_STEPS).cast("int")).alias("active_hours"),
            F.sum(sedentary.cast("int")).alias("sedentary_wake_hours"),
            F.sum(F.when(night, F.col("x")).otherwise(0.0)).alias("night_steps"),
            F.sum(F.col("x") * F.cos(t)).alias("_c"), F.sum(F.col("x") * F.sin(t)).alias("_s"),
            F.sum("d2").alias("_d2"), F.var_pop("x").alias("_var"),
            F.avg(F.when(F.col("asleep_min") < ASLEEP_HOUR_MINUTES, F.col("hr"))).alias("awake_hr"),
        )
    )
    valid = F.col("wear_hours") >= MIN_WEAR_HOURS
    acrophase = F.pmod(F.atan2("_s", "_c") * (24 / (2 * math.pi)), F.lit(24.0))
    return a.select(
        "patient_id", "day", "wear_hours",
        *[F.when(valid, F.col(c)).alias(c) for c in ("steps_total", "active_hours", "sedentary_wake_hours", "night_steps")],
        F.when(valid & ((F.col("_c") != 0) | (F.col("_s") != 0)), acrophase).alias("acrophase_hour"),
        F.when(valid & (F.col("_var") > 0), (F.col("_d2") / 23) / F.col("_var")).alias("iv_steps"),
        F.when(valid, F.col("awake_hr")).alias("awake_hr"),
    )


def sleep_daily(asleep: DataFrame, in_bed: DataFrame, bed_or_asleep: DataFrame, ev: DataFrame) -> DataFrame:
    keys = ["patient_id", "sleep_day"]
    minutes = asleep.groupBy(*keys).agg(F.sum("minutes").alias("sleep_minutes"))
    inbed = (bed_or_asleep.groupBy(*keys).agg(F.sum("minutes").alias("inbed_minutes"))
             .join(in_bed.select(*keys).distinct(), keys))
    episodes = _merge(asleep.select(*keys, "start", "end", "minutes"), keys, EPISODE_GAP_MINUTES, "minutes")
    longest = Window.partitionBy(*keys).orderBy(_minutes(F.col("start"), F.col("end")).desc(), "start")
    main_episode = episodes.withColumn("_rn", F.row_number().over(longest)).filter("_rn = 1").select(*keys, "start", "end")
    main = main_episode.select(*keys, _hours_from_midnight(F.col("start"), F.col("sleep_day")).alias("bedtime"),
                               _hours_from_midnight(F.col("end"), F.col("sleep_day")).alias("wake_time"))
    # a reading can only be in the main sleep of its own sleep day: matching on it keeps the join small
    readings = ev.filter(F.col("measurement") == HEART_RATE).select(
        F.col("patient_id").alias("_pid"), _sleep_day(F.col("start")).alias("_sleep_day"), F.col("start").alias("_t"),
        F.col("value").alias("_bpm"))
    in_episode = ((F.col("patient_id") == F.col("_pid")) & (F.col("sleep_day") == F.col("_sleep_day"))
                  & (F.col("_t") >= F.col("start")) & (F.col("_t") < F.col("end")))
    rhr = (main_episode.join(readings, in_episode, "left")
           .groupBy(*keys, "start", "end").agg(
               F.expr("percentile(_bpm, 0.1)").alias("resting_hr"),
               F.count_distinct(F.date_trunc("hour", "_t")).alias("_hr_hours"))
           .select(*keys, "resting_hr",
                   (F.col("_hr_hours") / F.size(_hours_touched(F.col("start"), F.col("end"))))
                   .alias("resting_hr_coverage")))
    return (
        minutes.join(inbed, keys, "full").join(main, keys, "full").join(rhr, keys, "full")
        .join(night_signals(main_episode, ev), keys, "full")
        .withColumn("sleep_efficiency", F.col("sleep_minutes") / F.col("inbed_minutes"))
        .withColumn("sleep_midpoint", (F.col("bedtime") + F.col("wake_time")) / 2)
        .withColumnRenamed("sleep_day", "day")
    )


def night_signals(main_episode: DataFrame, ev: DataFrame) -> DataFrame:
    """Per patient and sleep day: the mean and the number of the readings of every NIGHT_SIGNALS signal inside the
    main sleep, end included (a vendor's one value per night is often stamped at the end of its sleep)."""
    keys = ["patient_id", "sleep_day"]
    name = F.lit(None).cast("string")
    for signal, (measurements, _) in NIGHT_SIGNALS.items():
        name = F.when(F.col("measurement").isin(*measurements), F.lit(signal)).otherwise(name)
    value = F.when(F.col("measurement").isin(*SPO2) & (F.col("value") <= 1), F.col("value") * 100) \
        .otherwise(F.col("value"))
    plausible = F.lit(False)
    for signal, (_, (low, high)) in NIGHT_SIGNALS.items():
        plausible = plausible | ((F.col("_signal") == signal) & F.col("_v").between(low, high))
    readings = (ev.withColumn("_signal", name).filter(F.col("_signal").isNotNull())
                .withColumn("_v", value).filter(plausible)
                .select(F.col("patient_id").alias("_pid"), _sleep_day(F.col("start")).alias("_sleep_day"),
                        F.col("start").alias("_t"), "_signal", "_v"))
    in_episode = ((F.col("patient_id") == F.col("_pid")) & (F.col("sleep_day") == F.col("_sleep_day"))
                  & (F.col("_t") >= F.col("start")) & (F.col("_t") <= F.col("end")))
    found = main_episode.join(readings, in_episode)
    aggs = []
    for signal in NIGHT_SIGNALS:
        v = F.when(F.col("_signal") == signal, F.col("_v"))
        aggs += [F.avg(v).alias(signal), F.count(v).alias(f"{signal}_n")]
    per_night = found.groupBy(*keys).agg(*aggs)
    return (main_episode.select(*keys).join(per_night, keys, "left")
            .fillna(0, subset=NIGHT_COUNTS))


def daily_platforms(ev: DataFrame) -> DataFrame:
    sleep_rows = F.col("measurement").isin(*ASLEEP, *IN_BED)
    day = F.when(sleep_rows, _sleep_day(F.col("start"))).otherwise(F.to_date("start"))
    return (ev.filter(F.col("source_platform").isNotNull())
            .groupBy("patient_id", day.alias("day")).agg(F.collect_set("source_platform").alias("_p")))


def _complete(df: DataFrame, run_at: datetime) -> DataFrame:
    """Only the days before the local date of the run: the run's own day (and its night) is not over yet."""
    return df.filter(F.col("day") < F.to_date(F.lit(run_at).cast("timestamp")))


def gold_daily(ev: DataFrame, run_at: datetime) -> tuple[DataFrame, DataFrame]:
    """(gold_daily, hourly grid)."""
    asleep, in_bed = sleep_intervals(ev, ASLEEP), sleep_intervals(ev, IN_BED)
    grid = hourly_grid(ev, asleep)
    sleep = sleep_daily(asleep, in_bed, bed_or_asleep_intervals(asleep, in_bed), ev)
    daily = (
        activity_daily(grid).join(sleep, ["patient_id", "day"], "full")
        .join(daily_platforms(ev), ["patient_id", "day"], "left")
        .withColumn("source_platform", _platforms(F.col("_p")))
        .withColumn("gold_run_at", F.lit(run_at).cast("timestamp"))
    )
    return _complete(daily, run_at).select(*DAILY_COLUMNS), grid


def _day_number(day: Column) -> Column:
    return F.datediff(day, F.lit("1970-01-01").cast("date"))


def gold_weekly(daily: DataFrame, grid: DataFrame) -> DataFrame:
    anchors = daily.select("patient_id", F.col("day").alias("anchor"))
    valid_days = daily.filter(F.col("wear_hours") >= MIN_WEAR_HOURS).select("patient_id", "day")
    rows = (grid.join(valid_days, ["patient_id", "day"])
            .withColumn("anchor", F.explode(F.sequence(F.col("day"), F.date_add("day", 6))))
            .join(anchors, ["patient_id", "anchor"]))
    keys = ["patient_id", "anchor"]
    profile = rows.groupBy(*keys, "hod").agg(F.avg("x").alias("p"))
    window_sum = lambda n: (  # noqa: E731  mean of n consecutive profile hours, wrapping, for every start hour
        f"transform(sequence(0, 23), s -> aggregate(sequence(0, {n - 1}), 0D, (acc, k) -> acc + p[(s + k) % 24]) / {n})")
    rhythm = (
        profile.groupBy(*keys).agg(
            F.var_pop("p").alias("_var_p"),
            F.transform(F.array_sort(F.collect_list(F.struct("hod", "p"))), lambda e: e["p"]).alias("p"))
        .join(rows.groupBy(*keys).agg(F.countDistinct("day").alias("valid_days"), F.var_pop("x").alias("_var_x")), keys)
        .withColumn("l5", F.array_min(F.expr(window_sum(5))))
        .withColumn("m10", F.array_max(F.expr(window_sum(10))))
    )
    enough = F.col("valid_days") >= MIN_WEEK_DAYS
    rhythm = rhythm.select(
        *keys, "valid_days",
        F.when(enough & (F.col("_var_x") > 0), F.col("_var_p") / F.col("_var_x")).alias("is_steps"),
        F.when(enough, F.col("l5")).alias("l5"), F.when(enough, F.col("m10")).alias("m10"),
        F.when(enough & (F.col("m10") + F.col("l5") > 0),
               (F.col("m10") - F.col("l5")) / (F.col("m10") + F.col("l5"))).alias("ra"),
    ).withColumnRenamed("anchor", "day")

    prev = daily.select("patient_id", F.date_add("day", 1).alias("day"), F.col("resting_hr").alias("_prev_rhr"))
    by_day = Window.partitionBy("patient_id").orderBy(_day_number(F.col("day")))
    week, pairs = by_day.rangeBetween(-6, 0), by_day.rangeBetween(-5, 0)  # a pair (d-1, d) is inside if d-1 >= D-6
    sq = F.pow(F.col("resting_hr") - F.col("_prev_rhr"), 2)
    return (
        daily.join(prev, ["patient_id", "day"], "left")
        .withColumn("source_platform", _platforms(F.flatten(F.collect_list(
            F.coalesce(F.split("source_platform", ","), F.array().cast("array<string>"))).over(week))))
        .withColumn("sleep_midpoint_sd", F.when(F.count("sleep_midpoint").over(week) >= MIN_MIDPOINTS,
                                                F.stddev_samp("sleep_midpoint").over(week)))
        .withColumn("resting_hr_rmssd", F.when(F.count(sq).over(pairs) >= MIN_RHR_PAIRS, F.sqrt(F.avg(sq).over(pairs))))
        .join(rhythm, ["patient_id", "day"], "left")
        .withColumn("valid_days", F.coalesce("valid_days", F.lit(0)))
        .select(*WEEKLY_COLUMNS)
    )


def _circular_diff_and_sd(x: Column, base: Window) -> tuple[Column, Column]:
    """For clock hours: (shortest diff to the circular mean in [-12, 12), circular standard deviation), in hours."""
    to_rad, to_hours = 2 * math.pi / 24, 24 / (2 * math.pi)
    c, s = F.avg(F.cos(x * to_rad)).over(base), F.avg(F.sin(x * to_rad)).over(base)
    mean = F.atan2(s, c) * to_hours
    r = F.sqrt(c * c + s * s)
    sd = F.when(r > 1e-9, F.sqrt(-2 * F.log(F.least(r, F.lit(1.0)))) * to_hours)  # null: spread all around the clock
    return F.pmod(x - mean + 12, F.lit(24.0)) - 12, sd


def _min_scale() -> Column:
    """MIN_SCALE of the row's feature."""
    return F.element_at(F.create_map(*[F.lit(x) for kv in MIN_SCALE.items() for x in kv]), F.col("feature"))


def _long(daily: DataFrame, *extra: Callable[[str], Column]) -> DataFrame:
    """gold_daily with one row per feature of BASELINE_FEATURES: patient_id, day, source_platform, gold_run_at,
    feature, value and the struct fields extra makes from a feature name."""
    per_feature = F.explode(F.array(*[
        F.struct(F.lit(f).alias("feature"), F.col(f).cast("double").alias("value"), *[e(f) for e in extra])
        for f in BASELINE_FEATURES]))
    return daily.select("patient_id", "day", "source_platform", "gold_run_at", per_feature.alias("_f")).select(
        "patient_id", "day", "source_platform", "gold_run_at", "_f.*")


def gold_baseline(daily: DataFrame) -> DataFrame:
    # Computed on the long table and pivoted back: the same few window aggregates for any number of features, instead
    # of a window column per feature in one ever larger generated method.
    long = _long(daily)
    base = (Window.partitionBy("patient_id", "feature").orderBy(_day_number(F.col("day")))
            .rangeBetween(-BASELINE_DAYS, -1))
    value = F.col("value")
    circular = F.col("feature").isin(*CIRCULAR_FEATURES)
    c_diff, c_sd = _circular_diff_and_sd(value, base)
    diff = F.when(circular, c_diff).otherwise(value - F.avg(value).over(base))
    sd = F.when(circular, c_sd).otherwise(F.stddev_samp(value).over(base))
    enough = (F.count(value).over(base) >= MIN_BASELINE_DAYS) & value.isNotNull()
    rows = long.select("patient_id", "day", "source_platform", "gold_run_at", "feature",
                       F.when(enough, diff).alias("diff"),
                       F.when(enough & sd.isNotNull(), diff / F.greatest(sd, _min_scale())).alias("z"))
    wide = (rows.groupBy("patient_id", "day", "source_platform", "gold_run_at")
            .pivot("feature", BASELINE_FEATURES).agg(F.first("diff").alias("diff"), F.first("z").alias("z")))
    return wide.select("patient_id", "day", "source_platform", "gold_run_at",
                       *[c for f in BASELINE_FEATURES for c in (f"{f}_diff", f"{f}_z")])


def _median(a: Column) -> Column:
    """Median of a numeric array (mean of the two middle values when even); null when empty."""
    n, s = F.size(a), F.array_sort(a)
    lo = F.try_element_at(s, F.floor((n - 1) / 2).cast("int") + 1)
    hi = F.try_element_at(s, F.floor(n / 2).cast("int") + 1)
    return F.when(n > 0, (lo + hi) / 2)


def _feature_coverage(f: str) -> Column:
    if f in ACTIVITY_FEATURES:
        return F.least(F.coalesce(F.col("wear_hours"), F.lit(0.0)) / 24, F.lit(1.0))
    if f == "resting_hr":
        return F.coalesce(F.col("resting_hr_coverage"), F.lit(0.0))
    return F.when(F.col(f).isNotNull(), 1.0).otherwise(0.0)  # sleep features and the other night signals


def gold_features(daily: DataFrame) -> DataFrame:
    """gold_daily as a long table: one row per patient, day and feature, with the worker's baseline."""
    long = _long(daily, lambda f: (F.col(f"{f}_n") if f in NIGHT_SIGNALS else F.lit(None)).cast("int").alias("n"),
                 lambda f: _feature_coverage(f).cast("double").alias("coverage"))
    history = long.filter(F.col("value").isNotNull()).select(
        F.col("patient_id").alias("_pid"), F.col("feature").alias("_feature"), F.col("day").alias("_day"),
        F.col("value").alias("_v"))
    in_window = ((F.col("patient_id") == F.col("_pid")) & (F.col("feature") == F.col("_feature"))
                 & (F.col("_day") >= F.date_sub("day", BASELINE_DAYS)) & (F.col("_day") < F.col("day")))
    circular = F.col("feature").isin(*CIRCULAR_FEATURES)
    # clock hours: each baseline value as the shortest way around the clock from the day's value, in [-12, 12)
    h = F.when(circular, F.pmod(F.col("_v") - F.col("value") + 12, F.lit(24.0)) - 12).otherwise(F.col("_v"))
    grouped = (long.join(history, in_window, "left")
               .groupBy(*long.columns).agg(F.collect_list(h).alias("_h")))
    med = _median(F.col("_h"))
    mad = _median(F.transform(F.col("_h"), lambda x: F.abs(x - med)))
    enough = F.size("_h") >= MIN_BASELINE_DAYS
    baseline = F.when(enough, F.when(circular, F.pmod(F.col("value") + med, F.lit(24.0))).otherwise(med))
    diff = F.when(circular, -med).otherwise(F.col("value") - med)
    scale = F.when(enough, F.greatest(MAD_SCALE * mad, _min_scale()))
    return grouped.select(
        "patient_id", "day", "feature", "value", "n", "coverage",
        baseline.alias("baseline_median"), scale.alias("baseline_scale"), F.size("_h").alias("baseline_n"),
        F.when(enough & F.col("value").isNotNull(), diff / scale).alias("z"),
        "source_platform", "gold_run_at",
    ).select(*FEATURE_COLUMNS)


def gold_hourly(ev: DataFrame, run_at: datetime) -> DataFrame:
    keys = ["patient_id", "day", "hod"]
    m = F.col("measurement")
    phone = _is_phone()
    channel = (F.when(m == STEPS, F.when(phone, 0).otherwise(3)).when(m == DISTANCE, F.when(phone, 1).otherwise(4))
               .when(m == FLIGHTS, 2).when(m == HEART_RATE, HR_CHANNEL).when(m == ACTIVE_ENERGY, 6))
    points = (
        ev.withColumn("ch", channel).filter(F.col("ch").isNotNull())
        .groupBy("patient_id", F.to_date("start").alias("day"), F.hour("start").alias("hod"), "ch")
        .agg(F.sum("value").alias("_sum"), F.avg("value").alias("_avg"), F.collect_set("source_platform").alias("_p"))
        .select(*keys, "ch", "_p", F.when(F.col("ch") == HR_CHANNEL, F.col("_avg") / 60)
                .when(F.col("ch") == 6, F.col("_sum") * 1000 / 60).otherwise(F.col("_sum")).alias("v"))
    )
    cells = [points]
    for ch, measurements in ((7, ASLEEP), (8, IN_BED)):
        covered = (
            ev.filter(m.isin(*measurements) & (F.col("end") > F.col("start")))
            .withColumn("h", F.explode(_hours_touched(F.col("start"), F.col("end"))))
            .groupBy("patient_id", F.to_date("h").alias("day"), F.hour("h").alias("hod"))
            .agg(F.collect_set("source_platform").alias("_p"))
        )
        cells.append(
            covered.select("patient_id", "day").distinct()
            .withColumn("hod", F.explode(F.sequence(F.lit(0), F.lit(OPENMHC_HOURS - 1))))
            .join(covered, keys, "left")
            .select(*keys, F.lit(ch).alias("ch"), F.coalesce("_p", F.array().cast("array<string>")).alias("_p"),
                    F.when(F.col("_p").isNotNull(), 1.0).otherwise(0.0).alias("v"))
        )
    long = cells[0].unionByName(cells[1]).unionByName(cells[2])
    by_day = long.groupBy("patient_id", "day").agg(
        F.map_from_entries(F.collect_list(F.struct(F.col("hod") * OPENMHC_CHANNELS + F.col("ch"), "v"))).alias("_m"),
        F.count_distinct(F.when(F.col("ch") == HR_CHANNEL, F.col("hod"))).alias("wear_hours"),
        _platforms(F.flatten(F.collect_list("_p"))).alias("source_platform"),
    )

    def matrix(cell):  # 19 x 24 array (OpenMHC order) of cell(value of that channel and hour, null if not observed)
        return F.transform(F.sequence(F.lit(0), F.lit(OPENMHC_CHANNELS - 1)), lambda c: F.transform(
            F.sequence(F.lit(0), F.lit(OPENMHC_HOURS - 1)),
            lambda h: cell(F.try_element_at(F.col("_m"), h * OPENMHC_CHANNELS + c))))

    return (_complete(by_day, run_at)
            .withColumn("values", matrix(lambda v: F.coalesce(v, F.lit(0.0))))
            .withColumn("mask", matrix(lambda v: v.isNull().cast("tinyint")))
            .withColumn("gold_run_at", F.lit(run_at).cast("timestamp"))
            .select(*HOURLY_COLUMNS))


def build_gold(silver: DataFrame, run_at: datetime) -> dict[str, DataFrame]:
    # The five tables share ev, grid and daily. Cached, the first write computes them once and the other writes
    # reuse them instead of reading and shuffling silver again (Spark matches cached plans inside later queries).
    ev = events(silver).persist()
    daily, grid = gold_daily(ev, run_at)
    grid, daily = grid.persist(), daily.persist()
    return {"gold_daily": daily, "gold_weekly": gold_weekly(daily, grid), "gold_baseline": gold_baseline(daily),
            "gold_features": gold_features(daily), "gold_hourly": gold_hourly(ev, run_at)}


def main() -> None:
    # --- Config from environment ---
    lakefs_endpoint = os.environ["LAKEFS_ENDPOINT"]
    lakefs_access_key = os.environ["LAKEFS_ACCESS_KEY"]
    lakefs_secret_key = os.environ["LAKEFS_SECRET_KEY"]
    silver_repo = os.environ.get("SILVER_LAKEFS_REPO", "lake-silver")
    silver_branch = os.environ.get("SILVER_READ_BRANCH", "main")
    gold_repo = os.environ.get("GOLD_LAKEFS_REPO", "lake-gold")
    gold_branch = os.environ.get("GOLD_LAKEFS_BRANCH", "processed")
    time_zone = os.environ.get("GOLD_TIMEZONE", "Europe/Berlin")
    silver_path = f"s3a://{silver_repo}/{silver_branch}/silver_datalake"

    # --- Spark Session ---
    spark = SparkSession.builder \
        .appName("SILVER_TO_GOLD_BATCH") \
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension") \
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog") \
        .config("spark.delta.logStore.class", "org.apache.spark.sql.delta.storage.S3SingleDriverLogStore") \
        .config("spark.sql.session.timeZone", time_zone) \
        .getOrCreate()

    # --- S3A config: both repositories are on LakeFS ---
    settings = {
        "fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
        "fs.s3a.path.style.access": "true",
        "fs.s3a.connection.ssl.enabled": "false",
        "fs.s3a.endpoint.region": "us-east-1",
    }
    for repo in (silver_repo, gold_repo):
        settings[f"fs.s3a.bucket.{repo}.endpoint"] = lakefs_endpoint
        settings[f"fs.s3a.bucket.{repo}.access.key"] = lakefs_access_key
        settings[f"fs.s3a.bucket.{repo}.secret.key"] = lakefs_secret_key
    hadoop_conf = spark.sparkContext._jsc.hadoopConfiguration()
    for k, v in settings.items():
        spark.conf.set(f"spark.hadoop.{k}", v)
        hadoop_conf.set(k, v)

    # --- Read Silver, write Gold (full recompute) ---
    run_at = datetime.now(timezone.utc)
    silver = spark.read.format("delta").load(silver_path)
    for name, df in build_gold(silver, run_at).items():
        df.write.format("delta").mode("overwrite").option("overwriteSchema", "true") \
            .save(f"s3a://{gold_repo}/{gold_branch}/{name}")

    spark.stop()


if __name__ == "__main__":
    main()
