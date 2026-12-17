"""What `VitalsReader` returns: the serving data as the worker and the APIs see it, independent of the tables.

The gold schema may change after research (new grains, other baselines); these models change only when the meaning
does, and then by adding fields.
"""

from collections.abc import Iterable
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .catalog import catalog

Kind = Literal["series", "summary"]
Context = Literal["sleep", "rest", "exercise"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Offer(_Frozen):
    """A device records a series signal (`interval_s` apart) or delivers a vendor summary of a metric."""

    name: str
    kind: Kind
    context: Literal["sleep", "rest", "exercise", "any"]
    interval_s: int | None = None


class Source(_Frozen):
    source_key: str
    platform: str
    device_class: Literal["watch", "ring", "band", "strap", "phone"]
    label: str
    first_seen: date
    last_seen: date
    offers: tuple[Offer, ...] = ()


class PatientVitals(_Frozen):
    patient_id: str
    timezone: str
    last_complete_night: date | None
    last_data_at: datetime | None
    sources: tuple[Source, ...] = ()

    def metric_kind(self, metric: str) -> Kind | None:
        """How the patient's devices provide a metric; None = not evaluable for this patient."""
        kinds = {metric_kind([o for s in self.sources for o in s.offers], metric)} - {None}
        return "series" if "series" in kinds else (kinds.pop() if kinds else None)


class DailyValue(_Frozen):
    """A metric for one day (night metrics: the main sleep, dated by the wake-up day). `value` None = offered but
    nothing usable that day."""

    patient_id: str
    metric: str
    day: date
    value: float | None
    unit: str
    n: int | None
    coverage: float
    kind: Kind
    source_key: str
    baseline_median: float | None
    baseline_scale: float | None
    baseline_n: int | None
    z: float | None
    batch_id: str


class SeriesPoint(_Frozen):
    """A 5-minute bucket; buckets without readings do not exist."""

    patient_id: str
    signal: str
    bucket_start: datetime
    mean: float
    min: float
    max: float
    n: int
    covered_s: int
    context: Context
    source_key: str


class Episode(_Frozen):
    patient_id: str
    kind: Literal["sleep", "exercise"]
    start_at: datetime
    end_at: datetime
    source_key: str
    inferred: bool = False


def metric_kind(offers: Iterable[Offer], metric: str) -> Kind | None:
    """A vendor summary of the metric, else the series it is computed from, recorded in the metric's period."""
    offers = list(offers)
    if any(o.kind == "summary" and o.name == metric for o in offers):
        return "summary"
    spec = catalog().metrics[metric]
    wanted = {"sleep", "any"} if spec.period == "night" else {"rest", "any"}
    if spec.source_series and any(
        o.kind == "series" and o.name == spec.source_series and o.context in wanted for o in offers
    ):
        return "series"
    return None
