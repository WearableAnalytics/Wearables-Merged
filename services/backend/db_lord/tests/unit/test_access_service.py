"""Unit tests for AccessService and Grafana access view SQL."""

import importlib.util
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.exceptions import ConflictError, EntityNotFoundError
from app.db.postgres.orm import ControlAudit
from app.schemas.access import AccessGroupCreate, AccessGroupUpdate, PatientGrantCreate
from app.services.access_service import AccessService, _format_patient_name

pytestmark = pytest.mark.anyio

sqlite3.register_adapter(UUID, str)
sqlite3.register_adapter(datetime, lambda value: value.isoformat())

MIGRATION_PATH = (
    Path(__file__).resolve().parents[2] / "alembic" / "versions" / "2027-01-02_patient_group_access.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("patient_group_access_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def access_session() -> AsyncSession:
    """Create an in-memory SQLite session with attached public/telemetry schemas."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record):
        dbapi_connection.isolation_level = None
        dbapi_connection.create_function("now", 0, lambda: datetime.now(UTC).isoformat())
        dbapi_connection.create_function("statement_timestamp", 0, lambda: datetime.now(UTC).isoformat())
        dbapi_connection.create_function("gen_random_uuid", 0, lambda: str(uuid4()))
        cursor = dbapi_connection.cursor()
        cursor.execute("ATTACH DATABASE ':memory:' AS public")
        cursor.execute("ATTACH DATABASE ':memory:' AS telemetry")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _begin_sqlite(conn):
        conn.exec_driver_sql("BEGIN")

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: ControlAudit.__table__.create(sync_conn, checkfirst=True))
        await conn.execute(
            text(
                """
                CREATE TABLE public.patients (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE public.control_users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT,
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    roles TEXT,
                    status TEXT NOT NULL DEFAULT 'pending'
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.scope (
                    id TEXT PRIMARY KEY DEFAULT (gen_random_uuid()),
                    code TEXT NOT NULL UNIQUE
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.subject (
                    scope_id TEXT NOT NULL,
                    subject_key TEXT NOT NULL DEFAULT (gen_random_uuid()),
                    patient_id TEXT NOT NULL,
                    PRIMARY KEY (scope_id, subject_key),
                    UNIQUE (scope_id, patient_id)
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.grafana_access_policy (
                    scope_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'patient_grants'
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.dashboard_grant (
                    user_id TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    subject_key TEXT NOT NULL,
                    granted_by TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (now()),
                    expires_at TEXT,
                    revoked_at TEXT,
                    PRIMARY KEY (user_id, scope_id, subject_key)
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.access_group (
                    id TEXT PRIMARY KEY DEFAULT (gen_random_uuid()),
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    created_by TEXT,
                    created_at TEXT NOT NULL DEFAULT (now())
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.access_group_member (
                    group_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    added_by TEXT,
                    created_at TEXT NOT NULL DEFAULT (now()),
                    PRIMARY KEY (group_id, user_id)
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE telemetry.access_group_patient (
                    group_id TEXT NOT NULL,
                    patient_id TEXT NOT NULL,
                    added_by TEXT,
                    created_at TEXT NOT NULL DEFAULT (now()),
                    PRIMARY KEY (group_id, patient_id)
                )
                """
            )
        )

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session

    await engine.dispose()


async def _seed_user(
    session: AsyncSession,
    *,
    email: str,
    name: str | None = None,
    status: str = "approved",
    is_admin: bool = False,
) -> UUID:
    user_id = uuid4()
    async with session.begin():
        await session.execute(
            text(
                """
                INSERT INTO public.control_users (id, email, name, is_admin, roles, status)
                VALUES (:id, :email, :name, :is_admin, NULL, :status)
                """
            ),
            {
                "id": str(user_id),
                "email": email,
                "name": name,
                "is_admin": 1 if is_admin else 0,
                "status": status,
            },
        )
    return user_id


async def _seed_patient(session: AsyncSession, *, name: str) -> UUID:
    patient_id = uuid4()
    async with session.begin():
        await session.execute(
            text("INSERT INTO public.patients (id, name) VALUES (:id, :name)"),
            {"id": str(patient_id), "name": name},
        )
    return patient_id


def test_format_patient_name():
    pid = uuid4()
    assert _format_patient_name("  Ada Lovelace  ", pid) == "Ada Lovelace"
    assert _format_patient_name("   ", pid) == str(pid)
    assert _format_patient_name(None, pid) == str(pid)


async def test_configured_telemetry_scope_id_scopes_policy_and_grants(access_session, monkeypatch):
    configured_scope = uuid4()
    other_scope = uuid4()
    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", configured_scope)

    admin_id = await _seed_user(access_session, email="admin@example.test", name="Admin", is_admin=True)
    staff_id = await _seed_user(access_session, email="staff@example.test", name="Staff")
    patient_a = await _seed_patient(access_session, name="Zara Patient")
    patient_b = await _seed_patient(access_session, name="Alpha Patient")

    # Seed another scope with approved_staff mode and a grant to prove isolation
    other_subject = uuid4()
    async with access_session.begin():
        await access_session.execute(
            text("INSERT INTO telemetry.scope (id, code) VALUES (:id, 'legacy')"),
            {"id": str(other_scope)},
        )
        await access_session.execute(
            text("INSERT INTO telemetry.grafana_access_policy (scope_id, mode) VALUES (:id, 'approved_staff')"),
            {"id": str(other_scope)},
        )
        await access_session.execute(
            text("INSERT INTO telemetry.subject (scope_id, subject_key, patient_id) VALUES (:s, :sk, :p)"),
            {"s": str(other_scope), "sk": str(other_subject), "p": str(patient_b)},
        )
        await access_session.execute(
            text(
                """
                INSERT INTO telemetry.dashboard_grant (user_id, scope_id, subject_key, granted_by, created_at)
                VALUES (:u, :s, :sk, :g, :c)
                """
            ),
            {
                "u": str(staff_id),
                "s": str(other_scope),
                "sk": str(other_subject),
                "g": str(admin_id),
                "c": datetime.now(UTC).isoformat(),
            },
        )

    svc = AccessService(access_session)

    # Configured scope does not yet have a policy row -> defaults to patient_grants (ignores other_scope)
    policy = await svc.get_policy()
    assert policy.mode == "patient_grants"
    assert (await svc.list_grants()).grants == []

    # Setting policy creates scope/policy for configured_scope without touching other_scope
    updated = await svc.set_policy("approved_staff", actor_id=admin_id)
    assert updated.mode == "approved_staff"
    assert (await svc.get_policy()).mode == "approved_staff"
    updated = await svc.set_policy("patient_grants", actor_id=admin_id)
    assert updated.mode == "patient_grants"
    assert (await svc.get_policy()).mode == "patient_grants"

    async with access_session.begin():
        scope_row = (
            await access_session.execute(
                text("SELECT id FROM telemetry.scope WHERE id = :id"),
                {"id": str(configured_scope)},
            )
        ).first()
    assert scope_row is not None

    # Create grant uses p.name and writes into configured_scope
    future = datetime.now(UTC) + timedelta(hours=2)
    created = await svc.create_grant(
        PatientGrantCreate(user_id=staff_id, patient_id=patient_a, granted_by=admin_id, expires_at=future)
    )
    assert created.patient_name == "Zara Patient"
    assert created.user_email == "staff@example.test"

    # list_grants returns only configured_scope grants
    grants = (await svc.list_grants()).grants
    assert len(grants) == 1
    assert grants[0].patient_id == patient_a
    assert grants[0].patient_name == "Zara Patient"

    # get_user_patient_access returns only configured_scope direct grants (ignores other_scope)
    access = await svc.get_user_patient_access(staff_id)
    assert access.mode == "patient_grants"
    assert access.unrestricted is False
    assert access.patient_ids == [patient_a]

    # Revoking patient_b (only in other_scope) raises EntityNotFoundError
    with pytest.raises(EntityNotFoundError):
        await svc.revoke_grant(staff_id, patient_b, actor_id=admin_id)

    # Revoking patient_a succeeds
    await svc.revoke_grant(staff_id, patient_a, actor_id=admin_id)
    assert (await svc.list_grants()).grants == []


async def test_pending_and_denied_users_rejected_for_grants_and_groups(access_session, monkeypatch):
    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", uuid4())
    admin_id = await _seed_user(access_session, email="admin@example.test", is_admin=True)
    pending_id = await _seed_user(access_session, email="pending@example.test", status="pending")
    denied_id = await _seed_user(access_session, email="denied@example.test", status="denied")
    patient_id = await _seed_patient(access_session, name="Patient One")

    svc = AccessService(access_session)
    group = await svc.create_group(AccessGroupCreate(name="Ward A", description="Test ward", actor_id=admin_id))

    for blocked_id in (pending_id, denied_id):
        with pytest.raises(HTTPException) as grant_exc:
            await svc.create_grant(PatientGrantCreate(user_id=blocked_id, patient_id=patient_id, granted_by=admin_id))
        assert grant_exc.value.status_code == 422

        with pytest.raises(HTTPException) as member_exc:
            await svc.add_group_member(group.id, blocked_id, actor_id=admin_id)
        assert member_exc.value.status_code == 422


async def test_groups_use_patient_name_include_member_status_and_single_group_update(access_session, monkeypatch):
    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", uuid4())
    admin_id = await _seed_user(access_session, email="admin@example.test", name="Admin", is_admin=True)
    staff_id = await _seed_user(access_session, email="clinician@example.test", name="Dr. Smith")
    patient_b = await _seed_patient(access_session, name="Beta Patient")
    patient_a = await _seed_patient(access_session, name="Alpha Patient")

    svc = AccessService(access_session)
    group1 = await svc.create_group(AccessGroupCreate(name="Cardiology", description="Heart team", actor_id=admin_id))
    await svc.create_group(AccessGroupCreate(name="Neurology", description="Brain team", actor_id=admin_id))

    # Duplicate name returns ConflictError
    with pytest.raises(ConflictError):
        await svc.create_group(AccessGroupCreate(name="Cardiology", actor_id=admin_id))

    await svc.add_group_member(group1.id, staff_id, actor_id=admin_id)
    await svc.add_group_patient(group1.id, patient_b, actor_id=admin_id)
    await svc.add_group_patient(group1.id, patient_a, actor_id=admin_id)

    # Simulate user later becoming denied -> list_groups exposes u.status
    async with access_session.begin():
        await access_session.execute(
            text("UPDATE public.control_users SET status = 'denied' WHERE id = :id"),
            {"id": str(staff_id)},
        )

    groups = (await svc.list_groups()).groups
    assert len(groups) == 2
    cardiology = next(g for g in groups if g.id == group1.id)
    assert [p.name for p in cardiology.patients] == ["Alpha Patient", "Beta Patient"]
    assert len(cardiology.members) == 1
    assert cardiology.members[0].status == "denied"

    # update_group fetches only the updated group without calling list_groups
    monkeypatch.setattr(svc, "list_groups", AsyncMock(side_effect=AssertionError("list_groups must not be called")))
    updated = await svc.update_group(
        group1.id,
        AccessGroupUpdate(name="Cardiology Updated", description="Updated desc", actor_id=admin_id),
    )
    assert updated.id == group1.id
    assert updated.name == "Cardiology Updated"
    assert updated.description == "Updated desc"
    assert [p.name for p in updated.patients] == ["Alpha Patient", "Beta Patient"]
    assert updated.members[0].status == "denied"


async def test_create_grant_rejects_expires_at_on_postgres_clock_skew():
    """Verify expires_at is validated against Postgres transaction now() to avoid CHECK violations."""
    db_now = datetime.now(UTC) + timedelta(seconds=30)
    skewed_expires_at = datetime.now(UTC) + timedelta(seconds=10)

    class _ScalarResult:
        def __init__(self, value):
            self._value = value

        def scalar_one(self):
            return self._value

    class _FakePostgresSession:
        def __init__(self):
            self.executed: list[str] = []

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        @asynccontextmanager
        async def begin(self):
            yield

        async def execute(self, statement, _params=None):
            sql = str(statement)
            self.executed.append(sql)
            if "SELECT now()" in sql:
                return _ScalarResult(db_now)
            return _ScalarResult(None)

    fake_db = _FakePostgresSession()
    svc = AccessService(fake_db)  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc_info:
        await svc.create_grant(
            PatientGrantCreate(
                user_id=uuid4(),
                patient_id=uuid4(),
                granted_by=uuid4(),
                expires_at=skewed_expires_at,
            )
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "EXPIRES_AT_MUST_BE_IN_FUTURE"
    assert any("SET LOCAL lock_timeout" in sql for sql in fake_db.executed)
    assert any("SET LOCAL statement_timeout" in sql for sql in fake_db.executed)
    assert any("SELECT now()" in sql for sql in fake_db.executed)


async def test_grafana_grants_view_includes_approved_admins_only(access_session):
    migration = _load_migration_module()
    scope_id = uuid4()
    subject_key = uuid4()
    patient_id = await _seed_patient(access_session, name="Patient View Test")
    approved_admin = await _seed_user(access_session, email="admin-ok@example.test", status="approved", is_admin=True)
    pending_admin = await _seed_user(access_session, email="admin-pend@example.test", status="pending", is_admin=True)
    denied_admin = await _seed_user(access_session, email="admin-deny@example.test", status="denied", is_admin=True)
    regular_user = await _seed_user(access_session, email="user@example.test", status="approved", is_admin=False)

    async with access_session.begin():
        await access_session.execute(
            text("INSERT INTO telemetry.scope (id, code) VALUES (:id, 'wearables')"),
            {"id": str(scope_id)},
        )
        await access_session.execute(
            text("INSERT INTO telemetry.subject (scope_id, subject_key, patient_id) VALUES (:s, :sk, :p)"),
            {"s": str(scope_id), "sk": str(subject_key), "p": str(patient_id)},
        )
        rows = (
            await access_session.execute(text(migration.GRAFANA_GRANTS_WITH_GROUPS))
        ).all()

    assert rows == [(str(approved_admin), str(scope_id), str(subject_key))]
    assert str(pending_admin) not in {r[0] for r in rows}
    assert str(denied_admin) not in {r[0] for r in rows}
    assert str(regular_user) not in {r[0] for r in rows}
