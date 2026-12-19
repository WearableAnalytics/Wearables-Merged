"""One patient's days as measurements, 5-minute excerpts and documented context, each line under an evidence id.

Ids are relative to the last day of the range: `d2:rhr` is the resting heart rate two days before it, `s0:hr` the
5-minute heart rate of the main sleep of that last day, `c:301` a documented entry. Lines carry no patient
identifier; a missing value is written as missing, never left out. Changing a line's format changes RENDER_VERSION.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from ..context import ContextEntry, ContextReader
from ..ports import VitalsReader
from ..tasks.output import DayCell, Evidence, Excerpt, MetricWindow, SeriesPoint, SourceRef, Verdict
from ..vitals.catalog import catalog
from ..vitals.model import PatientVitals

RENDER_VERSION = "explain.v2"
DEVIATION_Z = 2.0  # a day differs from the baseline at this many spreads
MIN_COVERAGE = 0.6  # below this a value counts as missing
MAX_EXCERPT_DAYS = 1  # the most deviating night only
CONTEXT_AS_OF = time(12, 0)  # the night of 3/14 ends on the morning of 3/15: context is read up to 3/15 12:00


@dataclass(frozen=True)
class PatientDays:
    patient: PatientVitals
    start: date
    end: date
    metrics: list[MetricWindow]
    excerpts: list[Excerpt]
    context: list[ContextEntry]

    @property
    def days(self) -> list[date]:
        return [self.start + timedelta(days=d) for d in range((self.end - self.start).days + 1)]

    def deviating_days(self) -> list[date]:
        return sorted({d.day for m in self.metrics for d in m.days if d.verdict == "deviates"})

    def days_with_data(self) -> int:
        return len({d.day for m in self.metrics for d in m.days if d.value is not None})

    def counts(self) -> dict[Verdict, int]:
        counts: dict[Verdict, int] = {"deviates": 0, "as_expected": 0, "no_data": 0, "not_evaluable": 0}
        for m in self.metrics:
            if m.kind is None:
                counts["not_evaluable"] += len(self.days)
            for d in m.days:
                if d.verdict:
                    counts[d.verdict] += 1
        return counts

    def sources(self) -> list[SourceRef]:
        return [SourceRef(source_key=s.source_key, label=s.label, platform=s.platform) for s in self.patient.sources]

    def ago(self, day: date) -> int:
        return (self.end - day).days


def read_days(vitals: VitalsReader, context: ContextReader, patient: PatientVitals, start: date, end: date):
    pid = patient.patient_id
    rows = {(r.metric, r.day): r for r in vitals.daily([pid], start, end)}
    metrics = []
    for name, spec in catalog().metrics.items():
        kind = patient.metric_kind(name)
        days = []
        source = None
        if kind is not None:
            for d in range((end - start).days + 1):
                day = start + timedelta(days=d)
                row = rows.get((name, day))
                source = source or (row.source_key if row else None)
                value = row.value if row else None
                coverage = row.coverage if row else 0.0
                z = row.z if row else None
                days.append(
                    DayCell(
                        day=day,
                        value=value,
                        z=z,
                        baseline=row.baseline_median if row else None,
                        coverage=coverage,
                        verdict=_verdict(value, z, coverage),
                        evidence_id=f"d{(end - day).days}:{name}",
                    )
                )
        metrics.append(
            MetricWindow(
                metric=name,
                label=spec.label,
                unit=spec.unit,
                kind=kind,
                source_key=source,
                caveat=spec.caveat,
                days=days,
            )
        )
    as_of = datetime.combine(end + timedelta(days=1), CONTEXT_AS_OF)
    found = PatientDays(patient, start, end, metrics, [], context.entries(pid, as_of))
    return PatientDays(patient, start, end, metrics, _excerpts(vitals, found), found.context)


def _verdict(value: float | None, z: float | None, coverage: float) -> Verdict | None:
    if value is None or coverage < MIN_COVERAGE:
        return "no_data"
    if z is None:
        return None  # no baseline yet
    return "deviates" if abs(z) >= DEVIATION_Z else "as_expected"


def _excerpts(vitals: VitalsReader, p: PatientDays) -> list[Excerpt]:
    """The 5-minute series behind the deviating night metrics, over the main sleep of the most deviating days."""
    series_metrics = {
        m.metric: m for m in p.metrics if m.kind == "series" and catalog().metrics[m.metric].period == "night"
    }
    worst: dict[date, float] = {}
    for m in series_metrics.values():
        for d in m.days:
            if d.verdict == "deviates":
                worst[d.day] = max(worst.get(d.day, 0.0), abs(d.z))
    tz = ZoneInfo(p.patient.timezone)
    out = []
    for day in sorted(sorted(worst, key=worst.get, reverse=True)[:MAX_EXCERPT_DAYS]):
        noon_before = datetime.combine(day - timedelta(days=1), CONTEXT_AS_OF, tzinfo=tz)
        sleeps = vitals.episodes(p.patient.patient_id, noon_before, noon_before + timedelta(days=1), ["sleep"])
        if not sleeps:
            continue
        sleep = max(sleeps, key=lambda e: e.end_at - e.start_at)
        for m in series_metrics.values():
            if not any(d.day == day and d.verdict == "deviates" for d in m.days):
                continue
            signal = catalog().metrics[m.metric].source_series
            points = vitals.series(p.patient.patient_id, sleep.start_at, sleep.end_at, [signal])
            if not points:
                continue
            s = catalog().series[signal]
            out.append(
                Excerpt(
                    evidence_id=f"s{p.ago(day)}:{signal}",
                    signal=signal,
                    label=s.label,
                    unit=s.unit,
                    day=day,
                    start_at=sleep.start_at,
                    end_at=sleep.end_at,
                    source_key=points[0].source_key,
                    points=[SeriesPoint(at=b.bucket_start, mean=b.mean, min=b.min, max=b.max) for b in points],
                )
            )
    return out


# --- lines


def _num(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".") if abs(v) < 100 else f"{v:.0f}"


def day_line(m: MetricWindow, d: DayCell, source_label: str) -> str:
    head = f"{d.evidence_id}  {m.label}"
    if d.value is None:
        return f"{head}: missing (the {source_label} offers it; coverage {d.coverage:.0%})"
    parts = [f"{head}: {d.value:g} {m.unit}"]
    if d.baseline is not None:
        parts.append(f"baseline {d.baseline:g}")
    if d.z is not None:
        parts.append(f"z={d.z:+.1f}")
    if d.coverage < 1.0:
        parts.append(f"coverage {d.coverage:.0%}")
    parts.append(f"{source_label}, {'vendor summary' if m.kind == 'summary' else 'own readings'}")
    return "  ".join(parts)


def excerpt_line(e: Excerpt, tz: str) -> str:
    means = [p.mean for p in e.points]
    local = ZoneInfo(tz)
    start, end = e.start_at.astimezone(local), e.end_at.astimezone(local)
    return (
        f"{e.evidence_id}  {e.label} during the main sleep {start:%H:%M}-{end:%H:%M}: 5-minute means "
        f"{_num(min(means))}-{_num(max(means))} {e.unit}, median {_num(median(means))} ({len(means)} buckets)"
    )


def context_line(c: ContextEntry, end: date) -> str:
    when = "standing" if c.ts is None else f"D{-(end - c.ts.date()).days:+d}" if c.ts.date() != end else "D-0"
    return f"c:{c.entry_id} ({when}, {c.kind}) {c.text}"


def evidence(p: PatientDays) -> list[Evidence]:
    labels = {s.source_key: s.label for s in p.patient.sources}
    out = [
        Evidence(id=d.evidence_id, kind="daily", day=d.day, text=day_line(m, d, labels.get(m.source_key, "device")))
        for m in p.metrics
        for d in m.days
    ]
    out += [
        Evidence(id=e.evidence_id, kind="series", day=e.day, text=excerpt_line(e, p.patient.timezone))
        for e in p.excerpts
    ]
    out += [
        Evidence(id=f"c:{c.entry_id}", kind="context", day=c.ts.date() if c.ts else None, text=context_line(c, p.end))
        for c in p.context
    ]
    return out


def day_block(p: PatientDays, day: date, lines: dict[str, str]) -> str:
    """Everything known about one day, as the model sees it: a header, then one line per metric and excerpt."""
    ids = [d.evidence_id for m in p.metrics for d in m.days if d.day == day]
    ids += [e.evidence_id for e in p.excerpts if e.day == day]
    return "\n".join([f"D-{p.ago(day)} ({day.isoformat()})", *(lines[i] for i in ids)])


# --- the whole range, one line per metric


def trend_line(m: MetricWindow) -> str:
    """One metric over every day of the range, oldest first, each value under its id: what a trend question needs."""
    if m.kind is None:
        return f"{m.label}: not measured by this patient's devices"
    values = ", ".join(f"{d.evidence_id} {'missing' if d.value is None else f'{d.value:g}'}" for d in m.days)
    baselines = sorted({d.baseline for d in m.days if d.baseline is not None})
    if not baselines:
        baseline = "no baseline yet"
    elif len(baselines) == 1:
        baseline = f"baseline {baselines[0]:g}"
    else:
        baseline = f"baseline {baselines[0]:g}-{baselines[-1]:g}"
    differing = [f"{d.evidence_id} (z={d.z:+.1f})" for d in m.days if d.verdict == "deviates"]
    verdict = f"differs on {', '.join(differing)}" if differing else "no day differs from the baseline"
    return f"{m.label}: {values} {m.unit}; {baseline}; {verdict}"


_WORD = re.compile(r"[a-z0-9]+")
_NOT_A_TOPIC = {"resting", "change"}  # label words a question about the metric need not repeat


def _words(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in _WORD.findall(text.lower())}


def asked_about(question: str, metrics: list[MetricWindow]) -> list[MetricWindow]:
    """The metrics a question names, by key ("rhr", "hrv") or by every word of its label ("heart rate", "steps").
    Only ordering and emphasis depend on this; the data read never does."""
    words = _words(question)

    def named(m: MetricWindow) -> bool:
        label = _words(re.sub(r"\(.*?\)", "", m.label)) - _NOT_A_TOPIC
        return _words(m.metric.split("_")[0]) <= words or (bool(label) and label <= words)

    return [m for m in metrics if named(m)]


def trend_lines(p: PatientDays, question: str) -> list[str]:
    """Every metric over the range, the ones the question names first."""
    asked = asked_about(question, p.metrics)
    return [trend_line(m) for m in asked + [m for m in p.metrics if m not in asked]]
