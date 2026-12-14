"""Params of the templates, as stored with a task. They are resolved before the task is queued (concrete dates), so a
task reads the same data whenever it runs."""

from datetime import date
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

MAX_NIGHTS = 14


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PatientWindow(_Params):
    """One patient, the nights `start`..`end` (inclusive, at most 14). The range selects data; it is never put into a
    prompt."""

    patient_id: UUID  # db_lord patients.id; the only patient identifier
    start: date
    end: date

    @model_validator(mode="after")
    def _span(self) -> "PatientWindow":
        if self.start > self.end:
            raise ValueError(f"start {self.start} is after end {self.end}")
        if (self.end - self.start).days + 1 > MAX_NIGHTS:
            raise ValueError(f"a range covers at most {MAX_NIGHTS} nights")
        return self


class ShiftSlot(_Params):
    """One shift slot of one version of a watch rule."""

    rule_id: int = Field(ge=1)
    version: int = Field(ge=1)
    slot_at: AwareDatetime
