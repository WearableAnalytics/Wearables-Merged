"""Cohorts and watch rules (`scheduler` schema). Each change of a rule is a new, immutable version; `rules` holds the
mutable part (status, mute, current version). `PgRuleSource` is the worker's read side (ports.RuleSource)."""

from datetime import datetime

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ..ports import RuleState
from .rule import RuleSpec
from .slots import next_slot

TRANSITIONS = {
    "draft": {"active", "archived"},
    "active": {"paused", "archived"},
    "paused": {"active", "archived"},
    "archived": set(),
}


class InvalidTransition(ValueError):
    pass


def create_cohort(conn: Connection, name: str, owner: str, patient_ids: list[str]) -> int:
    return conn.execute(
        "INSERT INTO scheduler.cohorts (name, owner, patient_ids) VALUES (%s, %s, %s) RETURNING cohort_id",
        (name, owner, patient_ids),
    ).fetchone()[0]


def get_cohort(conn: Connection, cohort_id: int) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            "SELECT cohort_id, name, owner, patient_ids FROM scheduler.cohorts WHERE cohort_id = %s", (cohort_id,)
        ).fetchone()


def list_cohorts(conn: Connection) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("SELECT cohort_id, name, owner, patient_ids FROM scheduler.cohorts ORDER BY 1").fetchall()


def create_rule(conn: Connection, spec: RuleSpec, owner: str, source: str = "form") -> int:
    """A new rule starts as a draft at version 1; only an explicit activation makes the scheduler see it."""
    with conn.transaction():
        rule_id = conn.execute(
            "INSERT INTO scheduler.rules (name, owner, cohort_id, source) VALUES (%s, %s, %s, %s) RETURNING rule_id",
            (spec.name, owner, spec.cohort_id, source),
        ).fetchone()[0]
        _insert_version(conn, rule_id, 1, spec, owner)
    return rule_id


def add_version(conn: Connection, rule_id: int, spec: RuleSpec, created_by: str) -> int:
    with conn.transaction():
        current = conn.execute(
            "SELECT current_version FROM scheduler.rules WHERE rule_id = %s FOR UPDATE", (rule_id,)
        ).fetchone()
        if current is None:
            raise LookupError(f"no rule {rule_id}")
        version = current[0] + 1
        _insert_version(conn, rule_id, version, spec, created_by)
        conn.execute(
            """UPDATE scheduler.rules SET current_version = %s, name = %s, cohort_id = %s, updated_at = now()
               WHERE rule_id = %s""",
            (version, spec.name, spec.cohort_id, rule_id),
        )
    return version


def _insert_version(conn: Connection, rule_id: int, version: int, spec: RuleSpec, created_by: str) -> None:
    conn.execute(
        "INSERT INTO scheduler.rule_versions (rule_id, version, spec, created_by) VALUES (%s, %s, %s, %s)",
        (rule_id, version, Jsonb(spec.model_dump(mode="json")), created_by),
    )


_RULES = """
SELECT r.rule_id, r.name, r.status, r.current_version, r.cohort_id, r.muted_until, r.activated_at, v.spec
FROM scheduler.rules r
JOIN scheduler.rule_versions v ON v.rule_id = r.rule_id AND v.version = r.current_version
"""


def _with_next_slot(row: dict, now: datetime | None) -> dict:
    """`next_slot_at`: when the next shift review of an active rule is due."""
    due = None
    if row["status"] == "active" and now is not None:
        due = next_slot(RuleSpec.model_validate(row["spec"]).schedule, now)
    return row | {"next_slot_at": due}


def list_rules(conn: Connection, now: datetime | None = None) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(_RULES + " ORDER BY r.rule_id").fetchall()
    return [_with_next_slot(r, now) for r in rows]


def get_rule(conn: Connection, rule_id: int, now: datetime | None = None) -> dict | None:
    """The rule with the spec of its current version and the history of all versions, oldest first."""
    with conn.cursor(row_factory=dict_row) as cur:
        rule = cur.execute(_RULES + " WHERE r.rule_id = %s", (rule_id,)).fetchone()
        if rule is None:
            return None
        versions = cur.execute(
            "SELECT version, created_by, created_at FROM scheduler.rule_versions WHERE rule_id = %s ORDER BY version",
            (rule_id,),
        ).fetchall()
    return _with_next_slot(rule, now) | {"versions": versions}


