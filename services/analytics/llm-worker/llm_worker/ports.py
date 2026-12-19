"""What one side needs from the other, as interfaces. Each has an in-memory fake (testing/fakes.py) and contract tests
(testing/contracts.py) that the real implementation must also pass.

    RuleSource     the worker reads watch rules; the scheduler stores them (scheduler schema)
    PatientLookup  the chat checks that a patient has data, and up to which night (vitals schema)
    VitalsReader   everything else reads the gold serving data through this; only vitals/pg.py knows the tables
"""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from .scheduler.rule import RuleSpec
from .vitals.model import DailyValue, Episode, PatientVitals, SeriesPoint

RuleStatus = Literal["draft", "active", "paused", "archived"]


class RuleState(BaseModel):
    """The mutable part of a rule, as it is now."""

    model_config = ConfigDict(frozen=True)

    rule_id: int
    status: RuleStatus
    current_version: int
    muted_until: datetime | None = None


@runtime_checkable
class RuleSource(Protocol):
    def rule(self, rule_id: int) -> RuleState | None: ...

    def version(self, rule_id: int, version: int) -> RuleSpec | None: ...

    def cohort_patients(self, cohort_id: int) -> list[str]: ...


@runtime_checkable
class PatientLookup(Protocol):
    def last_night(self, patient_id: str) -> date | None:
        """The latest night with data for the patient; None if there is none (or the patient is unknown)."""
        ...


@runtime_checkable
class VitalsReader(Protocol):
    """Read-only access to the gold serving data. Ranges of days are inclusive; ranges of time are [start, end)."""

    def patient_ids(self) -> list[str]:
        """Every patient with serving data, sorted."""
        ...

    def patient(self, patient_id: str) -> PatientVitals | None:
        """Timezone, last complete night and devices (with what they offer); None if unknown."""
        ...

    def daily(
        self, patient_ids: Sequence[str], start: date, end: date, metrics: Sequence[str] | None = None
    ) -> list[DailyValue]:
        """Daily values, ordered by patient, metric and day. A day the device offers but did not deliver is a row
        with value None; a metric no device of the patient offers has no rows."""
        ...

    def series(
        self, patient_id: str, start_at: datetime, end_at: datetime, signals: Sequence[str] | None = None
    ) -> list[SeriesPoint]:
        """5-minute buckets that start in the range, ordered by signal and time."""
        ...

    def episodes(
        self, patient_id: str, start_at: datetime, end_at: datetime, kinds: Sequence[str] | None = None
    ) -> list[Episode]:
        """Sleep and exercise episodes that overlap the range, ordered by start."""
        ...
