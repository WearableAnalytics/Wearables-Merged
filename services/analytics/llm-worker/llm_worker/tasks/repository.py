"""The task queue in PostgreSQL (`tasks.task_runs`), claimed with FOR UPDATE SKIP LOCKED. It does not know the
templates: priority comes from the caller (the catalog), and only notifications the caller passes are written."""

from collections.abc import Callable, Sequence

from psycopg import Connection
from psycopg.rows import class_row, dict_row
from psycopg.types.json import Jsonb

from .model import Notification, TaskOutcome, TaskRequest, TaskRun

_DUE = """
    ((state = 'pending' AND run_after <= now()) OR (state = 'processing' AND locked_until < now()))
    AND (%(templates)s::text[] IS NULL OR template = ANY(%(templates)s))
"""

EXPIRE = """
UPDATE tasks.task_runs
SET state = 'expired', locked_until = NULL, finished_at = now(), error = 'expired before it ran'
WHERE expires_at < now()
  AND (state = 'pending' OR (state = 'processing' AND locked_until < now()))
"""

HEAD = f"""
SELECT template FROM tasks.task_runs
WHERE {_DUE}
ORDER BY priority, run_after, task_id
FOR UPDATE SKIP LOCKED
LIMIT 1
"""

CLAIM = f"""
UPDATE tasks.task_runs
SET state = 'processing',
    attempts = attempts + 1,
    locked_by = %(worker_id)s,
    locked_until = now() + make_interval(secs => %(lease_seconds)s),
    started_at = now()
WHERE task_id IN (
    SELECT task_id FROM tasks.task_runs
    WHERE {_DUE} AND template = %(template)s
    ORDER BY priority, run_after, task_id
    FOR UPDATE SKIP LOCKED
    LIMIT %(limit)s
)
RETURNING task_id, template, params, prompt, trigger, submitted_by, attempts, supersede_key, expires_at
"""

ENQUEUE = """
INSERT INTO tasks.task_runs
    (template, params, prompt, trigger, submitted_by, priority, dedup_key, supersede_key, expires_at)
VALUES (%(template)s, %(params)s, %(prompt)s, %(trigger)s, %(submitted_by)s, %(priority)s, %(dedup_key)s,
        %(supersede_key)s, %(expires_at)s)
ON CONFLICT (dedup_key) DO NOTHING
RETURNING task_id
"""

FINISH = """
UPDATE tasks.task_runs
SET state = 'finished', answer = %(answer)s, result = %(result)s, model = %(model)s,
    spec_versions = %(spec_versions)s, error = NULL, locked_until = NULL, finished_at = now()
WHERE task_id = %(task_id)s AND locked_by = %(worker_id)s AND state = 'processing'
"""

NOTIFY = """
INSERT INTO tasks.notifications
    (task_id, patient_id, night_date, verdict, explanation, rule_id, slot_at, reasons, created_at)
VALUES (%(task_id)s, %(patient_id)s, %(night_date)s, %(verdict)s, %(explanation)s, %(rule_id)s, %(slot_at)s,
        %(reasons)s, coalesce(%(created_at)s, now()))
"""

DEFER = """
UPDATE tasks.task_runs
SET state = 'pending', attempts = attempts - 1, locked_by = NULL, locked_until = NULL, started_at = NULL,
    run_after = now() + make_interval(secs => %(seconds)s)
WHERE task_id = %(task_id)s AND locked_by = %(worker_id)s AND state = 'processing'
"""

SUPERSEDE = """
UPDATE tasks.task_runs
SET state = 'superseded', finished_at = now(), locked_until = NULL, error = 'superseded by task ' || %(keep)s
WHERE supersede_key = %(key)s AND state = 'pending' AND task_id <> %(keep)s
"""

FAIL = """
UPDATE tasks.task_runs
SET state = CASE WHEN attempts >= %(max_attempts)s THEN 'failed' ELSE 'pending' END,
    error = %(error)s,
    locked_until = NULL,
    run_after = now() + make_interval(secs => %(backoff_seconds)s * power(2, attempts - 1)),
    finished_at = CASE WHEN attempts >= %(max_attempts)s THEN now() END
WHERE task_id = %(task_id)s AND locked_by = %(worker_id)s AND state = 'processing'
RETURNING state
"""

_COLUMNS = """task_id, template, params, prompt, trigger, submitted_by, priority, state, attempts, answer, result,
    error, model, spec_versions, supersede_key, expires_at, created_at, started_at, finished_at"""