def get_version(conn: Connection, rule_id: int, version: int) -> RuleSpec | None:
    row = conn.execute(
        "SELECT spec FROM scheduler.rule_versions WHERE rule_id = %s AND version = %s", (rule_id, version)
    ).fetchone()
    return None if row is None else RuleSpec.model_validate(row[0])


def set_status(conn: Connection, rule_id: int, status: str, now: datetime, *, by: str) -> dict:
    """Move a rule along draft -> active <-> paused -> archived, recorded with who did it. Activating records the time:
    slots before it are never enqueued, so a rule resumed after a pause does not report on shifts that are over."""
    with conn.transaction():
        row = conn.execute("SELECT status FROM scheduler.rules WHERE rule_id = %s FOR UPDATE", (rule_id,)).fetchone()
        if row is None:
            raise LookupError(f"no rule {rule_id}")
        if status not in TRANSITIONS[row[0]]:
            raise InvalidTransition(f"rule {rule_id}: {row[0]} -> {status} is not allowed")
        conn.execute(
            """UPDATE scheduler.rules
               SET status = %(status)s, updated_at = %(now)s,
                   activated_at = CASE WHEN %(status)s = 'active' THEN %(now)s ELSE activated_at END
               WHERE rule_id = %(rule_id)s""",
            {"status": status, "now": now, "rule_id": rule_id},
        )
        record_event(conn, rule_id, status, by=by, now=now)
    return {"rule_id": rule_id, "status": status}


def mute(conn: Connection, rule_id: int, until: datetime | None, *, by: str, now: datetime | None = None) -> bool:
    """No notifications from this rule until `until` (None: unmute), recorded with who did it. Reports keep being
    made."""
    with conn.transaction():
        updated = conn.execute(
            "UPDATE scheduler.rules SET muted_until = %s, updated_at = now() WHERE rule_id = %s", (until, rule_id)
        )
        if updated.rowcount != 1:
            return False
        if until is None:
            record_event(conn, rule_id, "unmute", by=by, now=now)
        else:
            record_event(conn, rule_id, "mute", by=by, now=now, detail={"until": until.isoformat()})
    return True


def record_event(
    conn: Connection, rule_id: int, action: str, *, by: str, now: datetime | None = None, detail: dict | None = None
) -> None:
    conn.execute(
        """INSERT INTO scheduler.rule_events (rule_id, action, actor, detail, at)
           VALUES (%s, %s, %s, %s, coalesce(%s, now()))""",
        (rule_id, action, by, Jsonb(detail or {}), now),
    )


def rule_events(conn: Connection, rule_id: int, limit: int = 100) -> list[dict]:
    """Oldest first."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT action, actor, detail, at FROM scheduler.rule_events WHERE rule_id = %s
               ORDER BY event_id DESC LIMIT %s""",
            (rule_id, limit),
        ).fetchall()
    return rows[::-1]


def list_notifications(conn: Connection, limit: int) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """SELECT notification_id, task_id, rule_id, patient_id, night_date, verdict, explanation, slot_at, reasons,
                      created_at
               FROM tasks.notifications ORDER BY notification_id DESC LIMIT %s""",
            (limit,),
        ).fetchall()


class PgRuleSource:
    """RuleSource on the scheduler tables: what the worker reads when it runs a shift review."""

    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def rule(self, rule_id: int) -> RuleState | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(
                "SELECT rule_id, status, current_version, muted_until FROM scheduler.rules WHERE rule_id = %s",
                (rule_id,),
            ).fetchone()
        return None if row is None else RuleState(**row)

    def version(self, rule_id: int, version: int) -> RuleSpec | None:
        with self.pool.connection() as conn:
            return get_version(conn, rule_id, version)

    def cohort_patients(self, cohort_id: int) -> list[str]:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT patient_ids FROM scheduler.cohorts WHERE cohort_id = %s", (cohort_id,)
            ).fetchone()
        return list(row[0]) if row else []
