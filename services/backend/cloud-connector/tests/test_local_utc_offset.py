"""Readings keep the local UTC offset the provider sent. Unknown stays unknown."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import InstantaneousMeasurement
from app.providers.base import parse_utc_offset
from app.providers.garmin import GarminProvider
from app.providers.google_health import GoogleHealthProvider
from app.providers.polar import PolarProvider
from app.providers.whoop import WhoopProvider

UTC_START = datetime(2026, 7, 3, 8, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "value, expected",
    [
        (7200, timedelta(hours=2)),
        ("7200s", timedelta(hours=2)),
        ("-05:00", timedelta(hours=-5)),
        ("-03:30", timedelta(hours=-3, minutes=-30)),
        (0, timedelta(0)),
        (None, None),
        ("Europe/Berlin", None),
        (True, None),
    ],
)
def test_parse_utc_offset(value, expected):
    assert parse_utc_offset(value) == expected


def reading(timestamp):
    return InstantaneousMeasurement(type="HEART_RATE", value=60, unit="/min", timestamp=timestamp)


def test_offset_in_the_timestamp_is_kept_and_utc_stays_unknown():
    assert reading("2026-07-03T10:00:00+02:00").localUtcOffset == "+02:00"
    assert reading("2026-07-03T05:30:00-02:30").localUtcOffset == "-02:30"
    assert reading("2026-07-03T08:00:00Z").localUtcOffset is None
    assert reading("2026-07-03T08:00:00Z").model_dump(mode="json")["timestamp"] == "2026-07-03T08:00:00Z"


def test_garmin_offsets_belong_to_their_own_item():
    start = int(UTC_START.timestamp())
    results = GarminProvider()._parse_stress(
        [
            {"startTimeInSeconds": start, "startTimeOffsetInSeconds": 7200, "timeOffsetStressLevelValues": {"0": 30}},
            {"startTimeInSeconds": start, "timeOffsetStressLevelValues": {"0": 31}},
            {"startTimeInSeconds": start, "startTimeOffsetInSeconds": 0, "timeOffsetStressLevelValues": {"0": 32}},
        ]
    )
    assert [r.localUtcOffset for r in results] == ["+02:00", None, "+00:00"]
    assert all(r.timestamp == UTC_START for r in results)


def test_google_health_offsets_for_samples_intervals_and_stages():
    provider = GoogleHealthProvider()
    inst, _, _ = provider._parse_heart_rate_points(
        [{"heartRate": {"sampleTime": {"physicalTime": "2026-07-03T08:00:00Z", "utcOffset": "7200s"}, "beatsPerMinute": "61"}}]
    )
    assert inst[0].localUtcOffset == "+02:00"
    night = {"startTime": "2026-10-24T22:00:00Z", "startUtcOffset": "7200s", "endTime": "2026-10-25T05:00:00Z"}
    stage = {
        "type": "DEEP",
        "startTime": "2026-10-25T02:00:00Z",
        "startUtcOffset": "3600s",
        "endTime": "2026-10-25T03:00:00Z",
    }
    _, _, dur = provider._parse_sleep_points([{"sleep": {"interval": night, "stages": [stage]}}])
    # The clocks change during this night, so the stage has another offset than the session.
    assert {d.type: d.localUtcOffset for d in dur} == {"SLEEP": "+02:00", "SLEEP_DEEP": "+01:00"}


def test_whoop_offset():
    record = {"start": "2026-07-03T08:00:00Z", "end": "2026-07-03T09:00:00Z", "timezone_offset": "-05:00"}
    _, _, dur = WhoopProvider()._parse_workouts({"records": [record]})
    assert dur[0].localUtcOffset == "-05:00"


def test_polar_uses_the_exercise_offset_before_the_device_zone():
    provider = PolarProvider()
    provider.set_device_timezone("Europe/Berlin")
    bundle = {
        "exercises": [
            {"id": "e", "start_time": "2026-07-03T10:00:00", "start_time_utc_offset": -240, "duration": "PT10M"}
        ],
        "continuous_heart_rate": {
            "date": "2026-07-03",
            "heart_rate_samples": [{"heart_rate": 60, "sample_time": "10:00:00"}],
        },
    }
    measurements = provider._payload("p", bundle, UTC_START, UTC_START).measurements
    assert measurements.duration[0].localUtcOffset == "-04:00"
    assert measurements.instantaneous[0].localUtcOffset == "+02:00"
