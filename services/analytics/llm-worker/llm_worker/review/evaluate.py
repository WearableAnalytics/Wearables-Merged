"""Is each patient of a cohort as expected? Exact and deterministic: these verdicts alone decide notifications.

The daily values come from `VitalsReader.daily` (cohort x window x a few metrics); the rule is applied here:

- a day counts for a condition only if its value (or z) exists and its coverage reaches `min_coverage`;
- a condition holds when it is met on `persistence_nights` consecutive days inside the window;
- a condition that is not met but has missing days is undecided: a missing day could hide the deviation;
- a condition on a metric no device of the patient offers is not evaluable, which is not the same as missing.

A patient `deviates` when the conditions hold (any / all), is `no_data` when that cannot be decided from the days
there are, `not_evaluable` when the deciding metrics are not offered at all, and `as_expected` only when every day
needed was there. Missing data is never reported as fine.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from ..ports import VitalsReader
from ..scheduler.rule import Expect, WatchCondition, describe_condition
from ..tasks.output import DayCell, MetricWindow, Reason, ReviewedPatient, SourceRef
from ..vitals.catalog import catalog
from ..vitals.model import DailyValue, PatientVitals


@dataclass(frozen=True)
class _Check:
    hit: Reason | None
    gaps: list[date]
    evaluable: bool

    @property
    def undecided(self) -> bool:
        return self.evaluable and self.hit is None and bool(self.gaps)

    @property
    def failed(self) -> bool:
        return self.evaluable and self.hit is None and not self.gaps


def evaluate_cohort(
    reader: VitalsReader,
    patient_ids: Sequence[str],
    expect: Expect | None,
    nights: list[date],
    metrics: Sequence[str] = (),
) -> list[ReviewedPatient]:
    """One entry per patient, in cohort order. `nights` oldest first; `metrics` are shown in the window as well as
    the metrics of the conditions. Without `expect` every verdict is None (a report only)."""
    signals = list(dict.fromkeys([*metrics, *(c.signal for c in (expect.conditions if expect else []))]))
    rows = reader.daily(list(patient_ids), nights[0], nights[-1], signals)
    cells: dict[str, dict[tuple[str, date], DailyValue]] = {}
    for r in rows:
        cells.setdefault(r.patient_id, {})[(r.metric, r.day)] = r

    out = []
    for pid in patient_ids:
        patient = reader.patient(pid)
        if patient is None:
            verdict = None if expect is None else "no_data"
            out.append(ReviewedPatient(patient_id=pid, verdict=verdict, note="no data for this patient yet"))
            continue
        out.append(_patient(patient, cells.get(pid, {}), expect, nights, signals))
    return out


def _patient(
    patient: PatientVitals, cells: dict, expect: Expect | None, nights: list[date], signals: list[str]
) -> ReviewedPatient:
    window = [_metric_window(patient, cells, m, nights) for m in signals]
    not_evaluable = sorted({w.metric for w in window if w.kind is None})
    base = {
        "patient_id": patient.patient_id,
        "last_complete_night": patient.last_complete_night,
        "sources": [SourceRef(source_key=s.source_key, label=s.label, platform=s.platform) for s in patient.sources],
        "metrics": window,
        "not_evaluable": [m for m in not_evaluable if expect is None or m in {c.signal for c in expect.conditions}],
    }
    if expect is None:
        return ReviewedPatient(verdict=None, **base)

    checks = [_check(c, patient, cells, nights, expect.min_coverage) for c in expect.conditions]
    hits = [c.hit for c in checks if c.hit is not None]
    if expect.match == "any":
        if hits:
            verdict = "deviates"
        elif any(c.undecided for c in checks):
            verdict = "no_data"
        elif not any(c.evaluable for c in checks):
            verdict = "not_evaluable"
        else:
            verdict = "as_expected"
    else:
        if any(c.failed for c in checks):
            verdict = "as_expected"
        elif not all(c.evaluable for c in checks):
            verdict = "not_evaluable"
        elif any(c.undecided for c in checks):
            verdict = "no_data"
        else:
            verdict = "deviates"
        hits = hits if verdict == "deviates" else []

    missing: dict[str, set[date]] = {}
    for cond, check in zip(expect.conditions, checks, strict=True):
        if check.evaluable and check.gaps:
            missing.setdefault(cond.signal, set()).update(check.gaps)
    return ReviewedPatient(
        verdict=verdict, reasons=hits, missing={k: sorted(v) for k, v in sorted(missing.items())}, **base
    )


def _metric_window(patient: PatientVitals, cells: dict, metric: str, nights: list[date]) -> MetricWindow:
    spec = catalog().metrics[metric]
    kind = patient.metric_kind(metric)
    days = []
    source = None
    if kind is not None:
        for night in nights:
            row = cells.get((metric, night))
            source = source or (row.source_key if row else None)
            days.append(
                DayCell(
                    day=night,
                    value=row.value if row else None,
                    z=row.z if row else None,
                    baseline=row.baseline_median if row else None,
                    coverage=row.coverage if row else 0.0,
                )
            )
    return MetricWindow(
        metric=metric,
        label=spec.label,
        unit=spec.unit,
        kind=kind,
        source_key=source,
        caveat=spec.caveat,
        days=days,
    )


def _check(c: WatchCondition, patient: PatientVitals, cells: dict, nights: list[date], min_coverage: float) -> _Check:
    if patient.metric_kind(c.signal) is None:
        return _Check(hit=None, gaps=[], evaluable=False)
    met, gaps = [], []
    for night in nights:
        row = cells.get((c.signal, night))
        measured = None if row is None else (row.z if c.z is not None else row.value)
        if row is None or measured is None or row.coverage < min_coverage:
            gaps.append(night)
            met.append(False)
            continue
        threshold = c.z if c.z is not None else c.value
        met.append(measured >= threshold if c.op == ">=" else measured <= threshold)

    qualifying, run = [], []
    for night, ok in zip(nights, met, strict=True):
        if ok:
            run.append(night)
            continue
        if len(run) >= c.persistence_nights:
            qualifying += run
        run = []
    if len(run) >= c.persistence_nights:
        qualifying += run
    if not qualifying:
        return _Check(hit=None, gaps=gaps, evaluable=True)

    rows = [cells[(c.signal, n)] for n in qualifying]
    hit = Reason(
        signal=c.signal,
        op=c.op,
        z=c.z,
        value=c.value,
        persistence_nights=c.persistence_nights,
        days=qualifying,
        values=[r.value for r in rows],
        zs=[r.z for r in rows],
        text=describe_condition(c),
    )
    return _Check(hit=hit, gaps=gaps, evaluable=True)
