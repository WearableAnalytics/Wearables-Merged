"""Expand a scenario into the serving rows its mock device would produce. Pure and deterministic.

- Daily values: the scenario numbers, for the metrics the device delivers (others are absent: not evaluable);
  z = (value - baseline) / the catalog's minimum spread.
- Episodes: the main sleep 23:00-07:00 local every night (dated by the wake-up day), and the scenario's exercise.
- 5-minute buckets for the last `series_days` days (23:00 the evening before to 23:00): every series signal the
  device records in the bucket's context, at the device's interval. Sleep buckets are shaped around that night's
  value (heart rate bottoms out at the resting HR, SpO2 averages the night value); a day's steps are spread over its
  waking buckets. Coverage below 1 drops buckets evenly; a missing value drops them all.

No physiology is simulated: the buckets only have the shape, cadence and gaps a real device would give.
"""

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..vitals.catalog import catalog
from .scenario import Scenario

BUCKET = timedelta(minutes=5)
SLEEP_START, SLEEP_END = time(23, 0), time(7, 0)
BASELINE_NIGHTS = 28
# series signal -> the metric whose value and coverage shape its sleep buckets
_NIGHT_METRIC = {"hr": "rhr", "spo2": "spo2", "resp_rate": "resp_rate", "hrv_rmssd": "hrv_rmssd"}


@dataclass(frozen=True)
class PatientRow:
    patient_id: str
    timezone: str
    last_complete_night: date
    last_data_at: datetime


@dataclass(frozen=True)
class SourceRow:
    patient_id: str
    source_key: str
    platform: str
    device_class: str
    label: str
    first_seen: date
    last_seen: date


@dataclass(frozen=True)
class OfferRow:
    patient_id: str
    source_key: str
    name: str
    kind: str
    context: str
    median_interval_s: int | None


@dataclass(frozen=True)
class Episode:
    patient_id: str
    kind: str
    start_at: datetime
    end_at: datetime
    source_key: str
    inferred: bool = False


@dataclass(frozen=True)
class Bucket:
    patient_id: str
    signal: str
    bucket_start: datetime
    mean: float
    min: float
    max: float
    n: int
    covered_s: int
    context: str
    source_key: str


@dataclass(frozen=True)
class DailyValue:
    patient_id: str
    metric: str
    day: date
    value: float | None
    n: int | None
    coverage: float
    kind: str
    source_key: str
    baseline_median: float | None
    baseline_scale: float
    baseline_n: int
    z: float | None


@dataclass(frozen=True)
class Rows:
    patient: PatientRow
    source: SourceRow
    offers: tuple[OfferRow, ...]
    episodes: tuple[Episode, ...]
    series: list[Bucket]
    daily: list[DailyValue]


def expand(s: Scenario, today: date, days: int, series_days: int) -> Rows:
    device, pid, tz = s.profile, s.patient.id, ZoneInfo(s.patient.timezone)
    source_key = f"mock:{device.key}"
    all_days = [today - timedelta(days=d) for d in range(days - 1, -1, -1)]

    def at(day: date, t: time) -> datetime:
        return datetime.combine(day, t, tzinfo=tz).astimezone(UTC)

    sleeps = [
        Episode(pid, "sleep", at(d - timedelta(days=1), SLEEP_START), at(d, SLEEP_END), source_key) for d in all_days
    ]
    workouts = [
        Episode(pid, "exercise", at(e.day, e.start), at(e.day, e.start) + timedelta(minutes=e.minutes), source_key)
        for e in s.exercise
        if all_days[0] <= e.day <= today
    ]

    return Rows(
        patient=PatientRow(pid, s.patient.timezone, today, at(today, SLEEP_END)),
        source=SourceRow(pid, source_key, device.platform, device.device_class, device.label, all_days[0], today),
        offers=tuple(OfferRow(pid, source_key, o.name, o.kind, o.context, o.interval_s) for o in device.offers),
        episodes=tuple(sleeps + workouts),
        series=[
            b
            for d in all_days[len(all_days) - min(series_days, days) :]
            for b in _day_buckets(s, d, at, sleeps, workouts, source_key)
        ],
        daily=[_daily(s, m, d, source_key) for d in all_days for m in device.metrics()],
    )


