"""The result of a task as stored in `tasks.task_runs.result` and shown by the pages (the APIs return it as `output`).

Measurements and model text are kept apart: values, z, coverage and sources are structured fields taken from the
serving data; model text is only in `summary`, and cites evidence ids that are listed in `evidence`.

Four verdicts, the same everywhere:
    deviates       the expectation is met (a rule) or the value is far from the patient's baseline (a day)
    as_expected    every value needed was there, and none deviates
    no_data        a device of the patient offers the metric, but the value is missing or its coverage too low
    not_evaluable  no device of the patient offers the metric; never notifies
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..vitals.model import Kind

Verdict = Literal["deviates", "as_expected", "no_data", "not_evaluable"]
VERDICTS: tuple[Verdict, ...] = ("deviates", "no_data", "not_evaluable", "as_expected")  # order of urgency


class _Output(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceRef(_Output):
    source_key: str
    label: str  # e.g. "Apple Watch"
    platform: str


class DayCell(_Output):
    """One metric on one day, as stored in the serving data. `value` None = offered but nothing usable."""

    day: date
    value: float | None
    z: float | None
    baseline: float | None = None
    coverage: float
    verdict: Verdict | None = None  # patient_explain: the day against the baseline
    evidence_id: str | None = None  # patient_explain: the id the summary may cite


class MetricWindow(_Output):
    """One metric over the window. `kind` None = not evaluable for this patient (and `days` is empty)."""

    metric: str
    label: str
    unit: str
    kind: Kind | None  # series: computed from the device's own readings; summary: the vendor's value
    source_key: str | None
    caveat: str | None = None
    days: list[DayCell] = Field(default_factory=list)


class Reason(_Output):
    """A condition of the rule that holds, with the days that met it."""

    signal: str
    op: str
    z: float | None
    value: float | None
    persistence_nights: int
    days: list[date]
    values: list[float | None]
    zs: list[float | None]
    text: str


class ReviewedPatient(_Output):
    patient_id: str
    verdict: Verdict | None  # None: the rule has no expectations (report only)
    reasons: list[Reason] = Field(default_factory=list)
    missing: dict[str, list[date]] = Field(default_factory=dict)  # metric -> days offered but missing
    not_evaluable: list[str] = Field(default_factory=list)
    note: str | None = None
    last_complete_night: date | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    metrics: list[MetricWindow] = Field(default_factory=list)
    notified: bool = False
    not_notified: str | None = None  # why a deviating patient was not notified: chat, muted, cooldown, ...


class ShiftReviewOutput(_Output):
    kind: Literal["shift_review"] = "shift_review"
    rule_id: int
    version: int
    rule_name: str
    timezone: str
    slot_at: datetime
    as_of: date  # the last night of the window
    data_as_of: date | None  # the latest complete night in the cohort's data
    stale: bool  # the night before the shift was not there yet
    nights: list[date]
    metrics: list[str]
    expectations: list[str]  # the rule's conditions in words
    match: Literal["any", "all"] | None
    counts: dict[Verdict, int]
    patients: list[ReviewedPatient]  # most urgent first


class Evidence(_Output):
    """A line the model was given, under the id it may cite."""

    id: str  # d<days ago>:<metric>, s<days ago>:<signal>, c:<entry id>
    kind: Literal["daily", "series", "context"]
    day: date | None
    text: str


class SeriesPoint(_Output):
    at: datetime
    mean: float
    min: float
    max: float


class Excerpt(_Output):
    """5-minute buckets of one signal over the main sleep of a deviating night (the model gets one line of it)."""

    evidence_id: str
    signal: str
    label: str
    unit: str
    day: date
    start_at: datetime
    end_at: datetime
    source_key: str
    points: list[SeriesPoint]


class Summary(_Output):
    """Model text. Everything it states must be in `evidence`; `invalid_cited_ids` are ids it made up."""

    text: str
    cited_ids: list[str]
    invalid_cited_ids: list[str] = Field(default_factory=list)
    model: str | None
    tier: Literal["light", "heavy"]
    operators: list[str]  # spec name@version
    fallback: bool = False  # the model gave nothing usable; the text lists the evidence instead


class PatientExplainOutput(_Output):
    kind: Literal["patient_explain"] = "patient_explain"
    patient_id: str
    start: date
    end: date
    timezone: str | None
    last_complete_night: date | None
    sources: list[SourceRef]
    days_with_data: int
    days: int
    counts: dict[Verdict, int]  # over every metric and day
    metrics: list[MetricWindow]
    excerpts: list[Excerpt]
    evidence: list[Evidence]
    summary: Summary | None  # None: the model was not asked (no data, or nothing differs)
    note: str | None = None  # why there is no summary, in the clinician's words
