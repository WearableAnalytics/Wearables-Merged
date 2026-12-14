"""patient_explain: a physician asks about one patient and a range of days. Read-only.

Measurements come from the VitalsReader and are returned as they are; the model only writes the summary:
sem_map writes one line per day that differs from the baseline, sem_agg turns those lines, every metric over the whole
range (the ones the question names first) and the documented context into the answer. An answer that cites no known
evidence id is asked for once more, naming the ids; then the summary falls back to the evidence itself.
No data in the range, or nothing that differs: no model call, the output says why.
"""

import pandas as pd

from ...explain.evidence import (
    RENDER_VERSION,
    PatientDays,
    asked_about,
    day_block,
    evidence,
    read_days,
    trend_line,
    trend_lines,
)
from ...semantic import build_operator, load_spec
from ...tasks.params import PatientWindow
from ..catalog import PATIENT_EXPLAIN, TaskRejected
from ..model import TaskOutcome, TaskRun
from ..output import PatientExplainOutput, Summary
from ..registry import Deps, handles
from .common import citations, redact_ids

TIER = "heavy"


@handles(PATIENT_EXPLAIN)
class PatientExplain:
    def __init__(self, deps: Deps):
        self.deps = deps
        self.day_spec, self.trajectory_spec = load_spec("day_summary"), load_spec("trajectory")
        build_operator(self.day_spec, {"day"})
        build_operator(self.trajectory_spec.fill(context="", question="", trends=""), {"day_line"})

    def run(self, runs: list[TaskRun]) -> list[TaskOutcome]:
        return [self._run(r) for r in runs]

    def _run(self, run: TaskRun) -> TaskOutcome:
        try:
            p: PatientWindow = self.spec.parse(run.params)
        except TaskRejected as exc:
            return TaskOutcome.failed(str(exc), final=True)
        pid = str(p.patient_id)
        patient = self.deps.vitals.patient(pid)
        if patient is None:
            out = _empty(pid, p, "There is no data for this patient yet.")
            return TaskOutcome(answer=out.note, result=out.model_dump(mode="json"), spec_versions=_versions())

        days = read_days(self.deps.vitals, self.deps.context, patient, p.start, p.end)
        items = evidence(days)
        known = {e.id for e in items}
        note = _why_no_summary(days)
        if note is not None:
            out = _output(days, items, None, note)
            return TaskOutcome(answer=note, result=out.model_dump(mode="json"), spec_versions=_versions())

        lines = {e.id: e.text for e in items}
        blocks = [day_block(days, day, lines) for day in days.deviating_days()]
        model = self.deps.model(TIER)
        day_lines = build_operator(self.day_spec, {"day"})(pd.DataFrame({"day": blocks}), model).values
        day_lines = [
            f"D-{days.ago(day)} ({day.isoformat()}): {line or 'no summary'}"
            for day, line in zip(days.deviating_days(), day_lines, strict=True)
        ]
        context = " ".join(e.text for e in items if e.kind == "context") or "No documented context."
        question = redact_ids(run.prompt, pid, self.deps.context.display_names())
        spec = self.trajectory_spec.fill(
            context=context, question=question, trends="\n".join(trend_lines(days, question))
        )
        rows = pd.DataFrame({"day_line": day_lines})
        [text] = build_operator(spec, {"day_line"})(rows, model).values
        if not citations(text, known)[0]:
            retry = spec.model_copy(update={"instruction": spec.instruction + _cite_these(days)})
            [text] = build_operator(retry, {"day_line"})(rows, model).values

        fallback = not text or not citations(text, known)[0]
        if fallback:
            text = _fallback(days, lines, question)
        cited, invalid = citations(text, known)
        summary = Summary(
            text=text,
            cited_ids=cited,
            invalid_cited_ids=invalid,
            model=model.model,
            tier=TIER,
            operators=[self.day_spec.ref, self.trajectory_spec.ref],
            fallback=fallback,
        )
        out = _output(days, items, summary, None)
        return TaskOutcome(
            answer=text,
            result=out.model_dump(mode="json"),
            model=model.model,
            spec_versions=_versions(day=self.day_spec.ref, trajectory=self.trajectory_spec.ref),
        )


def _cite_these(days: PatientDays) -> str:
    ids = [d.evidence_id for m in days.metrics for d in m.days if d.verdict == "deviates"]
    return (
        "Your previous answer cited no evidence id that exists. Cite at least one of these, in square brackets: "
        + ", ".join(f"[{i}]" for i in ids)
        + ", or any other id written in the lines above."
    )


def _fallback(days: PatientDays, lines: dict[str, str], question: str) -> str:
    """No usable model answer: the metrics the question names over the range, then what differs from the baseline."""
    parts = ["No usable model summary."]
    asked = [m for m in asked_about(question, days.metrics) if m.kind is not None]
    if asked:
        parts.append("Asked about: " + "; ".join(trend_line(m) for m in asked) + ".")
    differing = [lines[d.evidence_id] for m in days.metrics for d in m.days if d.verdict == "deviates"]
    parts.append("Values that differ from the baseline: " + "; ".join(differing))
    return " ".join(parts)


def _why_no_summary(days: PatientDays) -> str | None:
    if days.days_with_data() == 0:
        last = days.patient.last_complete_night
        where = f"The latest night with data is {last.isoformat()}." if last else "There is no data yet."
        return f"No data from {days.start.isoformat()} to {days.end.isoformat()}. {where}"
    if not days.deviating_days():
        return "No value differs from this patient's own baseline on these days."
    return None


def _output(days: PatientDays, items, summary: Summary | None, note: str | None) -> PatientExplainOutput:
    return PatientExplainOutput(
        patient_id=days.patient.patient_id,
        start=days.start,
        end=days.end,
        timezone=days.patient.timezone,
        last_complete_night=days.patient.last_complete_night,
        sources=days.sources(),
        days_with_data=days.days_with_data(),
        days=len(days.days),
        counts=days.counts(),
        metrics=days.metrics,
        excerpts=days.excerpts,
        evidence=items,
        summary=summary,
        note=note,
    )


def _empty(pid: str, p: PatientWindow, note: str) -> PatientExplainOutput:
    n = (p.end - p.start).days + 1
    return PatientExplainOutput(
        patient_id=pid,
        start=p.start,
        end=p.end,
        timezone=None,
        last_complete_night=None,
        sources=[],
        days_with_data=0,
        days=n,
        counts={"deviates": 0, "as_expected": 0, "no_data": 0, "not_evaluable": 0},
        metrics=[],
        excerpts=[],
        evidence=[],
        summary=None,
        note=note,
    )


def _versions(**specs: str) -> dict[str, str]:
    return {"render": RENDER_VERSION, **specs}
