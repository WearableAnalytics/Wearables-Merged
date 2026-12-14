"""Submitting tasks. Every entry point (chat, scheduler tick, run now) goes through `submit`, so the rules live in one
place: the catalog decides the template, the allowed triggers, the params and the priority."""

from dataclasses import dataclass
from typing import Any

from psycopg import Connection

from . import catalog, repository
from .catalog import InvalidParams, TaskRejected, TriggerNotAllowed, UnknownTemplate
from .model import TaskRequest

__all__ = ["InvalidParams", "Submitted", "TaskRejected", "TriggerNotAllowed", "UnknownTemplate", "submit"]


@dataclass(frozen=True)
class Submitted:
    task_id: int
    created: bool  # False: the dedup key was already queued and task_id is that task
    template: str
    params: dict[str, Any]


def submit(conn: Connection, request: TaskRequest) -> Submitted:
    """Queue the request with normalised params, or raise TaskRejected (nothing is queued). A request whose dedup key
    is already queued gets that task, with the params it was queued with."""
    checked = catalog.check(request)
    task_id, created = repository.enqueue(conn, checked, priority=catalog.get(checked.template).priority)
    if not created:
        existing = repository.get_task(conn, task_id)
        return Submitted(task_id, False, existing["template"], existing["params"])
    return Submitted(task_id, True, checked.template, checked.params)
