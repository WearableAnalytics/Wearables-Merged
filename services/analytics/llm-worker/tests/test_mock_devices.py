"""Mock device profiles: what each kind of wearable delivers and how often, per context (sleep, rest, exercise)."""

import pytest

from llm_worker.mock.devices import DEVICES


def test_profiles():
    assert set(DEVICES) == {"apple_watch", "garmin", "polar", "google_health", "oura_ring", "whoop"}


@pytest.mark.parametrize(
    ("device", "signal", "context", "interval"),
    [
        ("apple_watch", "hr", "sleep", 300),
        ("apple_watch", "hr", "exercise", 5),
        ("garmin", "spo2", "sleep", 60),
        ("garmin", "hr", "rest", 15),
        ("oura_ring", "hr", "sleep", 300),
        ("polar", "hr", "rest", 300),
        ("polar", "hr", "exercise", 1),  # training sessions, a separate data set
        ("google_health", "spo2", "sleep", 60),
        ("google_health", "hr", "exercise", 5),
    ],
)
def test_series_interval_depends_on_the_context(device, signal, context, interval):
    assert DEVICES[device].interval(signal, context) == interval


def test_no_interval_for_a_series_the_device_does_not_record():
    assert DEVICES["oura_ring"].interval("spo2", "sleep") is None
    assert DEVICES["whoop"].interval("hr", "sleep") is None


@pytest.mark.parametrize(
    ("device", "metric", "kind"),
    [
        ("apple_watch", "rhr", "series"),
        ("apple_watch", "hrv_sdnn", "summary"),
        ("garmin", "spo2", "series"),
        ("oura_ring", "spo2", "summary"),
        ("whoop", "rhr", "summary"),
        ("polar", "hrv_rmssd", "summary"),  # Nightly Recharge
        ("google_health", "resp_rate", "summary"),
        ("google_health", "spo2", "series"),
    ],
)
def test_metric_kind(device, metric, kind):
    assert DEVICES[device].metric_kind(metric) == kind


@pytest.mark.parametrize(
    ("device", "metric"),
    [
        ("apple_watch", "hrv_rmssd"),  # Apple reports SDNN
        ("garmin", "hrv_sdnn"),
        ("garmin", "skin_temp_delta"),
        ("whoop", "steps"),
        ("polar", "spo2"),
    ],
)
def test_metrics_a_device_does_not_deliver(device, metric):
    assert DEVICES[device].metric_kind(metric) is None


def test_hrv_is_sdnn_on_apple_and_rmssd_elsewhere():
    assert DEVICES["apple_watch"].hrv_metric == "hrv_sdnn"
    assert {DEVICES[d].hrv_metric for d in DEVICES if d != "apple_watch"} == {"hrv_rmssd"}


def test_whoop_has_no_series():
    assert DEVICES["whoop"].series_signals() == set()
