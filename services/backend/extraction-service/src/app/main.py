from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Coroutine
from contextlib import aclosing, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from .bundle import BundleResponse, write_bundle
from .clients import create_db_lord_client
from .db_lord_api import DbLordApi
from .fhir import ObservationBuilder
from .points import iter_readings, read_page
from .reconciliation import Mode, bounded_readings, reconcile
from .schemas import MeasurementPage, MeasurementType
from .settings import settings

logger = logging.getLogger(__name__)

# The BFF waits 300 seconds for a response to start.
FHIR_EXPORT_SECONDS = 270
# Part of the time above.
FHIR_QUEUE_SECONDS = 120
# Several large exports at once need more memory than ClickHouse gives db_lord.
fhir_export_slot = asyncio.Semaphore(1)

PLATFORM_NAME = "Charité Wearables platform"
DOCS_TITLE = f"Extraction API | {PLATFORM_NAME}"
# Inlined so the docs pages show the platform's W mark without another authenticated request.
FAVICON_URL = "data:image/png;base64," + base64.b64encode(
    (Path(__file__).parent / "static" / "favicon-32.png").read_bytes()
).decode()

DESCRIPTION = """
Export wearable measurements stored on the Charité Wearables platform.

**Authentication.** The API is served by the platform at `/api/extraction`.
Either be logged in to the web app as a researcher or admin (the session cookie is sent
automatically, also from this page), or create a personal API token on the web app's
*API Access* page and send it as `Authorization: Bearer <token>`.

**Time range.** `start` defaults to 2020-01-01, so omitting it exports all data.
`end` is exclusive. Times without a timezone are read as UTC.

**Patients.** `patient_id` is the db-lord patient id (the id the app syncs with).
Repeated copies of the same reading are removed from every response.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = create_db_lord_client()
    app.state.db_lord_client = client
    try:
        yield
    finally:
        await client.aclose()


app = FastAPI(
    title=DOCS_TITLE,
    version="0.2.0",
    description=DESCRIPTION,
    lifespan=lifespan,
    root_path=settings.root_path,
    docs_url=None,
    redoc_url=None,
)


def custom_openapi() -> dict:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    # Documents the BFF's auth so Swagger UI offers an "Authorize" button for the token.
    schema.setdefault("components", {})["securitySchemes"] = {
        "researcherToken": {
            "type": "http",
            "scheme": "bearer",
            "description": "Personal API token from the web app's API Access page (starts with wrt_).",
        },
        "session": {"type": "apiKey", "in": "cookie", "name": "jwt", "description": "Web app login session."},
    }
    schema["security"] = [{"researcherToken": []}, {"session": []}]
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


@app.exception_handler(httpx.HTTPError)
async def db_lord_failed(request: Request, error: httpx.HTTPError) -> JSONResponse:
    # The error text can hold the db_lord URL with the patient id, so only its type is logged.
    logger.warning("db_lord_request_failed: %s", type(error).__name__)
    return JSONResponse({"detail": "Telemetry unavailable"}, status_code=503)


def openapi_url(request: Request) -> str:
    return request.scope.get("root_path", "").rstrip("/") + app.openapi_url


@app.get("/docs", include_in_schema=False)
async def swagger_ui(request: Request) -> HTMLResponse:
    return get_swagger_ui_html(openapi_url=openapi_url(request), title=DOCS_TITLE, swagger_favicon_url=FAVICON_URL)


@app.get("/redoc", include_in_schema=False)
async def redoc(request: Request) -> HTMLResponse:
    return get_redoc_html(openapi_url=openapi_url(request), title=DOCS_TITLE, redoc_favicon_url=FAVICON_URL)


def get_db_lord_api(request: Request) -> DbLordApi:
    return DbLordApi(request.app.state.db_lord_client)


DbLordDep = Annotated[DbLordApi, Depends(get_db_lord_api)]


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class ReadingFilter:
    def __init__(
        self,
        measurement: Annotated[
            str | None,
            Query(description="Measurement type, see `/v1/measurements/types`. Omit for all types."),
        ] = None,
        patient_id: Annotated[str | None, Query(description="db-lord patient id. Omit for all patients.")] = None,
        start: Annotated[
            datetime | None, Query(description="Inclusive start. Defaults to 2020-01-01T00:00:00Z.")
        ] = None,
        end: Annotated[datetime | None, Query(description="Exclusive end. Defaults to now.")] = None,
        source_key: Annotated[
            str | None, Query(min_length=1, max_length=64, description="One source-key from the source policy view.")
        ] = None,
    ):
        self.measurement = measurement or None
        self.patient_id = patient_id or None
        self.start = as_utc(start) or settings.default_start
        self.end = as_utc(end)
        self.source_key = source_key
        if self.end is not None and self.start >= self.end:
            raise HTTPException(status_code=422, detail="start must be before end")

    def readings(self, api: DbLordApi):
        return iter_readings(
            api, measurement=self.measurement, start=self.start, end=self.end, patient_id=self.patient_id,
            source_key=self.source_key,
        )


@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}


@app.get("/ready", include_in_schema=False)
async def ready(api: DbLordDep):
    if not await api.has_telemetry_access():
        raise HTTPException(503, "Telemetry access unavailable")
    return {"status": "ok"}


@app.get("/v1/measurements/reconciled", tags=["measurements"],
         summary="Compare sources or select one source for a measurement")
async def get_reconciled_measurements(
    api: DbLordDep,
    patient_id: Annotated[str, Query(min_length=1, max_length=128)],
    measurement: Annotated[str, Query(min_length=1, max_length=128)],
    start: datetime,
    end: datetime,
    mode: Mode = "separate",
    source_key: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    source_priority: Annotated[list[str] | None, Query(max_length=32)] = None,
):
    points = await bounded_readings(api, patient_id=patient_id, measurement=measurement, start=start, end=end)
    return reconcile(points, measurement=measurement, start=start, end=end, mode=mode,
                     source_key=source_key, priorities=source_priority)


@app.get(
    "/v1/measurements/types",
    response_model=list[MeasurementType],
    tags=["measurements"],
    summary="List measurement types",
)
async def list_measurement_types(api: DbLordDep):
    measurements = await api.list_measurements()
    return [
        MeasurementType(
            measurement=m["measurement"],
            field_keys=[f for f in m["field_keys"] if f != "t_ingested"],
        )
        for m in measurements
    ]


@app.get(
    "/v1/measurements",
    response_model=MeasurementPage,
    tags=["measurements"],
    summary="Read measurements page by page",
    description="Newest readings first. Pass `next_end` as `end` to get the next page until `has_more` is false. "
    "A page can hold slightly more than `limit` readings so that no timestamp is split across pages.",
)
async def get_measurements(
    filters: Annotated[ReadingFilter, Depends()],
    api: DbLordDep,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 1000,
):
    async with aclosing(filters.readings(api)) as readings:
        return await read_page(readings, limit)


async def cancel_when_client_leaves(
    request: Request, work: Coroutine[Any, Any, StreamingResponse]
) -> StreamingResponse:
    """Stop the work when the client disconnects. FastAPI itself only notices that once a response has started."""
    task = asyncio.create_task(work)

    async def watch() -> None:
        while not await request.is_disconnected():
            await asyncio.sleep(1)
        task.cancel()

    watcher = asyncio.create_task(watch())
    try:
        return await task
    except asyncio.CancelledError as error:
        current = asyncio.current_task()
        if current and current.cancelling():
            raise
        raise HTTPException(499, "The client closed the request") from error
    finally:
        watcher.cancel()


async def export_file(filters: ReadingFilter, api: DbLordApi, file_format: str) -> StreamingResponse:
    """Pass on a file that ClickHouse writes, without reading it here."""
    try:
        file = await api.open_export(
            file_format, measurement=filters.measurement, start=filters.start, end=filters.end,
            patient_id=filters.patient_id, source_key=filters.source_key,
        )
    except httpx.HTTPError as error:
        raise HTTPException(503, "Telemetry export unavailable") from error
    if not file.is_success:
        await file.aread()
        await file.aclose()
        busy = file.status_code == 503 and file.json().get("code") == "telemetry_busy"
        raise HTTPException(503, file.json()["detail"] if busy else "Telemetry export unavailable")

    async def content() -> AsyncIterator[bytes]:
        async with aclosing(file):
            async for data in file.aiter_bytes():
                yield data

    return StreamingResponse(
        content(),
        media_type=file.headers["content-type"],
        headers={"Content-Disposition": f'attachment; filename="measurements.{file_format}"'},
    )


EXPORT_DESCRIPTION = (
    "All matching readings, ordered by patient, measurement and time. The download starts when the file is complete. "
    "One export runs at a time; if another one takes too long, the answer is 503 and you can try again later. "
    "The import's own `ingestion_*` fields are left out; `/v1/measurements` returns them. "
)


@app.get(
    "/v1/measurements/export.csv",
    tags=["export"],
    summary="Export measurements as CSV",
    description=EXPORT_DESCRIPTION + "`fields` holds any extra fields as JSON.",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}}, "description": "CSV file"}},
)
async def export_measurements_csv(request: Request, filters: Annotated[ReadingFilter, Depends()], api: DbLordDep):
    return await cancel_when_client_leaves(request, export_file(filters, api, "csv"))


@app.get(
    "/v1/measurements/export.parquet",
    tags=["export"],
    summary="Export measurements as Parquet",
    description=EXPORT_DESCRIPTION + "Smaller than CSV and quicker to load in Python or R. `value` is a number; a "
    "value that is not a number is in `fields`, which holds any extra fields as JSON.",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/vnd.apache.parquet": {}}, "description": "Parquet file"}},
)
async def export_measurements_parquet(request: Request, filters: Annotated[ReadingFilter, Depends()], api: DbLordDep):
    return await cancel_when_client_leaves(request, export_file(filters, api, "parquet"))


@asynccontextmanager
async def only_fhir_export() -> AsyncGenerator[None]:
    try:
        async with asyncio.timeout(FHIR_QUEUE_SECONDS):
            await fhir_export_slot.acquire()
    except TimeoutError as error:
        raise HTTPException(503, "Another export is still running. Try again in a few minutes.") from error
    try:
        yield
    finally:
        fhir_export_slot.release()


async def export_bundle(filters: ReadingFilter, api: DbLordApi) -> BundleResponse:
    try:
        async with (
            asyncio.timeout(FHIR_EXPORT_SECONDS),
            only_fhir_export(),
            aclosing(filters.readings(api)) as readings,
        ):
            file = await write_bundle(readings, ObservationBuilder(api))
    except TimeoutError as error:
        raise HTTPException(504, "The FHIR export took too long. Use a shorter time range or one patient") from error
    except httpx.HTTPError as error:
        raise HTTPException(503, "Telemetry export unavailable") from error

    return BundleResponse(
        file,
        headers={"Content-Disposition": 'attachment; filename="measurements.fhir.json"'},
    )


@app.get(
    "/v1/measurements/export.fhir",
    tags=["export"],
    summary="Export measurements as a FHIR Bundle",
    description="A FHIR R4 `collection` Bundle with one Observation per reading, newest first. Readings whose type has "
    "no FHIR mapping are left out. The download starts when the file is complete. One FHIR export runs at a time; "
    f"after {FHIR_QUEUE_SECONDS} seconds of waiting for another one, the answer is 503 and you can try again later. An "
    f"export that takes longer than {FHIR_EXPORT_SECONDS} seconds, including the wait, is stopped with a 504; request "
    "a shorter time range or one patient then.",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/fhir+json": {}}, "description": "FHIR Bundle"}},
)
async def export_measurements_fhir(request: Request, filters: Annotated[ReadingFilter, Depends()], api: DbLordDep):
    return await cancel_when_client_leaves(request, export_bundle(filters, api))