def enqueue(conn: Connection, request: TaskRequest, priority: int) -> tuple[int, bool]:
    """Returns (task_id, created). A request whose dedup key is already queued returns the existing task."""
    row = conn.execute(
        ENQUEUE,
        {
            "template": request.template,
            "params": Jsonb(request.params),
            "prompt": request.prompt,
            "trigger": request.trigger,
            "submitted_by": request.submitted_by,
            "priority": priority,
            "dedup_key": request.dedup_key,
            "supersede_key": request.supersede_key,
            "expires_at": request.expires_at,
        },
    ).fetchone()
    if row:
        return row[0], True
    existing = conn.execute("SELECT task_id FROM tasks.task_runs WHERE dedup_key = %s", (request.dedup_key,))
    return existing.fetchone()[0], False


def claim(
    conn: Connection,
    worker_id: str,
    lease_seconds: float,
    batch_size: Callable[[str], int],
    templates: list[str] | None = None,
) -> list[TaskRun]:
    """Claim the most urgent due task, plus more of the same template up to that template's batch size.

    Tasks past their deadline are marked expired first, so a backlog drains instead of producing stale results.
    """
    args = {"templates": templates, "worker_id": worker_id, "lease_seconds": lease_seconds}
    with conn.transaction():
        conn.execute(EXPIRE)
        head = conn.execute(HEAD, args).fetchone()
        if head is None:
            return []
        template = head[0]
        with conn.cursor(row_factory=class_row(TaskRun)) as cur:
            rows = cur.execute(CLAIM, args | {"template": template, "limit": max(batch_size(template), 1)}).fetchall()
    return sorted(rows, key=lambda r: r.task_id)


def finish(
    conn: Connection, run: TaskRun, worker_id: str, outcome: TaskOutcome, notifications: Sequence[Notification]
) -> bool:
    """Write the result and its notifications in one transaction. False if the lease was lost (nothing written).

    `notifications` are written as given: deciding whether a task may notify is the caller's job (catalog.may_notify).
    """
    with conn.transaction():
        owned = conn.execute(
            "SELECT 1 FROM tasks.task_runs WHERE task_id = %s AND locked_by = %s AND state = 'processing' FOR UPDATE",
            (run.task_id, worker_id),
        ).fetchone()
        if owned is None:
            return False
        conn.execute(
            FINISH,
            {
                "task_id": run.task_id,
                "worker_id": worker_id,
                "answer": outcome.answer,
                "result": Jsonb(outcome.result),
                "model": outcome.model,
                "spec_versions": Jsonb(outcome.spec_versions),
            },
        )
        for n in notifications:
            row = n.model_dump()
            conn.execute(NOTIFY, {"task_id": run.task_id, **row, "reasons": Jsonb(row["reasons"]), "created_at": None})
    return True


def supersede_pending(conn: Connection, key: str, keep: int) -> int:
    """Mark the pending tasks with `key`, except `keep`, superseded. Running ones finish. Returns how many."""
    return conn.execute(SUPERSEDE, {"key": key, "keep": keep}).rowcount


def defer(conn: Connection, run: TaskRun, worker_id: str, seconds: float) -> bool:
    """Back to the queue for later without using up an attempt (the task is not ready, it did not fail)."""
    return conn.execute(DEFER, {"task_id": run.task_id, "worker_id": worker_id, "seconds": seconds}).rowcount == 1


def fail(
    conn: Connection, run: TaskRun, worker_id: str, error: str, max_attempts: int, backoff_seconds: float
) -> str | None:
    row = conn.execute(
        FAIL,
        {
            "task_id": run.task_id,
            "worker_id": worker_id,
            "error": error,
            "max_attempts": max_attempts,
            "backoff_seconds": backoff_seconds,
        },
    ).fetchone()
    return row[0] if row else None


def get_task(conn: Connection, task_id: int) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(f"SELECT {_COLUMNS} FROM tasks.task_runs WHERE task_id = %s", (task_id,)).fetchone()


def list_tasks(conn: Connection, trigger: str | None = None, limit: int = 100) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            f"""SELECT {_COLUMNS} FROM tasks.task_runs
                WHERE %(trigger)s::text IS NULL OR trigger = %(trigger)s
                ORDER BY task_id DESC LIMIT %(limit)s""",
            {"trigger": trigger, "limit": limit},
        ).fetchall()


def list_notifications(conn: Connection, limit: int = 100) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            "SELECT * FROM tasks.notifications ORDER BY notification_id DESC LIMIT %s", (limit,)
        ).fetchall()
