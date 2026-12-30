"""Gold features of jobs/silver_to_gold.py on synthetic silver rows (dates in the past, as with OpenMHC)."""
import math
from datetime import date, datetime, timedelta, timezone

import pytest

g = pytest.importorskip("silver_to_gold")

D1 = datetime(2020, 3, 1)
RUN_AT = datetime(2026, 12, 14, 2, tzinfo=timezone.utc)


def at(day: int, hour: float) -> datetime:
    """Day 1 = D1; hours may be negative or past 24."""
    return D1 + timedelta(days=day - 1, hours=hour)


def day(n: int) -> date:
    return at(n, 0).date()


class Silver:
    def __init__(self):
        self.rows = []

    def add(self, measurement, start, end, value, patient="p1", platform="apple-health", period=True, device=None):
        self.rows.append((patient, measurement, float(value), start, ("",), datetime(2026, 1, 1),
                          start if period else None, end if period else None, platform, device))
        return self

    def steps(self, d, by_hour, **kw):
        for h, n in by_hour.items():
            self.add("steps", at(d, h), at(d, h + 1), n, **kw)
        return self

    def hr(self, d, by_hour, **kw):
        for h, bpm in by_hour.items():
            self.add("heart-rate", at(d, h + 0.5), None, bpm, period=False, **kw)
        return self

    def sleep(self, start, end, measurement="sleep-asleep", **kw):
        return self.add(measurement, start, end, (end - start).total_seconds() / 60, **kw)

    def gold(self, spark, run_at=RUN_AT):
        df = spark.createDataFrame(self.rows, (
            "device_id string, measurement string, value double, event_time timestamp, tags struct<category:string>, "
            "ingestion_timestamp timestamp, period_start timestamp, period_end timestamp, source_platform string, "
            "source_device_id string"))
        key = lambda r: (r.patient_id, r.day, r.feature) if "feature" in r.__fields__ else (r.patient_id, r.day)  # noqa: E731
        tables = {name: {key(r): r for r in t.collect()} for name, t in g.build_gold(df, run_at).items()}
        spark.catalog.clearCache()  # build_gold caches its shared tables; freed here, or the suite runs out of memory
        return tables


def worn_all_day(s, d, **kw):
    return s.hr(d, {h: 70 for h in range(24)}, **kw)


# --- gold_daily: sleep ---------------------------------------------------------------------------------------------
def test_sleep_across_midnight(spark):
    s = Silver().sleep(at(1, 23), at(2, 7)).sleep(at(1, 22.5), at(2, 7.5), "sleep-in-bed")
    r = s.gold(spark)["gold_daily"][("p1", day(2))]  # the night ending on the morning of day 2
    assert r.sleep_minutes == 480
    assert r.inbed_minutes == 540
    assert r.sleep_efficiency == pytest.approx(480 / 540)
    assert (r.bedtime, r.wake_time, r.sleep_midpoint) == (-1, 7, 3)


def test_noon_to_noon_split(spark):
    # asleep 10:00-14:00 on day 2: two hours end sleep day 2, two hours start sleep day 3
    daily = Silver().sleep(at(2, 10), at(2, 14)).gold(spark)["gold_daily"]
    assert daily[("p1", day(2))].sleep_minutes == 120
    assert daily[("p1", day(2))].wake_time == 12
    assert daily[("p1", day(3))].sleep_minutes == 120
    assert daily[("p1", day(3))].bedtime == -12


def test_overlaps_count_once_and_main_episode_ignores_the_nap(spark):
    s = (Silver().sleep(at(1, 23), at(2, 3)).sleep(at(2, 2), at(2, 6), "sleep-deep")  # overlap 02-03
         .sleep(at(2, 6.5), at(2, 7))      # 30 min gap: same episode
         .sleep(at(1, 14), at(1, 15)))     # afternoon nap, same sleep day, more than 60 min apart
    r = s.gold(spark)["gold_daily"][("p1", day(2))]
    assert r.sleep_minutes == 7 * 60 + 30 + 60
    assert (r.bedtime, r.wake_time) == (-1, 7)
    assert r.inbed_minutes is None and r.sleep_efficiency is None  # no in-bed record


