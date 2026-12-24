from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import AwareDatetime

from app.api.dependencies import NewestValuesRepoDep, TelemetryServiceDep
from app.api.streaming import stream_as_ndjson
from app.api.telemetry_params import get_telemetry_tags
from app.schemas.telemetry import (
    NewestPointResponse,
    NewestPointsOfPatient,
    NewestPointsRequest,
    NewestPointsResponse,
    TelemetryCreate,
    TelemetryPointResponse,
    TelemetryRawPointResponse,
    TelemetryRawWindowResponse,
    TelemetryWindowResponse,
)
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT, TELEMETRY_MAX_LIMIT
from app.telemetry.types import TelemetryTags

router = APIRouter()


@router.head("/ready", status_code=204, include_in_schema=False)
async def telemetry_access_ready() -> Response:
    """The existing telemetry boundary authenticates this request before routing."""
    return Response(status_code=204)

MeasurementQuery = Annotated[str | None, Query(description="Optional Influx measurement name to read from.")]
BucketQuery = Annotated[str | None, Query(description="Optional Influx bucket override.")]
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


@router.post(
    "/",
    status_code=status.HTTP_201_CREATED,
    summary="Write one telemetry point",
    description="Persist one structured telemetry point into InfluxDB. "
    "This endpoint exists for testing and manual inspection. Normal writes should go through the ingestion service.",
)
async def record_telemetry(item_in: TelemetryCreate, service: TelemetryServiceDep):
    await service.record_telemetry(item_in)


@router.post(
    "/batch",
    status_code=status.HTTP_201_CREATED,
    summary="Write a telemetry batch",
    description="Persist multiple telemetry points into InfluxDB in a single request. "
    "This endpoint exists for testing and manual inspection. Normal writes should go through the ingestion service.",
)
async def record_telemetry_batch(items_in: list[TelemetryCreate], service: TelemetryServiceDep):
    await service.record_batch(items_in)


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
    description="Read structured telemetry items from a time window. Raw Influx rows are grouped in Python by "
    "timestamp, measurement, and tag set before they are returned. Follow up requests use `next_end` as the next "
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
    result = await service.read_window(measurement, start, end, tags, fields, limit, bucket)
    return TelemetryWindowResponse(
        items=[TelemetryPointResponse.model_validate(item) for item in result.items],
        has_more=result.has_more,
        next_end=result.next_end,
    )


@router.get(
    "/raw",
    response_model=TelemetryRawWindowResponse,
    summary="Read raw telemetry rows",
    description="Read raw telemetry rows from a time window. Each item represents one field row. "
    "Follow up requests use `next_end` as the next `end` until `has_more` is false. `limit` "
    "is a target lower bound and the response may include more rows to keep a boundary timestamp complete.",
)
async def read_telemetry_raw(
    service: TelemetryServiceDep,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    fields: FieldsQuery = None,
    start: StartQuery = None,
    end: EndQuery = None,
    limit: WindowLimitQuery = TELEMETRY_DEFAULT_LIMIT,
):
    result = await service.read_raw_window(measurement, start, end, tags, fields, limit, bucket)
    return TelemetryRawWindowResponse(
        items=[TelemetryRawPointResponse.model_validate(item) for item in result.items],
        has_more=result.has_more,
        next_end=result.next_end,
    )


@router.get(
    "/stream",
    summary="Stream structured telemetry",
    description="Stream structured telemetry items as NDJSON. Raw Influx rows are loaded in bounded time chunks, "
    "grouped in Python by timestamp, measurement, and tag set, and then emitted one structured item at a time. "
    "Omitting `limit` streams the full requested range.",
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
    return stream_as_ndjson(
        service.stream_structured(measurement, start, end, tags, fields, limit, bucket, max_points=max_points),
        TelemetryPointResponse,
    )


@router.get(
    "/raw/stream",
    summary="Stream raw telemetry rows",
    description="Stream raw telemetry rows as NDJSON. Each emitted item represents one field row. "
    "Omitting `limit` streams the full requested range.",
)
async def stream_telemetry_raw(
    service: TelemetryServiceDep,
    measurement: MeasurementQuery = None,
    bucket: BucketQuery = None,
    tags: Annotated[TelemetryTags | None, Depends(get_telemetry_tags)] = None,
    fields: FieldsQuery = None,
    start: StartQuery = None,
    end: EndQuery = None,
    limit: StreamLimitQuery = None,
):
    return stream_as_ndjson(
        service.stream_raw(measurement, start, end, tags, fields, limit, bucket), TelemetryRawPointResponse
    )