def _daily(s: Scenario, metric: str, day: date, source_key: str) -> DailyValue:
    spec, device = catalog().metrics[metric], s.profile
    kind = device.metric_kind(metric)
    value, median = s.value(metric, day), s.baseline.get(s.metric_key(metric))
    coverage = s.coverage_of(metric, day) if value is not None else 0.0
    n = None
    if kind == "series" and spec.source_series:
        context = "sleep" if spec.period == "night" else "rest"
        hours = 8 if spec.period == "night" else 16
        n = round(hours * 3600 / device.interval(spec.source_series, context) * coverage)
    z = None if value is None or median is None else (value - median) / spec.min_scale
    return DailyValue(
        s.patient.id, metric, day, value, n, coverage, kind, source_key, median, spec.min_scale, BASELINE_NIGHTS, z
    )


def _day_buckets(s, day, at, sleeps, workouts, source_key):
    """Buckets from 23:00 the evening before `day` to 23:00 on `day`."""
    device = s.profile
    sleep = next(e for e in sleeps if e.end_at == at(day, SLEEP_END))
    start, end = at(day - timedelta(days=1), SLEEP_START), at(day, SLEEP_START)
    emitted: dict[tuple[str, str], int] = {}  # (signal, segment) -> buckets emitted so far, for the coverage drop

    waking = {}  # steps: the waking buckets of the day that will carry readings
    t = start
    while t < end:
        context = _context(t, sleep, workouts)
        for signal in sorted(device.series_signals()):
            interval = device.interval(signal, context)
            if interval is None or not _reads_in(t, interval):
                continue
            night = context == "sleep"
            metric = _NIGHT_METRIC.get(signal) if night else ("steps" if signal == "steps" else None)
            if signal == "steps" and night:
                continue
            value = s.value(metric, day) if metric else None
            if metric and value is None:
                continue
            coverage = s.coverage_of(metric, day) if metric else 1.0
            k = emitted.get((signal, context), 0)
            emitted[(signal, context)] = k + 1
            if math.floor((k + 1) * coverage) == math.floor(k * coverage):
                continue
            if signal == "steps":
                waking.setdefault(t, interval)
                continue
            phase = (t - sleep.start_at) / BUCKET
            yield _bucket(s, signal, t, context, interval, phase, day, source_key)
        t += BUCKET

    total = s.value("steps", day)
    if waking and total is not None:
        share = total / len(waking)
        for t, interval in waking.items():
            n, covered = _count(interval)
            context = _context(t, sleep, workouts)
            yield Bucket(s.patient.id, "steps", t, share, share, share, n, covered, context, source_key)


def _context(t: datetime, sleep: Episode, workouts: list[Episode]) -> str:
    if any(w.start_at <= t < w.end_at for w in workouts):
        return "exercise"
    return "sleep" if sleep.start_at <= t < sleep.end_at else "rest"


def _reads_in(t: datetime, interval: int) -> bool:
    """A device reading every `interval` seconds has a reading in this bucket (sparse series skip buckets)."""
    step = max(interval // 300, 1)
    return int(t.timestamp()) // 300 % step == 0


def _count(interval: int) -> tuple[int, int]:
    n = max(300 // interval, 1)
    return n, min(300, n * interval)


def _bucket(s, signal, t, context, interval, phase, day, source_key) -> Bucket:
    wave = math.sin(2 * math.pi * phase / 48)
    rhr = s.value("rhr", day) or s.baseline.get("rhr", 60)
    if signal == "hr":
        mean = {"sleep": rhr + 3 + 3 * wave, "rest": rhr + 18 + 4 * wave, "exercise": rhr + 65 + 5 * wave}[context]
        spread = 2.0
    elif signal == "spo2":
        night = s.value("spo2", day) if context == "sleep" else s.baseline.get("spo2", 96)
        mean = min(100.0, night + (0.8 * wave if context == "sleep" else 1.0))
        spread = 0.5
    elif signal == "resp_rate":
        v = s.value("resp_rate", day) if context == "sleep" else s.baseline.get("resp_rate", 15)
        mean = v + {"sleep": 0.5 * wave, "rest": 2.0, "exercise": 10.0}[context]
        spread = 1.0
    else:  # hrv_rmssd, sleep only
        v = s.value("hrv_rmssd", day)
        mean = v * (1 + 0.15 * wave)
        spread = 5.0
    n, covered = _count(interval)
    low, high = mean - spread, mean + spread
    if signal == "spo2":
        high = min(100.0, high)
    return Bucket(
        s.patient.id, signal, t, round(mean, 3), round(low, 3), round(high, 3), n, covered, context, source_key
    )