def test_resting_hr_is_the_10th_percentile_of_heart_rate_in_the_main_sleep(spark):
    s = Silver().sleep(at(1, 23), at(2, 6)).sleep(at(1, 14), at(1, 15))  # the night and a nap, same sleep day
    for i, bpm in enumerate(range(50, 61)):  # 11 readings 50..60 between 01:00 and 04:00: p10 = 51
        s.add("heart-rate", at(2, 1 + i * 0.25), None, bpm, period=False)
    s.add("heart-rate", at(1, 14.5), None, 40, period=False)  # in the nap: not the main sleep
    s.add("heart-rate", at(2, 20), None, 40, period=False)    # awake
    r = s.gold(spark)["gold_daily"][("p1", day(2))]
    assert r.resting_hr == pytest.approx(51)
    assert r.resting_hr_coverage == pytest.approx(3 / 7)  # readings in 3 of the 7 hours 23:00-06:00 touches


def test_main_sleep_without_heart_rate_has_coverage_0(spark):
    r = Silver().sleep(at(1, 23), at(2, 6)).gold(spark)["gold_daily"][("p1", day(2))]
    assert r.resting_hr is None and r.resting_hr_coverage == 0


def test_sleep_from_one_device(spark):
    # a watch and a ring on the same night: the watch has more asleep minutes, so only its night counts
    s = (Silver().sleep(at(1, 23), at(2, 7), device="apple-watch").sleep(at(1, 22), at(2, 5), device="oura-ring")
         .sleep(at(1, 22.5), at(2, 7.5), "sleep-in-bed", device="iPhone 15"))  # in bed from the phone
    r = s.gold(spark)["gold_daily"][("p1", day(2))]
    assert r.sleep_minutes == 480  # not the union 22:00-07:00 (540)
    assert (r.bedtime, r.wake_time) == (-1, 7)
    assert r.inbed_minutes == 540 and r.sleep_efficiency == pytest.approx(480 / 540)


def test_night_signals_are_averaged_over_the_main_sleep(spark):
    s = Silver().sleep(at(1, 23), at(2, 6)).sleep(at(2, 23), at(3, 6))
    spot = lambda m, h, v: s.add(m, at(2, h), None, v, period=False)  # noqa: E731
    spot("blood-oxygen", 1, 0.96)         # Apple: a fraction, so 96 %
    spot("oxygen-saturation", 3, 98)      # other vendors: percent
    spot("oxygen-saturation", 4, 50)      # implausible: dropped
    spot("oxygen-saturation", 12, 90)     # awake: not the main sleep
    spot("respiratory-rate", 2, 14).add("respiratory-rate", at(2, 4), None, 16, period=False)
    spot("heart-rate-variability-sdnn", 6, 40)  # stamped at the end of the sleep: counts
    spot("heart-rate-variability", 5, 30)       # Oura / WHOOP / Google Health: RMSSD
    daily = s.gold(spark)["gold_daily"]
    r = daily[("p1", day(2))]
    assert (r.spo2, r.spo2_n) == (pytest.approx(97), 2)
    assert (r.resp_rate, r.resp_rate_n) == (pytest.approx(15), 2)
    assert (r.hrv_sdnn, r.hrv_sdnn_n) == (40, 1)
    assert (r.hrv_rmssd, r.hrv_rmssd_n) == (30, 1)
    quiet = daily[("p1", day(3))]  # a main sleep without readings: 0 readings, no value
    assert (quiet.spo2, quiet.spo2_n, quiet.hrv_rmssd_n) == (None, 0, 0)


def test_awake_hr_leaves_out_the_asleep_hours(spark):
    s = Silver().hr(1, {h: 50 if h < 6 else 80 for h in range(24)}).sleep(at(0, 23), at(1, 6))
    assert s.gold(spark)["gold_daily"][("p1", day(1))].awake_hr == pytest.approx(80)


def test_old_silver_rows_without_period_use_value_minutes(spark):
    s = Silver().add("sleep-asleep", at(1, 23), None, 480, period=False)
    assert s.gold(spark)["gold_daily"][("p1", day(2))].wake_time == 7


# --- gold_daily: activity --------------------------------------------------------------------------------------------
def test_activity_features_and_missing_hours_count_as_zero(spark):
    s = worn_all_day(Silver(), 1).steps(1, {2: 40, 9: 300, 10: 250, 14: 100, 23: 10}).sleep(at(0, 23), at(1, 7))
    r = s.gold(spark)["gold_daily"][("p1", day(1))]
    assert r.wear_hours == 24
    assert r.steps_total == 700
    assert r.active_hours == 2
    assert r.night_steps == 40
    # 06-22 worn hours (16) minus active 9 and 10 minus asleep hour 6
    assert r.sedentary_wake_hours == 13
    assert r.source_platform == "apple-health" and r.gold_run_at == RUN_AT.replace(tzinfo=None)


