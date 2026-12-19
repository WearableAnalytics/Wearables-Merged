"""The scheduler tick: submit a `shift_review` for each active rule's latest due slot. It never runs a review.

One tick (every `WORKER_TICK_SECONDS`, never two at once):
1. `pg_try_advisory_xact_lock`: only one scheduler replica enqueues; the others skip the tick.
2. For each active rule: the latest slot in (last enqueued slot or activation, now]. After downtime only that one.
3. Per rule, in one savepoint: submit the review (dedup key per rule, version and slot; it expires at the next slot),
   supersede that rule's older pending reviews, record the slot in `scheduler.rule_slots`. A failure skips that rule;
   the next tick retries it.

The cost depends on the number of active rules, never on the amount of data.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from psycopg import Connection

from ..tasks import repository as tasks
from ..tasks import service
from ..tasks.model import TaskRequest
from .rule import RuleSpec
from .slots import latest_due_slot, next_slot

log = logging.getLogger(__name__)

LOCK_KEY = 0x5C4ED  # any constant shared by all scheduler replicas

ACTIVE_RULES = """
SELECT r.rule_id, r.current_version, v.spec, greatest(r.activated_at, s.last_slot) AS after
FROM scheduler.rules r
JOIN scheduler.rule_versions v ON v.rule_id = r.rule_id AND v.version = r.current_version
LEFT JOIN (SELECT rule_id, max(slot_at) AS last_slot FROM scheduler.rule_slots GROUP BY rule_id) s
       ON s.rule_id = r.rule_id
WHERE r.status = 'active'
ORDER BY r.rule_id
"""

RECORD_SLOT = """
INSERT INTO scheduler.rule_slots (rule_id, version, slot_at, task_id) VALUES (%s, %s, %s, %s)
ON CONFLICT (rule_id, slot_at) DO NOTHING
"""


@dataclass
class TickResult:
    locked: bool
    started_at: datetime
    enqueued: list[int] = field(default_factory=list)
    superseded: int = 0
    failed: dict[int, str] = field(default_factory=dict)
    rules: int = 0


def tick(conn: Connection, now: datetime) -> TickResult:
    with conn.transaction():
        result = TickResult(locked=_try_lock(conn), started_at=now)
        if not result.locked:
            log.debug("another scheduler holds the lock; skipping this tick")
            return result
        for rule_id, version, raw_spec, after in conn.execute(ACTIVE_RULES).fetchall():
            result.rules += 1
            spec = RuleSpec.model_validate(raw_spec)
            slot = latest_due_slot(spec.schedule, after=after, now=now)
            if slot is None:
                continue
            try:
                with conn.transaction():  # savepoint: one rule failing leaves the others alone
                    task_id, superseded = _enqueue(conn, rule_id, version, spec, slot)
            except Exception as exc:  # noqa: BLE001 - logged and retried on the next tick
                log.exception("rule %s: could not enqueue slot %s", rule_id, slot)
                result.failed[rule_id] = str(exc)
                continue
            if task_id is not None:
                result.enqueued.append(task_id)
                result.superseded += superseded
    return result


def _try_lock(conn: Connection) -> bool:
    return conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)).fetchone()[0]


def _enqueue(conn: Connection, rule_id: int, version: int, spec: RuleSpec, slot: datetime) -> tuple[int | None, int]:
    key = f"rule:{rule_id}"
    request = TaskRequest(
        template="shift_review",
        params={"rule_id": rule_id, "version": version, "slot_at": slot.isoformat()},
        prompt=f"Shift review: {spec.name} ({slot.isoformat()})",
        trigger="schedule",
        submitted_by="scheduler",
        dedup_key=f"{key}:v{version}:{slot.isoformat()}",
        supersede_key=key,
        expires_at=next_slot(spec.schedule, slot),
    )
    submitted = service.submit(conn, request)
    if conn.execute(RECORD_SLOT, (rule_id, version, slot, submitted.task_id)).rowcount == 0 or not submitted.created:
        return None, 0
    return submitted.task_id, tasks.supersede_pending(conn, key, keep=submitted.task_id)


def build_scheduler(job: Callable[[], object], interval_seconds: float = 30) -> BackgroundScheduler:
    """A background scheduler running `job` every interval: never two runs at once (a slow tick makes the next one
    skip), missed runs coalesced into one."""
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        job,
        "interval",
        seconds=interval_seconds,
        id="tick",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=int(interval_seconds),
    )
    return scheduler
