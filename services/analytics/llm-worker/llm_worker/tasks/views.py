"""Tasks as the APIs return them. `output` is the task's stored result, passed through unchanged (its shape belongs to
the handler that wrote it)."""

from datetime import datetime
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from pydantic import BaseModel

MAX_LIMIT = 500

_SUMMARY = """task_id, template, trigger, state AS status, priority, params, submitted_by, created_at, started_at,
    finished_at, error"""


class TaskSummary(BaseModel):
    task_id: int
    template: str
    trigger: str
    status: str
    priority: int
    params: dict[str, Any]
    submitted_by: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None


class TaskDetail(TaskSummary):
    prompt: str
    output: dict[str, Any] | None


def list_tasks(
    conn: Connection,
    trigger: str | None = None,
    template: str | None = None,
    limit: int = 100,
    submitted_by: str | None = None,
) -> list[TaskSummary]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT {_SUMMARY} FROM tasks.task_runs
                WHERE (%(trigger)s::text IS NULL OR trigger = %(trigger)s)
                  AND (%(template)s::text IS NULL OR template = %(template)s)
                  AND (%(submitted_by)s::text IS NULL OR submitted_by = %(submitted_by)s)
                ORDER BY task_id DESC LIMIT %(limit)s""",
            {"trigger": trigger, "template": template, "limit": limit, "submitted_by": submitted_by},
        ).fetchall()
    return [TaskSummary.model_validate(r) for r in rows]


def get_task(conn: Connection, task_id: int) -> TaskDetail | None:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            f"SELECT {_SUMMARY}, prompt, result AS output FROM tasks.task_runs WHERE task_id = %s", (task_id,)
        ).fetchone()
    return None if row is None else TaskDetail.model_validate(row)


def rule_reports(conn: Connection, rule_id: int, limit: int) -> list[TaskDetail]:
    """A rule's shift reviews (scheduled and run now), newest first."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT {_SUMMARY}, prompt, result AS output FROM tasks.task_runs
                WHERE template = 'shift_review' AND (params ->> 'rule_id')::int = %s
                ORDER BY task_id DESC LIMIT %s""",
            (rule_id, limit),
        ).fetchall()
    return [TaskDetail.model_validate(r) for r in rows]
