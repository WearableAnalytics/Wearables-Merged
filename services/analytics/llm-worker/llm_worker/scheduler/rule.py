"""A watch rule: which patients a clinician watches, what is expected of them each shift, and when to look.

Only `expect` (structured conditions, evaluated in SQL) can lead to a notification.

    python -m llm_worker.scheduler.rule     # rewrites rule.schema.json from this model
"""

import json
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..signals import Signal
from ..vitals.catalog import catalog

SCHEMA_PATH = Path(__file__).with_name("rule.schema.json")
MAX_CONDITIONS = 5
MAX_NIGHTS = 14

ShiftTime = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WatchCondition(_Strict):
    """`signal` compared by `op` with its z against the personal baseline, or with an absolute value."""

    signal: Signal
    op: Literal[">=", "<="]
    z: float | None = Field(default=None, ge=-10, le=10)
    value: float | None = None
    persistence_nights: int = Field(default=1, ge=1, le=MAX_NIGHTS)  # consecutive nights inside the window

    @model_validator(mode="after")
    def _one_threshold(self) -> "WatchCondition":
        if (self.z is None) == (self.value is None):
            raise ValueError("a condition needs exactly one of z and value")
        return self


class Expect(_Strict):
    match: Literal["any", "all"] = "any"
    conditions: list[WatchCondition] = Field(min_length=1, max_length=MAX_CONDITIONS)
    min_coverage: float = Field(default=0.6, ge=0, le=1)  # below this a night counts as missing: no_data, not fine


class Outputs(_Strict):
    report: bool = True
    chart: bool = True
    notify: bool = True


class Schedule(_Strict):
    timezone: str
    shifts: list[ShiftTime] = Field(min_length=1)
    lead_minutes: int = Field(default=30, ge=0, le=180)  # the report is ready this long before the shift starts

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, name: str) -> str:
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown timezone {name!r}") from None
        return name

    @field_validator("shifts")
    @classmethod
    def _sorted_unique(cls, shifts: list[str]) -> list[str]:
        return sorted(set(shifts))


class RuleSpec(_Strict):
    kind: Literal["watch_rule"]
    schema_version: Literal[1]
    name: str = Field(min_length=1, max_length=200)
    cohort_id: int = Field(ge=1)
    window_nights: int = Field(default=3, ge=1, le=MAX_NIGHTS)
    metrics: list[Signal] = Field(min_length=1)
    expect: Expect | None = None
    outputs: Outputs = Field(default_factory=Outputs)
    schedule: Schedule
    cooldown_hours: int = Field(default=12, ge=0, le=168)

    @model_validator(mode="before")
    @classmethod
    def _no_notification_without_expectations(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("expect") is None:
            outputs = data.get("outputs") or {}
            if isinstance(outputs, dict):
                data = data | {"outputs": outputs | {"notify": False}}
        return data

    @model_validator(mode="after")
    def _persistence_fits_the_window(self) -> "RuleSpec":
        for c in self.expect.conditions if self.expect else []:
            if c.persistence_nights > self.window_nights:
                raise ValueError(
                    f"persistence_nights ({c.persistence_nights}) of {c.signal} is longer than "
                    f"window_nights ({self.window_nights})"
                )
        return self


def write_schema() -> None:
    SCHEMA_PATH.write_text(json.dumps(RuleSpec.model_json_schema(), indent=2) + "\n", encoding="utf-8")


SIGNAL_NAMES = {name: spec.label for name, spec in catalog().metrics.items()}


def describe_condition(c: WatchCondition) -> str:
    """One condition in words, for the clinician (the execution plan) and the model (the explanation)."""
    name = SIGNAL_NAMES.get(c.signal, c.signal)
    nights = f"on {c.persistence_nights} consecutive night{'s' if c.persistence_nights > 1 else ''}"
    if c.z is not None:
        if (c.op == ">=" and c.z > 0) or (c.op == "<=" and c.z < 0):
            side = "above" if c.z > 0 else "below"
            return f"{name} at least {abs(c.z):g} SD {side} the patient's own baseline {nights}"
        return f"{name} z {c.op} {c.z:+g} against the patient's own baseline {nights}"
    return f"{name} {'at least' if c.op == '>=' else 'at most'} {c.value:g} {nights}"


if __name__ == "__main__":
    write_schema()
