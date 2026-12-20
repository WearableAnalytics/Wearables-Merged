"""The scheduler API (`python -m llm_worker scheduler`): cohorts, watch rules, run now, reports, notifications.

It writes rules and queues tasks; the worker runs them. Nothing here writes a notification: only a scheduled
shift_review in the worker does. Nothing here imports a model or the semantic stack.
"""

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime, BaseModel, Field

from ..patients import PatientOut, list_patients
from ..ports import VitalsReader
from ..tasks import service, views
from ..tasks.model import TaskRequest
from ..web.app import utc_now
from . import repository as rules
from .rule import RuleSpec

MAX_REPORTS = 100


class CohortIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    owner: str = Field(min_length=1, max_length=100)
    patient_ids: list[str] = Field(min_length=1, max_length=500)


class CohortOut(CohortIn):
    cohort_id: int


class SpecIn(BaseModel):
    spec: RuleSpec
    user: str = Field(min_length=1, max_length=100)


class UserIn(BaseModel):
    """Who makes the change; the BFF fills it in from the session."""

    user: str = Field(min_length=1, max_length=100)


class MuteIn(UserIn):
    until: AwareDatetime | None


class RuleOut(BaseModel):
    rule_id: int
    name: str
    status: str
    current_version: int
    cohort_id: int
    muted_until: datetime | None
    activated_at: datetime | None
    next_slot_at: datetime | None


class RuleDetail(RuleOut):
    spec: dict[str, Any]


class RuleCreated(BaseModel):
    rule_id: int
    status: str


class RuleVersion(BaseModel):
    rule_id: int
    version: int


class RuleStatus(BaseModel):
    rule_id: int
    status: str


class RuleMuted(BaseModel):
    rule_id: int
    muted_until: datetime | None


class RuleEventOut(BaseModel):
    action: str
    actor: str
    detail: dict[str, Any]
    at: datetime


class RunNowOut(BaseModel):
    task_id: int
    template: str
    params: dict[str, Any]


class NotificationOut(BaseModel):
    notification_id: int
    task_id: int
    rule_id: int | None
    patient_id: str
    night_date: date
    verdict: str
    explanation: str | None
    slot_at: datetime | None
    reasons: list[Any]
    created_at: datetime


def create_scheduler_app(
    pool: ConnectionPool,
    reader: VitalsReader,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> FastAPI:
    app = FastAPI(title="LLM tasks: scheduler")

    @app.get("/api/patients")
    def patients() -> list[PatientOut]:
        return list_patients(pool, reader)

    @app.get("/api/cohorts")
    def cohorts() -> list[CohortOut]:
        with pool.connection() as conn:
            return [CohortOut.model_validate(c) for c in rules.list_cohorts(conn)]

    @app.post("/api/cohorts", status_code=201)
    def create_cohort(body: CohortIn) -> CohortOut:
        with pool.connection() as conn:
            cohort_id = rules.create_cohort(conn, body.name, body.owner, body.patient_ids)
        return CohortOut(cohort_id=cohort_id, **body.model_dump())

    @app.get("/api/rules")
    def list_rules() -> list[RuleOut]:
        with pool.connection() as conn:
            return [RuleOut.model_validate(r) for r in rules.list_rules(conn, now=clock())]

    @app.post("/api/rules", status_code=201)
    def create_rule(body: SpecIn) -> RuleCreated:
        with pool.connection() as conn:
            _cohort(conn, body.spec.cohort_id)
            return RuleCreated(rule_id=rules.create_rule(conn, body.spec, body.user), status="draft")

    @app.get("/api/rules/{rule_id}")
    def get_rule(rule_id: int) -> RuleDetail:
        with pool.connection() as conn:
            return RuleDetail.model_validate(_rule(conn, rule_id, clock()))

    @app.put("/api/rules/{rule_id}")
    def change_rule(rule_id: int, body: SpecIn) -> RuleVersion:
        with pool.connection() as conn:
            _rule(conn, rule_id)
            _cohort(conn, body.spec.cohort_id)
            return RuleVersion(rule_id=rule_id, version=rules.add_version(conn, rule_id, body.spec, body.user))

    for action, status in (("activate", "active"), ("pause", "paused"), ("archive", "archived")):
        app.post(f"/api/rules/{{rule_id}}/{action}", name=action)(_transition(pool, status, clock))

    @app.post("/api/rules/{rule_id}/mute")
    def mute(rule_id: int, body: MuteIn) -> RuleMuted:
        with pool.connection() as conn:
            if not rules.mute(conn, rule_id, body.until, by=body.user, now=clock()):
                raise HTTPException(404, f"no rule {rule_id}")
        return RuleMuted(rule_id=rule_id, muted_until=body.until)

    @app.post("/api/rules/{rule_id}/run-now", status_code=201)
    def run_now(rule_id: int, body: UserIn) -> RunNowOut:
        """A shift review of the current version, now. Trigger `chat`: a report only, never a notification. Clicks
        within the same minute get the same review."""
        now = clock()
        with pool.connection() as conn:
            rule = _rule(conn, rule_id)
            version = rule["current_version"]
            request = TaskRequest(
                template="shift_review",
                params={"rule_id": rule_id, "version": version, "slot_at": now.isoformat()},
                prompt=f"Run now: {rule['name']}",
                trigger="chat",
                submitted_by=body.user,
                dedup_key=f"rule:{rule_id}:v{version}:run-now:{now:%Y-%m-%dT%H:%M}",
            )
            submitted = service.submit(conn, request)
            if submitted.created:
                rules.record_event(
                    conn, rule_id, "run_now", by=body.user, now=now, detail={"task_id": submitted.task_id}
                )
        return RunNowOut(task_id=submitted.task_id, template=submitted.template, params=submitted.params)

    @app.get("/api/rules/{rule_id}/reports")
    def reports(rule_id: int, limit: int = Query(20, ge=1, le=MAX_REPORTS)) -> list[views.TaskDetail]:
        with pool.connection() as conn:
            _rule(conn, rule_id)
            return views.rule_reports(conn, rule_id, limit)

    @app.get("/api/rules/{rule_id}/events")
    def events(rule_id: int) -> list[RuleEventOut]:
        with pool.connection() as conn:
            _rule(conn, rule_id)
            return [RuleEventOut.model_validate(e) for e in rules.rule_events(conn, rule_id)]

    @app.get("/api/notifications")
    def notifications(limit: int = Query(100, ge=1, le=views.MAX_LIMIT)) -> list[NotificationOut]:
        with pool.connection() as conn:
            return [NotificationOut.model_validate(n) for n in rules.list_notifications(conn, limit)]

    return app


def _transition(pool: ConnectionPool, status: str, clock: Callable[[], datetime]):
    def change(rule_id: int, body: UserIn) -> RuleStatus:
        with pool.connection() as conn:
            try:
                return RuleStatus.model_validate(rules.set_status(conn, rule_id, status, now=clock(), by=body.user))
            except LookupError:
                raise HTTPException(404, f"no rule {rule_id}") from None
            except rules.InvalidTransition as exc:
                raise HTTPException(409, str(exc)) from None

    return change


def _rule(conn: Connection, rule_id: int, now: datetime | None = None) -> dict:
    rule = rules.get_rule(conn, rule_id, now=now)
    if rule is None:
        raise HTTPException(404, f"no rule {rule_id}")
    return rule


def _cohort(conn: Connection, cohort_id: int) -> dict:
    cohort = rules.get_cohort(conn, cohort_id)
    if cohort is None:
        raise HTTPException(404, f"no cohort {cohort_id}")
    return cohort
