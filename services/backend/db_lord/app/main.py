import asyncio
import logging
import ssl
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi_pagination import add_pagination
from influxdb_client.rest import ApiException as InfluxApiException
from sqlalchemy.exc import IntegrityError, InvalidRequestError, OperationalError, SQLAlchemyError

from app.api.control_auth import ControlBoundary
from app.api.errors import (
    bad_request_handler,
    conflict_error_handler,
    duplicate_entity_handler,
    entity_not_found_handler,
    influx_api_exception_handler,
    postgres_integrity_error_handler,
    postgres_unavailable_handler,
    sqlalchemy_invalid_request_handler,
)
from app.api.legacy_boundary import LegacyBoundary
from app.api.routers import (
    api_tokens,
    cases,
    contexts,
    control,
    devices,
    fhir_mapping,
    graphql,
    patients,
    telemetry,
    wearables,
)
from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, DuplicateEntityError, EntityNotFoundError
from app.core.json_types import JsonObject
from app.db.clickhouse.telemetry import ClickHouseTelemetryRepo
from app.db.influx.client import create_influx_client
from app.db.influx.telemetry import TelemetryRepo
from app.db.postgres.engine import engine as pg_engine
from app.services.telemetry_service import TelemetryService

# There currently isnt any real logging implemented
logger = logging.getLogger(__name__)


def _max_graphql_db_concurrency() -> int:
    max_pool_capacity = max(1, settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)
    return max(1, min(settings.GRAPHQL_DB_MAX_CONCURRENCY, max_pool_capacity))


async def _probe_influx_http() -> bool:
    """custom ping cause InfluxDBClientAsync.ping() spams logs with stack traces
    instead of just returning False when influx is not reachable."""
    try:
        async with httpx.AsyncClient(timeout=settings.HEALTHCHECK_INFLUX_TIMEOUT_MS / 1000) as client:
            response = await client.get(f"{settings.INFLUX_URL.rstrip('/')}/ping")
        return response.is_success
    except httpx.HTTPError, OSError:
        return False