def test_too_few_worn_hours_leaves_activity_empty(spark):
    r = Silver().steps(1, {h: 100 for h in range(9)}).gold(spark)["gold_daily"][("p1", day(1))]
    assert r.wear_hours == 9
    assert r.steps_total is None and r.acrophase_hour is None and r.iv_steps is None


def test_acrophase_is_the_peak_hour_midpoint(spark):
    r = worn_all_day(Silver(), 1).steps(1, {14: 500}).gold(spark)["gold_daily"][("p1", day(1))]
    assert r.acrophase_hour == pytest.approx(14.5)


def test_iv_steps_formula(spark):
    by_hour = {h: 100 * (h % 2) + 5 * h for h in range(8, 20)}
    r = worn_all_day(Silver(), 1).steps(1, by_hour).gold(spark)["gold_daily"][("p1", day(1))]
    x = [by_hour.get(h, 0) for h in range(24)]
    mean = sum(x) / 24
    expected = (sum((x[h] - x[h - 1]) ** 2 for h in range(1, 24)) / 23) / (sum((v - mean) ** 2 for v in x) / 24)
    assert r.iv_steps == pytest.approx(expected)


# --- gold_weekly -----------------------------------------------------------------------------------------------------
def test_weekly_rhythm(spark):
    s = Silver()
    for d in range(1, 8):
        worn_all_day(s, d).steps(d, {h: 100 for h in range(8, 18)})
    weekly = s.gold(spark)["gold_weekly"]
    r = weekly[("p1", day(7))]
    assert r.valid_days == 7
    assert (r.is_steps, r.l5, r.m10, r.ra) == (pytest.approx(1), 0, 100, 1)
    early = weekly[("p1", day(3))]  # only 3 valid days in its window
    assert early.valid_days == 3 and early.is_steps is None and early.ra is None


def test_weekly_sleep_midpoint_sd_and_resting_hr_rmssd(spark):
    s = Silver()
    for d, shift, rhr in [(1, 0, 50), (2, 1, 53), (3, 2, 49), (4, 0, 52)]:
        s.sleep(at(d, -1 + shift), at(d, 7 + shift)).hr(d, {3: rhr})
    r = s.gold(spark)["gold_weekly"][("p1", day(4))]
    assert r.sleep_midpoint_sd == pytest.approx(math.sqrt(((3 - 3.75) ** 2 * 2 + 0.25 ** 2 + 1.25 ** 2) / 3))
    assert r.resting_hr_rmssd == pytest.approx(math.sqrt((9 + 16 + 9) / 3))
    assert s.gold(spark)["gold_weekly"][("p1", day(3))].resting_hr_rmssd is None  # only 2 pairs


# --- gold_baseline ---------------------------------------------------------------------------------------------------
def test_baseline_uses_the_previous_28_days_of_the_patient(spark):
    s = Silver()
    for d in range(1, 30):  # 28 nights alternating 360 / 480 min, then 500 min on day 29
        minutes = 500 if d == 29 else (360 if d % 2 else 480)
        s.sleep(at(d, 0), at(d, 0) + timedelta(minutes=minutes))
    for d in range(1, 14):  # p2 has only 13 earlier nights
        s.sleep(at(d, 0), at(d, 7), patient="p2")
    s.sleep(at(60, 0), at(60, 7))  # p1 again after a long gap: no baseline days
    baseline = s.gold(spark)["gold_baseline"]
    r = baseline[("p1", day(29))]
    assert r.sleep_minutes_diff == pytest.approx(80)
    assert r.sleep_minutes_z == pytest.approx(80 / math.sqrt(28 * 60 ** 2 / 27))
    assert baseline[("p1", day(14))].sleep_minutes_diff is None  # 13 earlier nights
    assert baseline[("p1", day(15))].sleep_minutes_diff is not None  # 14 earlier nights
    assert baseline[("p2", day(13))].sleep_minutes_diff is None
    assert baseline[("p1", day(60))].sleep_minutes_diff is None


