"""Mock device profiles: what a kind of wearable delivers, and how often, by context.

Intervals are typical values from vendor documentation and integrator notes (Apple Watch via HealthKit, Garmin Health
API, Polar AccessLink, Google Health API, Oura Cloud API, WHOOP API); real devices vary with settings, battery and
movement. A `series` offer records
readings of a series signal every `interval_s` seconds in a context; a `summary` offer delivers one vendor-computed
value of a metric per night or day, with no readings behind it.
"""

from dataclasses import dataclass
from typing import Literal

from ..vitals.catalog import catalog
from ..vitals.model import Kind, Offer, metric_kind

DeviceClass = Literal["watch", "ring", "band", "strap", "phone"]


@dataclass(frozen=True)
class Device:
    key: str
    platform: str
    device_class: DeviceClass
    label: str
    offers: tuple[Offer, ...]

    def interval(self, signal: str, context: str) -> int | None:
        """Seconds between readings of a series signal in a context; None = not recorded then."""
        for wanted in (context, "any"):
            for o in self.offers:
                if o.kind == "series" and o.name == signal and o.context == wanted:
                    return o.interval_s
        return None

    def series_signals(self) -> set[str]:
        return {o.name for o in self.offers if o.kind == "series"}

    def metric_kind(self, metric: str) -> Kind | None:
        """How the device provides a daily metric: from its own readings, as a vendor summary, or not at all."""
        return metric_kind(self.offers, metric)

    def metrics(self) -> list[str]:
        return [m for m in catalog().metrics if self.metric_kind(m) is not None]

    @property
    def hrv_metric(self) -> str:
        return "hrv_sdnn" if self.metric_kind("hrv_sdnn") else "hrv_rmssd"


def _series(name: str, context: str, interval_s: int) -> Offer:
    return Offer(name=name, kind="series", context=context, interval_s=interval_s)


def _summary(name: str, context: str = "sleep") -> Offer:
    return Offer(name=name, kind="summary", context=context)


DEVICES: dict[str, Device] = {
    d.key: d
    for d in (
        Device(
            "apple_watch",
            "apple_health",
            "watch",
            "Apple Watch",
            (
                _series("hr", "sleep", 300),  # background readings, about every 5 minutes
                _series("hr", "rest", 300),
                _series("hr", "exercise", 5),  # continuous in a workout
                _series("spo2", "sleep", 1800),  # background, interval not published
                _series("spo2", "rest", 3600),
                _series("resp_rate", "sleep", 900),
                _series("steps", "any", 600),
                _summary("hrv_sdnn"),  # SDNN every few hours, reported per night here
                _summary("skin_temp_delta"),
            ),
        ),
        Device(
            "garmin",
            "garmin_connect",
            "watch",
            "Garmin watch",
            (
                _series("hr", "any", 15),
                _series("spo2", "sleep", 60),  # Pulse Ox sleep mode: up to every minute
                _series("spo2", "rest", 900),  # all-day mode: every 5-15 minutes
                _series("resp_rate", "any", 60),
                _series("hrv_rmssd", "sleep", 300),
                _series("steps", "any", 900),  # 15-minute epochs
            ),
        ),
        Device(
            "polar",
            "polar_flow",
            "watch",
            "Polar watch",
            (
                _series("hr", "sleep", 300),  # continuous HR: 5-minute samples
                _series("hr", "rest", 300),
                _series("hr", "exercise", 1),  # training sessions: a separate data set, per second
                _summary("hrv_rmssd"),  # Nightly Recharge
                _summary("resp_rate"),
                _summary("steps", "any"),  # daily activity
            ),
        ),
        Device(
            "google_health",
            "google_health",
            "watch",
            "Fitbit / Pixel Watch",
            (
                _series("hr", "sleep", 60),
                _series("hr", "rest", 60),
                _series("hr", "exercise", 5),
                _series("spo2", "sleep", 60),  # validated minute readings; motion-flagged ones are dropped
                _series("steps", "any", 60),
                _summary("resp_rate"),  # one value per main sleep
                _summary("hrv_rmssd"),
                _summary("skin_temp_delta"),
            ),
        ),
        Device(
            "oura_ring",
            "oura",
            "ring",
            "Oura Ring",
            (
                _series("hr", "sleep", 300),
                _series("hr", "rest", 300),
                _series("hr", "exercise", 60),
                _series("hrv_rmssd", "sleep", 300),
                _summary("spo2"),  # nightly average only
                _summary("resp_rate"),
                _summary("skin_temp_delta"),
                _summary("steps", "any"),
            ),
        ),
        Device(
            "whoop",
            "whoop",
            "band",
            "WHOOP band",
            tuple(_summary(m) for m in ("rhr", "hrv_rmssd", "resp_rate", "spo2", "skin_temp_delta")),  # no series
        ),
    )
}
