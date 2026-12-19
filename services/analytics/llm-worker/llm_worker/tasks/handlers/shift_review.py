"""shift_review: before a shift, is every patient of a rule's cohort as expected? Never a model.

1. The rule and its version come from the `RuleSource`; an unknown one fails for good.
2. Freshness: the night before the shift must be in the cohort's data. Before the slot the task waits (back to the
   queue, no attempt used); from the slot on it reports with what is there, marked stale.
3. The rule's expectations per patient (`review.evaluate`): deviates / as_expected / no_data / not_evaluable.
4. A deviating patient notifies unless the review was run from chat, the rule is not active, muted or has
   notifications off, the patient's data does not reach the night before the shift (an old deviation is reported,
   never sent), the patient was notified for this rule within its cooldown, or already for the same night
   (`tasks.notifications`).
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg_pool import ConnectionPool

from ...ports import RuleState
from ...review.evaluate import evaluate_cohort
from ...scheduler.rule import RuleSpec, describe_condition
from ...tasks.params import ShiftSlot
from ..catalog import SHIFT_REVIEW, TaskRejected
from ..model import Notification, TaskOutcome, TaskRun
from ..output import VERDICTS, ReviewedPatient, ShiftReviewOutput
from ..registry import Deps, handles

FRESHNESS_RETRY_SECONDS = 300

NOTIFIED = """
SELECT patient_id, night_date, created_at >= %(since)s AS recent FROM tasks.notifications
WHERE rule_id = %(rule_id)s AND patient_id = ANY(%(patients)s)
  AND (created_at >= %(since)s OR night_date >= %(first_night)s)