def test_z_is_floored_when_the_baseline_barely_varies(spark):
    s = Silver()
    for d in range(1, 30):  # 28 nights of exactly 420 min, then 430: sd 0, so z divides by MIN_SCALE (30 min)
        s.sleep(at(d, 0), at(d, 0) + timedelta(minutes=430 if d == 29 else 420))
    r = s.gold(spark)["gold_baseline"][("p1", day(29))]
    assert r.sleep_minutes_diff == pytest.approx(10)
    assert r.sleep_minutes_z == pytest.approx(10 / 30)


def test_acrophase_baseline_goes_around_the_clock(spark):
    s = Silver()
    for d in range(1, 30):  # peaks alternate 23:30 / 00:30 (mean: midnight), then 01:30 on day 29
        worn_all_day(s, d).steps(d, {1 if d == 29 else (23 if d % 2 else 0): 500})
    r = s.gold(spark)["gold_baseline"][("p1", day(29))]
    assert r.acrophase_hour_diff == pytest.approx(1.5)  # not 1.5 - 12 (the plain mean of 23.5 and 0.5)
    assert r.acrophase_hour_z == pytest.approx(1.5)     # circular sd ~0.5 h, floored to 1 h


# --- gold_features ---------------------------------------------------------------------------------------------------
def test_features_one_row_per_feature_with_coverage_and_n(spark):
    s = worn_all_day(Silver(), 2).steps(2, {9: 300}).sleep(at(1, 23), at(2, 6))
    s.add("oxygen-saturation", at(2, 3), None, 95, period=False)
    features = s.gold(spark)["gold_features"]
    assert {f for (_, d, f) in features if d == day(2)} == set(g.BASELINE_FEATURES)
    steps = features[("p1", day(2), "steps_total")]
    assert (steps.value, steps.n, steps.coverage) == (300, None, 1.0)  # 24 worn hours
    spo2 = features[("p1", day(2), "spo2")]
    assert (spo2.value, spo2.n, spo2.coverage) == (95, 1, 1.0)
    rhr = features[("p1", day(2), "resting_hr")]
    assert rhr.value == 70 and rhr.coverage == pytest.approx(6 / 7)  # no reading in 23:00-24:00 of day 1
    resp = features[("p1", day(2), "resp_rate")]
    assert (resp.value, resp.n, resp.coverage) == (None, 0, 0.0)
    assert spo2.baseline_median is None and spo2.z is None and spo2.baseline_n == 0


def test_features_baseline_is_the_median_and_mad_of_the_previous_28_days(spark):
    s = Silver()
    for d in range(1, 30):  # 28 nights alternating 360 / 480 min, then 500 min on day 29
        minutes = 500 if d == 29 else (360 if d % 2 else 480)
        s.sleep(at(d, 0), at(d, 0) + timedelta(minutes=minutes))
    features = s.gold(spark)["gold_features"]
    r = features[("p1", day(29), "sleep_minutes")]
    assert (r.baseline_median, r.baseline_n) == (420, 28)
    assert r.baseline_scale == pytest.approx(1.4826 * 60)
    assert r.z == pytest.approx(80 / (1.4826 * 60))
    assert features[("p1", day(14), "sleep_minutes")].baseline_median is None  # 13 earlier nights
    assert features[("p1", day(15), "sleep_minutes")].baseline_n == 14
    floored = features[("p1", day(29), "bedtime")]  # every bedtime 00:00: MAD 0, floored to MIN_SCALE
    assert (floored.baseline_median, floored.baseline_scale, floored.z) == (0, 0.5, 0)


def test_features_acrophase_baseline_goes_around_the_clock(spark):
    s = Silver()
    for d in range(1, 30):  # peaks alternate 23:30 / 00:30, then 01:30 on day 29
        worn_all_day(s, d).steps(d, {1 if d == 29 else (23 if d % 2 else 0): 500})
    r = s.gold(spark)["gold_features"][("p1", day(29), "acrophase_hour")]
    assert r.baseline_median == pytest.approx(0)  # midnight, not noon
    assert r.baseline_scale == 1.0                # MAD 0.5 h * 1.4826, floored to 1 h
    assert r.z == pytest.approx(1.5)


def test_only_complete_days(spark):
    # the run at 02:00 on day 3: day 3 and its night (ends at noon) are still going on
    s = worn_all_day(Silver(), 2).hr(3, {0: 60, 1: 60}).steps(3, {0: 100}).sleep(at(2, 23), at(3, 2))
    gold = s.gold(spark, run_at=at(3, 2).replace(tzinfo=timezone.utc))
    assert {k[1] for k in gold["gold_daily"]} == {day(2)}
    assert {k[1] for k in gold["gold_hourly"]} == {day(2)}
    assert {k[1] for k in gold["gold_weekly"]} == {day(2)} and {k[1] for k in gold["gold_baseline"]} == {day(2)}


