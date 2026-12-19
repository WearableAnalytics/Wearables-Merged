from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from llm_worker.sql import migrate
from llm_worker.tasks.model import TaskRequest

TABLES = (
    "tasks.notifications, tasks.task_runs, scheduler.rule_slots, scheduler.rule_versions, scheduler.rules,"
    " scheduler.cohorts, vitals.daily_values, vitals.series_5min, vitals.episodes, vitals.source_offers,"
    " vitals.sources, vitals.patients,"
    " vitals.sync_batches, patient_context.entries, patient_context.profiles, patient_context.encounters"
)


def patient_id(n: int) -> str:
    """A patient id as db_lord gives it (a UUID)."""
    return f"00000000-0000-4000-8000-{n:012d}"


@pytest.fixture(scope="session")
def postgres_dsn() -> Iterator[str]:
    try:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer("postgres:16-alpine", driver=None).start()
    except Exception as exc:
        pytest.skip(f"Docker is not available: {exc}")

    dsn = container.get_connection_url()
    with psycopg.connect(dsn, autocommit=True) as conn:
        migrate(conn)
    yield dsn
    container.stop()


@pytest.fixture
def pool(postgres_dsn: str) -> Iterator[ConnectionPool]:
    with ConnectionPool(postgres_dsn, min_size=1, max_size=4, kwargs={"autocommit": True}) as pool:
        with pool.connection() as conn:
            conn.execute("SET session_replication_role = replica")  # rule_versions is append-only (trigger)
            conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
            conn.execute("SET session_replication_role = DEFAULT")
        yield pool


@pytest.fixture
def conn(pool: ConnectionPool) -> Iterator[psycopg.Connection]:
    with pool.connection() as conn:
        yield conn


def chat_request(template: str = "patient_explain", **params) -> TaskRequest:
    return TaskRequest(
        template=template,
        params=params or {"patient_id": patient_id(1), "start": "2026-03-08", "end": "2026-03-14"},
        prompt="What happened to this patient last week?",
        trigger="chat",
        submitted_by="doctor",
    )


def queue_request(patient: str = patient_id(1), night: str = "2026-03-14") -> TaskRequest:
    """A queue-level example with a dedup key; the queue itself does not know the templates."""
    return TaskRequest(
        template="alert_triage",
        params={"patient_id": patient, "night": night},
        prompt=f"Night {night} was flagged.",
        trigger="schedule",
        submitted_by="scheduler",
        dedup_key=f"alert_triage:{patient}:{night}",
    )


def task_row(conn: psycopg.Connection, task_id: int) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("SELECT * FROM tasks.task_runs WHERE task_id = %s", (task_id,)).fetchone()


def notifications(conn: psycopg.Connection) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("SELECT * FROM tasks.notifications ORDER BY notification_id").fetchall()