async def _wait_for_clickhouse(repo: ClickHouseTelemetryRepo, interval_seconds: float = 2.0) -> bool:
    """Poll until ClickHouse answers or the startup wait expires.

    ClickHouse may still be running its init scripts when db_lord starts.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.CLICKHOUSE_STARTUP_WAIT_SECONDS
    while True:
        if await repo.ready():
            return True
        if loop.time() + interval_seconds > deadline:
            return False
        logger.warning("ClickHouse is not ready yet; retrying in %ss.", interval_seconds)
        await asyncio.sleep(interval_seconds)


def _create_clickhouse_client(name: str, timeout_seconds: float) -> httpx.AsyncClient:
    if not settings.TELEMETRY_SCOPE_ID or not all(
        (
            settings.CLICKHOUSE_URL,
            settings.CLICKHOUSE_USER,
            settings.CLICKHOUSE_PASSWORD,
        )
    ):
        raise ValueError(f"{name} requires a scope and storage credentials")
    ca_file = settings.CLICKHOUSE_CA_FILE
    return httpx.AsyncClient(
        base_url=settings.CLICKHOUSE_URL,
        auth=(settings.CLICKHOUSE_USER, settings.CLICKHOUSE_PASSWORD),
        timeout=timeout_seconds,
        verify=ssl.create_default_context(cafile=ca_file) if ca_file else True,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    max_conn_per_pod = settings.WEB_CONCURRENCY * (settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)
    if max_conn_per_pod > settings.DB_POOL_WARN_THRESHOLD:
        logger.warning(
            "Configured DB pool budget is high for a single pod: workers=%s, pool_size=%s, max_overflow=%s, "
            "max_conn_per_pod=%s (warn_threshold=%s).",
            settings.WEB_CONCURRENCY,
            settings.DB_POOL_SIZE,
            settings.DB_MAX_OVERFLOW,
            max_conn_per_pod,
            settings.DB_POOL_WARN_THRESHOLD,
        )

    owns_telemetry_service = not hasattr(app.state, "telemetry_service")
    async with AsyncExitStack() as resources:
        if settings.TELEMETRY_STORAGE_BACKEND == "clickhouse":
            timeout_seconds = (settings.INFLUX_TIMEOUT_MS or 60_000) / 1_000
            client = await resources.enter_async_context(
                _create_clickhouse_client("ClickHouse telemetry", timeout_seconds)
            )
            async with pg_engine.begin() as conn:
                await conn.exec_driver_sql("SELECT 1")
            repo = ClickHouseTelemetryRepo(client, settings.TELEMETRY_SCOPE_ID)
            if not await _wait_for_clickhouse(repo):
                raise ConnectionError("Failed to query ClickHouse during startup.")
        else:
            influx_client = getattr(app.state, "influx_client", None)
            if influx_client is None:
                async with pg_engine.begin() as conn:
                    await conn.exec_driver_sql("SELECT 1")
                influx_client = create_influx_client()
                resources.push_async_callback(influx_client.close)
                if not await _probe_influx_http():
                    raise ConnectionError("Failed to ping to InfluxDB during startup.")
                app.state.influx_client = influx_client
                resources.callback(delattr, app.state, "influx_client")
            if owns_telemetry_service:
                repo = TelemetryRepo(influx_client)

        app.state.newest_values_repo = None
        if settings.NEWEST_VALUES_ENABLED:
            # Not checked here or in /readyz: without ClickHouse, only this route answers 503
            newest_client = await resources.enter_async_context(_create_clickhouse_client("NEWEST_VALUES_ENABLED", 12))
            app.state.newest_values_repo = ClickHouseTelemetryRepo(newest_client, settings.TELEMETRY_SCOPE_ID)

        if owns_telemetry_service:
            app.state.telemetry_service = TelemetryService(repo)
        app.state.graphql_db_semaphore = asyncio.Semaphore(_max_graphql_db_concurrency())
        try:
            yield
        finally:
            del app.state.graphql_db_semaphore
            if owns_telemetry_service:
                del app.state.telemetry_service
            await pg_engine.dispose()


async def _check_postgres_readiness() -> bool:
    try:
        async with asyncio.timeout(settings.HEALTHCHECK_DB_TIMEOUT_MS / 1000):
            async with pg_engine.connect() as conn:
                await conn.exec_driver_sql("SELECT 1")
        return True
    except TimeoutError, SQLAlchemyError, OSError:
        return False


async def _check_influx_readiness(request: Request) -> bool:
    if settings.TELEMETRY_STORAGE_BACKEND == "clickhouse":
        repo = request.app.state.telemetry_service.repo
        try:
            async with asyncio.timeout(settings.HEALTHCHECK_INFLUX_TIMEOUT_MS / 1000):
                return await repo.ready()
        except TimeoutError:
            return False
    client = getattr(request.app.state, "influx_client", None)
    if client is None:
        return False
    return await _probe_influx_http()


async def livez() -> JSONResponse:
    return JSONResponse(content={"status": "healthy"})


async def readyz(request: Request) -> JSONResponse:
    postgres_ok, influx_ok = await asyncio.gather(
        _check_postgres_readiness(),
        _check_influx_readiness(request),
    )
    all_ready = postgres_ok and influx_ok
    status_code = 200 if all_ready else 503
    payload: JsonObject = {
        "status": "healthy" if all_ready else "unhealthy",
        "postgres": postgres_ok,
        "influx": influx_ok,
    }
    return JSONResponse(status_code=status_code, content=payload)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Wearables Backend",
        lifespan=lifespan,
    )

    app.add_api_route("/livez", livez, methods=["GET"], tags=["health"])
    app.add_api_route("/readyz", readyz, methods=["GET"], tags=["health"])

    exception_handlers = (
        (EntityNotFoundError, entity_not_found_handler),
        (DuplicateEntityError, duplicate_entity_handler),
        (BadRequestError, bad_request_handler),
        (ConflictError, conflict_error_handler),
        (IntegrityError, postgres_integrity_error_handler),
        (OperationalError, postgres_unavailable_handler),
        (InvalidRequestError, sqlalchemy_invalid_request_handler),
        (InfluxApiException, influx_api_exception_handler),
    )

    # exception handler: Pylance complains, but afaik FastAPI guarantees these are called with matching exception types.
    for exc_type, handler in exception_handlers:
        app.add_exception_handler(exc_type, handler)  # type: ignore[arg-type]

    app.add_middleware(LegacyBoundary)
    app.add_middleware(ControlBoundary)
    app.include_router(control.router, prefix="/control", tags=["accounts"])

    app.include_router(patients.router, prefix="/patients", tags=["patients"])
    app.include_router(cases.router, prefix="/cases", tags=["cases"])
    app.include_router(devices.router, prefix="/devices", tags=["devices"])
    app.include_router(wearables.router, prefix="/wearables", tags=["wearables"])
    app.include_router(contexts.router, prefix="/contexts", tags=["contexts"])
    app.include_router(telemetry.router, prefix="/telemetry", tags=["telemetry"])
    app.include_router(fhir_mapping.router, prefix="/fhir-mappings", tags=["fhir-mappings"])
    app.include_router(api_tokens.router, prefix="/api-tokens", tags=["api-tokens"])
    app.include_router(graphql.router, prefix="/graphql", tags=["graphql"])
    # Account validation errors must not echo submitted identity or token hashes.
    from fastapi.exception_handlers import request_validation_exception_handler

    async def validation_error(request: Request, exc: RequestValidationError):
        path = request.scope.get("path", "")
        root = request.scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        if path.startswith("/control/"):
            return JSONResponse(
                {"detail": "CONTROL_INVALID_REQUEST"}, status_code=422, headers={"Cache-Control": "no-store"}
            )
        return await request_validation_exception_handler(request, exc)

    app.add_exception_handler(RequestValidationError, validation_error)
    add_pagination(app)
    return app


app = create_app()
