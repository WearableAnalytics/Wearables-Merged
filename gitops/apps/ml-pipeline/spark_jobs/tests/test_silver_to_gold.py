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

    def gold(self, spark):
        df = spark.createDataFrame(self.rows, (
            "device_id string, measurement string, value double, event_time timestamp, tags struct<category:string>, "
            "ingestion_timestamp timestamp, period_start timestamp, period_end timestamp, source_platform string, "
            "source_device_id string"))
        return {name: {(r.patient_id, r.day): r for r in t.collect()} for name, t in g.build_gold(df, RUN_AT).items()}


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


def test_resting_hr_is_the_lowest_hourly_hr_while_asleep(spark):
    s = (Silver().sleep(at(1, 23), at(2, 6))
         .hr(2, {1: 60, 2: 52, 3: 54, 20: 45})   # 20:00 is not asleep
         .add("heart-rate", at(2, 2.75), None, 50, period=False))  # hour 2 mean = 51
    assert s.gold(spark)["gold_daily"][("p1", day(2))].resting_hr == 51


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
    for d in range(1, 30):  # 28 nights alternating 400 / 440 min, then 500 min on day 29
        minutes = 500 if d == 29 else (400 if d % 2 else 440)
        s.sleep(at(d, 0), at(d, 0) + timedelta(minutes=minutes))
    for d in range(1, 14):  # p2 has only 13 earlier nights
        s.sleep(at(d, 0), at(d, 7), patient="p2")
    s.sleep(at(60, 0), at(60, 7))  # p1 again after a long gap: no baseline days
    baseline = s.gold(spark)["gold_baseline"]
    r = baseline[("p1", day(29))]
    assert r.sleep_minutes_diff == pytest.approx(80)
    assert r.sleep_minutes_z == pytest.approx(80 / math.sqrt(28 * 20 ** 2 / 27))
    assert baseline[("p1", day(14))].sleep_minutes_diff is None  # 13 earlier nights
    assert baseline[("p1", day(15))].sleep_minutes_diff is not None  # 14 earlier nights
    assert baseline[("p2", day(13))].sleep_minutes_diff is None
    assert baseline[("p1", day(60))].sleep_minutes_diff is None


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
