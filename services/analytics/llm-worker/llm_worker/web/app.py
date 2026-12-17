"""The chat API: a clinician asks about one patient and a range of nights; the answer is a queued task.

It only submits and reads tasks; the worker runs them. Nothing here imports a model or the semantic stack.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime

from fastapi import FastAPI, HTTPException, Query
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from ..patients import PatientOut, ReaderPatientLookup, list_patients
from ..ports import PatientLookup, VitalsReader
from ..tasks import service, views
from ..tasks.catalog import CATALOG, TriggerNotAllowed
from ..tasks.model import MAX_PROMPT_CHARS, Trigger
from ..tasks.router import RouteError, route
from ..vitals.catalog import catalog


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    patient_id: str | None = None
    start: date | None = None
    end: date | None = None
    submitted_by: str = Field(min_length=1, max_length=100)


class ChatOut(BaseModel):
    task_id: int
    template: str
    params: dict
    notice: str | None


class SignalOut(BaseModel):
    signal: str
    label: str
    unit: str


class StatusOut(BaseModel):
    today: date
    templates: list[str]
    signals: list[SignalOut]


def utc_now() -> datetime:
    return datetime.now(UTC)


def create_app(
    pool: ConnectionPool,
    reader: VitalsReader,
    *,
    clock: Callable[[], datetime] = utc_now,
    lookup: PatientLookup | None = None,
) -> FastAPI:
    app = FastAPI(title="LLM tasks: chat")
    lookup = lookup or ReaderPatientLookup(reader)

    @app.get("/api/status")
    def status() -> StatusOut:
        return StatusOut(
            today=clock().date(),
            templates=sorted(CATALOG),
            signals=[SignalOut(signal=n, label=m.label, unit=m.unit) for n, m in catalog().metrics.items()],
        )

    @app.get("/api/patients")
    def patients() -> list[PatientOut]:
        return list_patients(pool, reader)

    @app.post("/api/chat", status_code=201)
    def chat(body: ChatIn) -> ChatOut:
        try:
            routed = route(
                body.text,
                patient_id=body.patient_id,
                last_night=lookup.last_night(body.patient_id) if body.patient_id else None,
                submitted_by=body.submitted_by,
                start=body.start,
                end=body.end,
            )
        except RouteError as exc:
            raise HTTPException(400, str(exc)) from None
        with pool.connection() as conn:
            try:
                submitted = service.submit(conn, routed.request)
            except TriggerNotAllowed as exc:
                raise HTTPException(403, str(exc)) from None
            except service.TaskRejected as exc:
                raise HTTPException(400, str(exc)) from None
        return ChatOut(
            task_id=submitted.task_id, template=submitted.template, params=submitted.params, notice=routed.notice
        )

    @app.get("/api/tasks")
    def tasks(
        trigger: Trigger | None = None,
        template: str | None = None,
        limit: int = Query(100, ge=1, le=views.MAX_LIMIT),
        submitted_by: str | None = None,
    ) -> list[views.TaskSummary]:
        with pool.connection() as conn:
            return views.list_tasks(conn, trigger=trigger, template=template, limit=limit, submitted_by=submitted_by)

    @app.get("/api/tasks/{task_id}")
    def task(task_id: int) -> views.TaskDetail:
        with pool.connection() as conn:
            found = views.get_task(conn, task_id)
        if found is None:
            raise HTTPException(404, f"no task {task_id}")
        return found

    return app
