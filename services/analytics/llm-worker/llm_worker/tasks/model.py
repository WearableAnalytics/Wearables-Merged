"""A task is the unit of work: a chat question and a scheduled shift review are both tasks.

`params` decide which data a task reads; `prompt` only carries the meaning (the question) and never widens the scope.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Trigger = Literal["chat", "schedule"]
MAX_PROMPT_CHARS = 1000


class TaskRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    template: str
    params: dict[str, Any] = Field(default_factory=dict)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    trigger: Trigger
    submitted_by: str
    dedup_key: str | None = None  # the same key is enqueued once (a rule's shift slot)
    supersede_key: str | None = None  # a newer task with the same key replaces this one while it is still pending
    expires_at: datetime | None = None  # never run after this; e.g. a shift review once the next shift has started


@dataclass(frozen=True)
class TaskRun:
    """One claimed row of `tasks.task_runs`."""

    task_id: int
    template: str
    params: dict[str, Any]
    prompt: str
    trigger: str
    submitted_by: str
    attempts: int
    supersede_key: str | None = None
    expires_at: datetime | None = None


class Notification(BaseModel):
    """One row of `tasks.notifications`, as a handler returns it. Written only if the catalog allows the task to
    notify."""

    patient_id: str
    night_date: str  # ISO date: the night the finding is about
    verdict: str
    explanation: str | None = None
    rule_id: int | None = None
    slot_at: datetime | None = None
    reasons: list[dict[str, Any]] = Field(default_factory=list)


class TaskOutcome(BaseModel):
    answer: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None  # this task failed on its own; it is retried, the rest of the batch is not
    final: bool = False  # with error: retrying cannot help (unknown rule, invalid params)
    retry_after_seconds: float | None = None  # not ready yet (e.g. data not fresh): back to the queue, no attempt used
    model: str | None = None
    spec_versions: dict[str, str] = Field(default_factory=dict)
    notifications: list[Notification] = Field(default_factory=list)

    @classmethod
    def failed(cls, error: str, final: bool = False) -> "TaskOutcome":
        return cls(error=error, final=final)
