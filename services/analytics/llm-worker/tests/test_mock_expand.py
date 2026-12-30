"""Expanding a hand-written scenario into serving rows for one mock device: daily values, 5-minute buckets, sleep and
exercise episodes, and what the device offers. Pure functions, no database."""

from datetime import UTC, date, datetime, timedelta
from statistics import mean
from zoneinfo import ZoneInfo

import pytest

from llm_worker.mock.expand import expand
from llm_worker.mock.scenario import Scenario

TODAY = date(2026, 3, 14)
BERLIN = ZoneInfo("Europe/Berlin")


def scenario(device: str = "apple_watch", **changes) -> Scenario:
    data = {
        "name": "test",
        "summary": "test",
        "patient": {"id": "00000000-0000-4000-8000-000000000001", "label": "P-001", "birth_year": 1960, "sex": "F"},
        "device": device,
        "baseline": {"rhr": 60, "hrv": 40, "resp_rate": 15, "spo2": 96, "skin_temp_delta": 0.0, "steps": 8000},
        "nights": {"2026-03-14": {"rhr": 70, "spo2": 93, "steps": 3000}},
    }
    return Scenario.model_validate(data | changes)


def daily(rows, metric: str, day: date):
    return next(r for r in rows.daily if r.metric == metric and r.day == day)


def buckets(rows, signal: str, context: str | None = None, night: date | None = None):
    found = [b for b in rows.series if b.signal == signal and (context is None or b.context == context)]
    if night is not None:
        sleep = next(e for e in rows.episodes if e.kind == "sleep" and e.end_at.astimezone(BERLIN).date() == night)
        found = [b for b in found if sleep.start_at <= b.bucket_start < sleep.end_at]
    return found


def test_daily_values_only_for_the_metrics_the_device_delivers():
    rows = expand(scenario("garmin"), today=TODAY, days=3, series_days=1)

    metrics = {r.metric for r in rows.daily}
    activity = {"active_hours", "sedentary_wake_hours", "night_steps", "acrophase_hour", "iv_steps", "awake_hr"}
    assert metrics == {"rhr", "hrv_rmssd", "resp_rate", "spo2", "steps", *activity}  # no SDNN, no skin temperature
    assert {r.day for r in rows.daily} == {TODAY - timedelta(days=d) for d in range(3)}


def test_daily_value_z_and_kind():
    rows = expand(scenario("apple_watch"), today=TODAY, days=3, series_days=1)

    tonight = daily(rows, "rhr", TODAY)
    assert (tonight.value, tonight.baseline_median, tonight.kind) == (70, 60, "series")
    assert tonight.z == pytest.approx((70 - 60) / tonight.baseline_scale)
    assert daily(rows, "rhr", TODAY - timedelta(days=1)).value == 60  # other nights: the baseline
    assert daily(rows, "hrv_sdnn", TODAY).kind == "summary"


def test_hrv_goes_to_the_device_variant():
    assert daily(expand(scenario("apple_watch"), today=TODAY, days=1, series_days=0), "hrv_sdnn", TODAY).value == 40
    assert daily(expand(scenario("oura_ring"), today=TODAY, days=1, series_days=0), "hrv_rmssd", TODAY).value == 40


def test_a_missing_night_is_null_with_zero_coverage():
    rows = expand(scenario(nights={"2026-03-14": {"spo2": None}}), today=TODAY, days=1, series_days=1)

    missing = daily(rows, "spo2", TODAY)
    assert (missing.value, missing.coverage, missing.z) == (None, 0.0, None)
    assert buckets(rows, "spo2", "sleep", night=TODAY) == []


def test_sleep_buckets_carry_the_night_value():
    rows = expand(scenario("garmin"), today=TODAY, days=1, series_days=1)

    spo2 = buckets(rows, "spo2", "sleep", night=TODAY)
    assert len(spo2) == 8 * 12  # 23:00-07:00, every 5-minute bucket
    assert all(b.n == 5 for b in spo2)  # one reading a minute
    assert mean(b.mean for b in spo2) == pytest.approx(93, abs=0.3)
    assert min(b.mean for b in buckets(rows, "hr", "sleep", night=TODAY)) == pytest.approx(70, abs=1)


def test_sparse_series_leave_empty_buckets():
    rows = expand(scenario("apple_watch"), today=TODAY, days=1, series_days=1)

    spo2 = buckets(rows, "spo2", "sleep", night=TODAY)
    assert len(spo2) == 8 * 2  # Apple: about every 30 minutes during sleep; the buckets between stay empty
    assert all(b.n == 1 for b in spo2)


def test_low_coverage_drops_buckets():
    full = expand(scenario("garmin"), today=TODAY, days=1, series_days=1)
    loose = expand(scenario("garmin", coverage={"2026-03-14": {"spo2": 0.25}}), today=TODAY, days=1, series_days=1)

    assert len(buckets(loose, "spo2", "sleep", night=TODAY)) == len(buckets(full, "spo2", "sleep", night=TODAY)) // 4
    assert daily(loose, "spo2", TODAY).coverage == 0.25


def test_exercise_episode_and_dense_buckets():
    rows = expand(
        scenario("apple_watch", exercise=[{"day": "2026-03-14", "start": "18:00", "minutes": 30}]),
        today=TODAY,
        days=1,
        series_days=1,
    )

    workout = next(e for e in rows.episodes if e.kind == "exercise")
    assert workout.start_at == datetime(2026, 3, 14, 18, 0, tzinfo=BERLIN).astimezone(UTC)
    hr = buckets(rows, "hr", "exercise")
    assert len(hr) == 6 and all(b.n == 60 for b in hr)  # every 5 seconds
    assert min(b.mean for b in hr) > daily(rows, "rhr", TODAY).value + 30


def test_steps_add_up_to_the_day():
    rows = expand(scenario("garmin"), today=TODAY, days=1, series_days=1)

    assert sum(b.mean for b in buckets(rows, "steps")) == pytest.approx(3000)


def test_buckets_are_utc_and_aligned():
    rows = expand(scenario("garmin"), today=TODAY, days=1, series_days=1)

    assert all(b.bucket_start.tzinfo == UTC and b.bucket_start.timestamp() % 300 == 0 for b in rows.series)
    assert all(0 < b.covered_s <= 300 for b in rows.series)


def test_summary_only_device_has_no_series():
    rows = expand(scenario("whoop"), today=TODAY, days=2, series_days=2)

    assert rows.series == []
    assert {r.kind for r in rows.daily} == {"summary"}


def test_offers_describe_the_device():
    rows = expand(scenario("apple_watch"), today=TODAY, days=1, series_days=1)

    offers = {(o.name, o.kind, o.context): o.median_interval_s for o in rows.offers}
    assert offers[("hr", "series", "exercise")] == 5
    assert offers[("skin_temp_delta", "summary", "sleep")] is None
    assert rows.source.device_class == "watch"


def test_patient_row():
    rows = expand(scenario(), today=TODAY, days=2, series_days=1)

    assert rows.patient.last_complete_night == TODAY
    assert rows.patient.timezone == "Europe/Berlin"


def test_only_the_last_series_days_get_buckets():
    rows = expand(scenario("garmin"), today=TODAY, days=5, series_days=2)

    first = min(b.bucket_start for b in rows.series).astimezone(BERLIN)
    assert first.date() == TODAY - timedelta(days=2)  # the evening before the first of the two nights


def test_expansion_is_deterministic():
    assert expand(scenario("garmin"), today=TODAY, days=3, series_days=2) == expand(
        scenario("garmin"), today=TODAY, days=3, series_days=2
    )
