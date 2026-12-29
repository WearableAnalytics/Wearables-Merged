from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import orjson
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime

from app.api.dependencies import NewestValuesRepoDep, TelemetryServiceDep
from app.api.streaming import NDJSON_MEDIA_TYPE, cancel_when_client_leaves
from app.api.telemetry_params import get_telemetry_tags
from app.db.clickhouse.export import ExportFormat
from app.schemas.telemetry import (
    MeasurementResponse,
    NewestPointResponse,
    NewestPointsOfPatient,
    NewestPointsRequest,
    NewestPointsResponse,
    TelemetryWindowResponse,
)
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT, TELEMETRY_MAX_LIMIT
from app.telemetry.types import TelemetryTags

router = APIRouter()

EXPORT_MEDIA_TYPES = {"csv": "text/csv", "parquet": "application/vnd.apache.parquet"}


@router.head("/ready", status_code=204, include_in_schema=False)
async def telemetry_access_ready() -> Response:
    """The existing telemetry boundary authenticates this request before routing."""
    return Response(status_code=204)


MeasurementQuery = Annotated[str | None, Query(description="Optional measurement name to read from.")]
BucketQuery = Annotated[str | None, Query(description="Optional dataset alias to read from.")]
StartQuery = Annotated[AwareDatetime | None, Query(description="Inclusive lower bound for the telemetry time range.")]
EndQuery = Annotated[AwareDatetime | None, Query(description="Exclusive upper bound for the telemetry time range.")]
FieldsQuery = Annotated[list[str] | None, Query(description="Optional field filter.", examples=["heart_rate", "spo2"])]
WindowLimitQuery = Annotated[
    int,
    Query(
        ge=1,
        le=TELEMETRY_MAX_LIMIT,
        description="Target number of items to return from the requested time window.",
    ),
]
StreamLimitQuery = Annotated[
    int | None,
    Query(
        ge=1,
        le=TELEMETRY_MAX_LIMIT,
        description="Optional hard cap for streamed items. Omit to stream the full requested range.",
    ),
]
MaxPointsQuery = Annotated[
    int | None,
    Query(
        ge=200,
        le=5000,
        description="Optional target max points per dense series for SQL min-max downsampling (ClickHouse).",
    ),
]


@router.get(
    "/measurements",
    response_model=list[MeasurementResponse],
    summary="List measurements",
    description="Returns every measurement with its field names, tag names, data sources and time range.",
)
async def list_measurements(
    service: TelemetryServiceDep,
    bucket: BucketQuery = None,
    patient_id: Annotated[UUID | None, Query(description="Only measurements of this patient.")] = None,
):
    return await service.measurements(bucket, patient_id=patient_id)


@router.get(
    "/latest",
    summary="Find newest telemetry timestamp",
    description="Returns the newest timestamp matching the provided filters using a single index/aggregate query "
    "without loading measurement rows.",
)
async def read_latest_telemetry_timestamp(
    service: TelemetryServiceDep,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    start: StartQuery = None,
    end: EndQuery = None,
):
    latest = await service.latest_timestamp(measurement, start, end, tags, bucket)
    return {"latest_timestamp": latest.isoformat() if latest is not None else None}


@router.post(
    "/newest",
    response_model=NewestPointsResponse,
    response_model_exclude_none=True,
    summary="Newest vitals of several patients",
    description="Newest point of the last 7 days per patient, vital and source, read from ClickHouse. "
    "404 unless NEWEST_VALUES_ENABLED is set.",
)
async def read_newest_points(request: NewestPointsRequest, repo: NewestValuesRepoDep):
    now = datetime.now(UTC)
    points = await repo.newest_points(request.patient_ids, now)
    return NewestPointsResponse(
        generated_at=now,
        patients=[
            NewestPointsOfPatient(
                patient_id=patient_id,
                items=[NewestPointResponse.model_validate(item) for item in points.get(patient_id, [])],
            )
            for patient_id in request.patient_ids
        ],
    )


@router.get(
    "/",
    response_model=TelemetryWindowResponse,
    summary="Read structured telemetry",
    description="Read structured telemetry items from a time window. "
    "Follow up requests use `next_end` as the next "
    "`end` until `has_more` is false. `limit` is a target lower bound and the response may include more items to "
    "keep a boundary timestamp complete.",
)
async def read_telemetry(
    service: TelemetryServiceDep,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    fields: FieldsQuery = None,
    start: StartQuery = None,
    end: EndQuery = None,
    limit: WindowLimitQuery = TELEMETRY_DEFAULT_LIMIT,
):
    # The readings are JSON already, so the page is put together without decoding them.
    page = await service.read_lines(measurement, start, end, tags, fields, limit, bucket)
    rest = orjson.dumps({"has_more": page.has_more, "next_end": page.next_end}, option=orjson.OPT_UTC_Z)
    return Response(b'{"items":[' + b",".join(page.items) + b"]," + rest[1:], media_type="application/json")


@router.get(
    "/export.{file_format}",
    summary="Export telemetry as a file",
    description="Returns all matching readings as one CSV or Parquet file that ClickHouse writes, ordered by patient, "
    "measurement and time. A reading that was sent more than once appears once. The response starts when the file is "
    "complete. One export runs at a time; others wait briefly and then get a 503.",
)
async def export_telemetry(
    request: Request,
    service: TelemetryServiceDep,
    file_format: ExportFormat,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    start: StartQuery = None,
    end: EndQuery = None,
):
    content = await cancel_when_client_leaves(
        request, service.export(file_format, measurement, start, end, tags, bucket)
    )
    return StreamingResponse(content, media_type=EXPORT_MEDIA_TYPES[file_format])


@router.get(
    "/stream",
    summary="Stream structured telemetry",
    description="Stream structured telemetry items as NDJSON. Points are read in bounded time "
    "chunks, newest first. "
    "Omitting `limit` streams the full requested range. With `max_points`, momentary series such as heart rate are "
    "reduced to the lowest and highest reading per time step and come first; all other readings follow in full.",
)
async def stream_telemetry(
    service: TelemetryServiceDep,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    fields: FieldsQuery = None,
    start: StartQuery = None,
    end: EndQuery = None,
    limit: StreamLimitQuery = None,
    max_points: MaxPointsQuery = None,
):
    # ClickHouse builds the lines, so they are passed on without decoding them.
    lines = service.stream_lines(measurement, start, end, tags, fields, limit, bucket, max_points=max_points)
    return StreamingResponse(lines, media_type=NDJSON_MEDIA_TYPE)
