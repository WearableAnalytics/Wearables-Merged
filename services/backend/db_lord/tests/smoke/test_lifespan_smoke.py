from unittest.mock import AsyncMock
from uuid import uuid7

import pytest
from sqlalchemy.exc import SQLAlchemyError
from starlette.testclient import TestClient

import app.main as main_module

pytestmark = pytest.mark.smoke


@pytest.fixture(autouse=True)
def clickhouse_settings(monkeypatch) -> None:
    monkeypatch.setattr(main_module.settings, "TELEMETRY_SCOPE_ID", uuid7())
    for name in ("CLICKHOUSE_URL", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD"):
        monkeypatch.setattr(main_module.settings, name, "http://clickhouse.invalid")


class _PgConnectionStub:
    async def exec_driver_sql(self, statement: str) -> None:
        assert statement == "SELECT 1"


class _PgBeginScopeStub:
    def __init__(self, connection: _PgConnectionStub) -> None:
        self._connection = connection

    async def __aenter__(self) -> _PgConnectionStub:
        return self._connection

    async def __aexit__(self, _exc_type, _exc, _tb) -> bool:
        return False


class _PgConnectScopeStub:
    def __init__(
        self,
        connection: _PgConnectionStub,
        *,
        should_fail: bool = False,
        failure: Exception | None = None,
    ) -> None:
        self._connection = connection
        self._should_fail = should_fail
        self._failure = failure

    async def __aenter__(self) -> _PgConnectionStub:
        if self._should_fail:
            raise self._failure or SQLAlchemyError("postgres unavailable")
        return self._connection

    async def __aexit__(self, _exc_type, _exc, _tb) -> bool:
        return False


class _PgEngineStub:
    def __init__(self, *, fail_connect: bool = False, connect_failure: Exception | None = None) -> None:
        self.connection = _PgConnectionStub()
        self.dispose = AsyncMock()
        self._fail_connect = fail_connect
        self._connect_failure = connect_failure

    def begin(self) -> _PgBeginScopeStub:
        return _PgBeginScopeStub(self.connection)

    def connect(self) -> _PgConnectScopeStub:
        return _PgConnectScopeStub(
            self.connection,
            should_fail=self._fail_connect,
            failure=self._connect_failure,
        )


def test_lifespan_startup_shutdown_and_probes_without_dependency_overrides(monkeypatch) -> None:
    main_app = main_module.create_app()
    assert main_app.dependency_overrides == {}

    pg_engine_stub = _PgEngineStub()
    clickhouse_probe = AsyncMock(return_value=True)

    monkeypatch.setattr(main_module, "pg_engine", pg_engine_stub)
    monkeypatch.setattr(main_module.ClickHouseTelemetryRepo, "ready", clickhouse_probe)

    with TestClient(main_app) as test_client:
        assert main_app.dependency_overrides == {}

        live_response = test_client.get("/livez")
        assert live_response.status_code == 200, live_response.text
        assert live_response.json() == {"status": "healthy"}

        ready_response = test_client.get("/readyz")
        assert ready_response.status_code == 200, ready_response.text
        assert ready_response.json() == {
            "status": "healthy",
            "postgres": True,
            "clickhouse": True,
        }

    pg_engine_stub.dispose.assert_awaited_once()

    assert main_app.dependency_overrides == {}


def test_readyz_returns_503_when_postgres_is_unavailable(monkeypatch) -> None:
    main_app = main_module.create_app()
    pg_engine_stub = _PgEngineStub(fail_connect=True)
    clickhouse_probe = AsyncMock(return_value=True)

    monkeypatch.setattr(main_module, "pg_engine", pg_engine_stub)
    monkeypatch.setattr(main_module.ClickHouseTelemetryRepo, "ready", clickhouse_probe)

    with TestClient(main_app) as test_client:
        response = test_client.get("/readyz")
        assert response.status_code == 503, response.text
        assert response.json() == {
            "status": "unhealthy",
            "postgres": False,
            "clickhouse": True,
        }


def test_readyz_returns_503_when_postgres_connect_raises_oserror(monkeypatch) -> None:
    main_app = main_module.create_app()
    pg_engine_stub = _PgEngineStub(fail_connect=True, connect_failure=OSError("connection refused"))
    clickhouse_probe = AsyncMock(return_value=True)

    monkeypatch.setattr(main_module, "pg_engine", pg_engine_stub)
    monkeypatch.setattr(main_module.ClickHouseTelemetryRepo, "ready", clickhouse_probe)

    with TestClient(main_app) as test_client:
        response = test_client.get("/readyz")
        assert response.status_code == 503, response.text
        assert response.json() == {
            "status": "unhealthy",
            "postgres": False,
            "clickhouse": True,
        }


def test_readyz_returns_503_when_clickhouse_probe_fails(monkeypatch) -> None:
    main_app = main_module.create_app()
    pg_engine_stub = _PgEngineStub()
    clickhouse_probe = AsyncMock(side_effect=[True, False])

    monkeypatch.setattr(main_module, "pg_engine", pg_engine_stub)
    monkeypatch.setattr(main_module.ClickHouseTelemetryRepo, "ready", clickhouse_probe)

    with TestClient(main_app) as test_client:
        response = test_client.get("/readyz")
        assert response.status_code == 503, response.text
        assert response.json() == {
            "status": "unhealthy",
            "postgres": True,
            "clickhouse": False,
        }


def test_readyz_returns_503_when_both_backends_are_unavailable(monkeypatch) -> None:
    main_app = main_module.create_app()
    pg_engine_stub = _PgEngineStub(fail_connect=True, connect_failure=OSError("connection refused"))
    clickhouse_probe = AsyncMock(side_effect=[True, False])

    monkeypatch.setattr(main_module, "pg_engine", pg_engine_stub)
    monkeypatch.setattr(main_module.ClickHouseTelemetryRepo, "ready", clickhouse_probe)

    with TestClient(main_app) as test_client:
        response = test_client.get("/readyz")
        assert response.status_code == 503, response.text
        assert response.json() == {
            "status": "unhealthy",
            "postgres": False,
            "clickhouse": False,
        }


def test_startup_requires_clickhouse_credentials(monkeypatch) -> None:
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_PASSWORD", "")
    monkeypatch.setattr(main_module, "pg_engine", _PgEngineStub())

    with pytest.raises(ValueError, match="requires a scope"), TestClient(main_module.create_app()):
        pass