def test_duplicates_count_once(spark):
    s = Silver().sleep(at(1, 23), at(2, 7)).sleep(at(1, 23), at(2, 7))
    assert s.gold(spark)["gold_daily"][("p1", day(2))].sleep_minutes == 480


def test_daily_steps_use_the_watch_only(spark):
    # one walk, recorded by the phone and the watch: counted once, from the watch
    s = (worn_all_day(Silver(), 1).steps(1, {9: 1000}, device="iPhone 15").steps(1, {9: 1000}, device="apple-watch")
         .steps(1, {14: 500}, device="iPhone 15"))  # phone only: not counted
    r = s.gold(spark)["gold_daily"][("p1", day(1))]
    assert r.steps_total == 1000
    assert r.active_hours == 1


def test_daily_steps_from_one_watch(spark):
    # a watch and a ring on the same walk: only the device with more steps that day counts (the ring, 1100)
    s = (worn_all_day(Silver(), 1).steps(1, {9: 1000}, device="apple-watch")
         .steps(1, {9: 800, 15: 300}, device="oura-ring"))
    assert s.gold(spark)["gold_daily"][("p1", day(1))].steps_total == 1100


# --- gold_hourly ---------------------------------------------------------------------------------------------------
def hourly(spark, s):
    return s.gold(spark)["gold_hourly"]


def test_hourly_phone_and_watch_channels_and_units(spark):
    s = (Silver().steps(1, {8: 100}, device="iPhone 15").steps(1, {8: 300}, device="apple-watch")
         .add("distance-walking-running", at(1, 8), at(1, 9), 80, device="iphone")
         .add("distance-walking-running", at(1, 8), at(1, 9), 250)  # no device: watch
         .add("flights-climbed", at(1, 8), at(1, 9), 3, device="apple-watch")
         .add("active-energy-burned", at(1, 8), at(1, 9), 30)
         .hr(1, {8: 60}).add("heart-rate", at(1, 8.75), None, 90, period=False))
    r = hourly(spark, s)[("p1", day(1))]
    assert [r.values[c][8] for c in range(7)] == [100, 80, 3, 300, 250, 75 / 60, 30 * 1000 / 60]
    assert [r.mask[c][8] for c in range(7)] == [0] * 7  # 0 = observed


def test_hourly_openmhc_layout_mask_1_is_missing_filled_with_0(spark):
    r = hourly(spark, Silver().hr(1, {3: 70, 4: 72}))[("p1", day(1))]
    assert len(r.values) == len(r.mask) == 19 and all(len(row) == 24 for row in r.values + r.mask)
    observed = {(c, h) for c in range(19) for h in range(24) if r.mask[c][h] == 0}
    assert observed == {(5, 3), (5, 4)}
    assert all(r.values[c][h] == 0.0 for c in range(19) for h in range(24) if (c, h) not in observed)
    assert not any(math.isnan(v) for row in r.values for v in row)
    assert all(r.mask[c][h] == 1 for c in range(9, 19) for h in range(24))  # workouts: never observed


def test_hourly_sleep_split_into_hours_across_midnight(spark):
    g_ = hourly(spark, Silver().sleep(at(1, 22.5), at(2, 6)).sleep(at(1, 22), at(2, 6.25), "sleep-in-bed"))
    d1, d2 = g_[("p1", day(1))], g_[("p1", day(2))]
    assert d1.values[7] == [0.0] * 22 + [1.0, 1.0]
    assert d2.values[7] == [1.0] * 6 + [0.0] * 18
    assert d2.values[8] == [1.0] * 7 + [0.0] * 17
    assert all(d1.mask[c][h] == 0 for c in (7, 8) for h in range(24))  # the channel is observed all day
    assert all(d1.mask[c][h] == 1 for c in range(7) for h in range(24))


def test_hourly_wear_hours_count_only_heart_rate_hours(spark):
    s = Silver().hr(1, {h: 60 for h in range(5)}).steps(1, {h: 500 for h in range(10, 20)})
    r = hourly(spark, s)[("p1", day(1))]
    assert r.wear_hours == 5
    assert s.gold(spark)["gold_daily"][("p1", day(1))].wear_hours == 15  # gold_daily also counts step hours