"""


@handles(SHIFT_REVIEW)
class ShiftReview:
    def __init__(self, deps: Deps):
        self.deps = deps

    def run(self, runs: list[TaskRun]) -> list[TaskOutcome]:
        return [self._run(r) for r in runs]

    def _run(self, run: TaskRun) -> TaskOutcome:
        try:
            p: ShiftSlot = self.spec.parse(run.params)
        except TaskRejected as exc:
            return TaskOutcome.failed(str(exc), final=True)
        rules, vitals, now = self.deps.rules, self.deps.vitals, self.deps.clock()
        rule = rules.rule(p.rule_id)
        spec = rules.version(p.rule_id, p.version) if rule else None
        if rule is None or spec is None:
            return TaskOutcome.failed(f"unknown rule {p.rule_id} (version {p.version})", final=True)
        cohort = rules.cohort_patients(spec.cohort_id)

        needed = p.slot_at.astimezone(ZoneInfo(spec.schedule.timezone)).date() - timedelta(days=1)
        nights_known = [v.last_complete_night for pid in cohort if (v := vitals.patient(pid)) and v.last_complete_night]
        latest = max(nights_known, default=None)
        stale = latest is None or latest < needed
        if stale and now < p.slot_at:
            return TaskOutcome(retry_after_seconds=FRESHNESS_RETRY_SECONDS)
        as_of = needed if latest is None else min(needed, latest)
        nights = [as_of - timedelta(days=d) for d in range(spec.window_nights - 1, -1, -1)]

        patients = evaluate_cohort(vitals, cohort, spec.expect, nights, spec.metrics)
        hits = {s.patient_id: s for s in patients if s.verdict == "deviates"}
        blocked = _why_not_notified(run, rule, spec, now)
        if blocked:
            not_notified = dict.fromkeys(hits, blocked)
        else:
            not_notified = {
                pid: "stale_data"
                for pid, s in hits.items()
                if s.last_complete_night is None or s.last_complete_night < needed
            }
            fresh = {pid: _night(s) for pid, s in hits.items() if pid not in not_notified}
            not_notified |= self._notified_before(p.rule_id, fresh, now - timedelta(hours=spec.cooldown_hours))

        reviewed = [
            s.model_copy(
                update={"notified": s.patient_id in hits and s.patient_id not in not_notified}
                | ({"not_notified": not_notified[s.patient_id]} if s.patient_id in not_notified else {})
            )
            for s in patients
        ]
        reviewed.sort(key=lambda s: VERDICTS.index(s.verdict) if s.verdict else len(VERDICTS))
        out = ShiftReviewOutput(
            rule_id=p.rule_id,
            version=p.version,
            rule_name=spec.name,
            timezone=spec.schedule.timezone,
            slot_at=p.slot_at,
            as_of=as_of,
            data_as_of=latest,
            stale=stale,
            nights=nights,
            metrics=list(spec.metrics),
            expectations=[describe_condition(c) for c in spec.expect.conditions] if spec.expect else [],
            match=spec.expect.match if spec.expect else None,
            counts={v: sum(s.verdict == v for s in reviewed) for v in VERDICTS},
            patients=reviewed,
        )
        notifications = [_notification(s, p) for s in reviewed if s.notified]
        return TaskOutcome(answer=_report(out), result=out.model_dump(mode="json"), notifications=notifications)

    def _notified_before(self, rule_id: int, nights: dict[str, date], since: datetime) -> dict[str, str]:
        """Why each patient in `nights` (patient -> night of the deviation) is not notified again, if they are not."""
        pool: ConnectionPool | None = self.deps.pool
        if pool is None or not nights:  # no history to look at (unit tests)
            return {}
        args = {"rule_id": rule_id, "patients": list(nights), "since": since, "first_night": min(nights.values())}
        with pool.connection() as conn:
            rows = conn.execute(NOTIFIED, args).fetchall()
        reasons: dict[str, str] = {}
        for pid, night, recent in rows:
            if night == nights[pid]:
                reasons[pid] = "already_notified"
            elif recent:
                reasons.setdefault(pid, "cooldown")
        return reasons


def _why_not_notified(run: TaskRun, rule: RuleState, spec: RuleSpec, now: datetime) -> str | None:
    if run.trigger != "schedule":
        return "chat"
    if rule.status != "active":
        return f"rule_{rule.status}"
    if rule.muted_until is not None and rule.muted_until > now:
        return "muted"
    if not spec.outputs.notify:
        return "notify_off"
    return None


def _night(s: ReviewedPatient) -> date:
    """The night a deviation is about: its latest deviating day."""
    return max(d for r in s.reasons for d in r.days)


def _notification(s: ReviewedPatient, p: ShiftSlot) -> Notification:
    return Notification(
        patient_id=s.patient_id,
        night_date=_night(s).isoformat(),
        verdict="deviates",
        explanation="; ".join(_reason_text(r) for r in s.reasons),
        rule_id=p.rule_id,
        slot_at=p.slot_at,
        reasons=[r.model_dump(mode="json") for r in s.reasons],
    )


def _reason_text(r) -> str:
    return f"{r.text} ({', '.join(d.isoformat() for d in r.days)})"


def _report(out: ShiftReviewOutput) -> str:
    """The review in a few plain lines (the page renders the structured result)."""
    local = out.slot_at.astimezone(ZoneInfo(out.timezone))
    lines = [f"{out.rule_name}: shift report {local:%Y-%m-%d %H:%M}"]
    if out.stale:
        lines.append(f"The latest night is not in yet; data up to {out.data_as_of or 'none'}.")
    else:
        lines.append(f"Nights up to {out.as_of.isoformat()}.")
    if out.match is None:
        lines.append(f"Report only (no expectations), {len(out.patients)} patients.")
        return "\n".join(lines)
    c = out.counts
    lines.append(
        f"{c['deviates']} of {len(out.patients)} patients deviate, {c['as_expected']} as expected, "
        f"{c['no_data']} with missing data, {c['not_evaluable']} not evaluable with their devices."
    )
    for s in out.patients:
        if s.verdict == "deviates":
            lines.append(f"- {s.patient_id}: " + "; ".join(_reason_text(r) for r in s.reasons))
    return "\n".join(lines)
