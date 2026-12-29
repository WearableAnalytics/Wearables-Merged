"""A mock scenario: one patient, the device they wear, their baseline and the days that differ from it.

Numbers are written by hand so that each scenario tests one behaviour; `expand` turns them into serving rows. A mock
patient's id is a UUID, like a real one (db_lord `patients.id`); the P-0xx `label` is only the name the UI shows.

    name: progressive_flu
    summary: ...
    patient: {id: 00000000-..., label: P-010, birth_year: 1954, sex: F}   # timezone: Europe/Berlin by default
    device: apple_watch                                                   # mock/devices.py
    baseline: {rhr: 62, hrv: 32, resp_rate: 15, spo2: 96, skin_temp_delta: 0.0, steps: 5500}
    nights:   {2026-03-13: {rhr: 77, spo2: 94, steps: 1500}}               # null = no usable data that day
    coverage: {2026-03-13: {spo2: 0.3}}                                   # share of the expected readings
    exercise: [{day: 2026-03-12, start: "18:00", minutes: 40}]
    context:  [{id: 101, kind: note, ts: 2026-03-13T21:00, text: ...}]

`hrv` is written once and lands on the metric the device reports (SDNN on Apple, RMSSD elsewhere).
"""

from datetime import date, datetime, time, timedelta
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..vitals.catalog import catalog
from .devices import DEVICES

# Steady values for the activity metrics a scenario does not write: any device that records steps or heart rate
# delivers them, and a hand-written scenario is about the metrics it names (a typical adult, not a finding).
DEFAULT_BASELINE = {
    "active_hours": 4.0,
    "sedentary_wake_hours": 9.0,
    "night_steps": 50.0,
    "acrophase_hour": 14.0,
    "iv_steps": 0.6,
    "awake_hr": 75.0,
}


def scenario_keys() -> set[str]:
    """Metric names a scenario may use: the catalog metrics, with both HRV variants written as `hrv`."""
    return (set(catalog().metrics) - {"hrv_sdnn", "hrv_rmssd"}) | {"hrv"}


def _check_keys(values: dict[str, object]) -> dict[str, object]:
    unknown = set(values) - scenario_keys()
    if unknown:
        raise ValueError(f"unknown metrics {sorted(unknown)}; known: {sorted(scenario_keys())}")
    return values


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Patient(_Strict):
    id: str
    label: str
    birth_year: int = Field(ge=1900, le=2030)
    sex: Literal["F", "M"]
    timezone: str = "Europe/Berlin"

    @field_validator("id")
    @classmethod
    def _uuid(cls, value: str) -> str:
        return str(UUID(value))

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, name: str) -> str:
        ZoneInfo(name)
        return name


class Exercise(_Strict):
    day: date
    start: time
    minutes: int = Field(ge=5, le=600)


class ContextEntry(_Strict):
    id: int
    kind: Literal["condition", "medication", "encounter", "note"]
    ts: datetime | None = None
    text: str


class Scenario(_Strict):
    name: str
    summary: str
    patient: Patient
    device: str  # a key of mock/devices.py DEVICES
    baseline: dict[str, float]
    nights: dict[date, dict[str, float | None]] = Field(default_factory=dict)
    coverage: dict[date, dict[str, float]] = Field(default_factory=dict)
    exercise: list[Exercise] = Field(default_factory=list)
    context: list[ContextEntry] = Field(default_factory=list)

    @field_validator("device")
    @classmethod
    def _known_device(cls, key: str) -> str:
        if key not in DEVICES:
            raise ValueError(f"unknown device {key!r}; known: {sorted(DEVICES)}")
        return key

    @field_validator("baseline")
    @classmethod
    def _baseline_keys(cls, values: dict[str, float]) -> dict[str, float]:
        return {**DEFAULT_BASELINE, **_check_keys(values)}

    @field_validator("nights", "coverage")
    @classmethod
    def _day_keys(cls, days: dict[date, dict]) -> dict[date, dict]:
        for values in days.values():
            _check_keys(values)
        return days

    @field_validator("context", mode="before")
    @classmethod
    def _empty_context(cls, value: object) -> object:
        return value or []

    def metric_key(self, metric: str) -> str:
        """The scenario key a catalog metric is written under."""
        return "hrv" if metric in ("hrv_sdnn", "hrv_rmssd") else metric

    def value(self, metric: str, day: date) -> float | None:
        key = self.metric_key(metric)
        if key in self.nights.get(day, {}):
            return self.nights[day][key]
        return self.baseline.get(key)

    def coverage_of(self, metric: str, day: date) -> float:
        return self.coverage.get(day, {}).get(self.metric_key(metric), 1.0)

    @property
    def profile(self):
        return DEVICES[self.device]


def load_dir(directory: Path) -> list[Scenario]:
    return [Scenario.model_validate(yaml.safe_load(p.read_text())) for p in sorted(directory.glob("*.yaml"))]


@cache
def bundled() -> tuple[Scenario, ...]:
    root = files(__package__).joinpath("scenarios")
    return tuple(
        Scenario.model_validate(yaml.safe_load(f.read_text()))
        for f in sorted(root.iterdir(), key=lambda f: f.name)
        if f.name.endswith(".yaml")
    )


def latest_night(scenarios) -> date:
    """The last day any scenario writes about; the mock data ends there ("today" for questions about last week)."""
    return max(day for s in scenarios for day in s.nights)


def shifted(scenarios, end_night: date) -> tuple[Scenario, ...]:
    """The scenarios with every date moved by the same number of days, so that the data ends on `end_night` (e.g.
    yesterday, for a local stack whose shift reviews should see fresh nights)."""
    delta = end_night - latest_night(scenarios)
    if not delta:
        return tuple(scenarios)
    return tuple(_shift(s, delta) for s in scenarios)


def _shift(s: Scenario, delta: timedelta) -> Scenario:
    return s.model_copy(
        update={
            "nights": {d + delta: v for d, v in s.nights.items()},
            "coverage": {d + delta: v for d, v in s.coverage.items()},
            "exercise": [e.model_copy(update={"day": e.day + delta}) for e in s.exercise],
            "context": [c.model_copy(update={"ts": c.ts + delta if c.ts else None}) for c in s.context],
        }
    )
