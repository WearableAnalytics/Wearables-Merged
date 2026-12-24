"""Reading telemetry for the export endpoints: patient filtering and de-duplication."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TypeVar

import httpx

from .db_lord_api import DbLordApi
from .schemas import INGESTION_FIELDS, MeasurementPage, MeasurementPoint, TelemetryPoint
from .settings import settings

T = TypeVar("T")


def reading_key(point: TelemetryPoint) -> tuple:
    """Identity of a reading, ignoring how it was ingested.

    The same reading re-sent by the app is stored once per Telegraf pod that ingested it
    (different `host` tag and `t_ingested`), so those are left out of the key.
    """
    fields = {k: v for k, v in point.fields.items() if k not in INGESTION_FIELDS}
    record = fields.get("source_record_id")
    source = point.tags.get("source-key", "legacy")
    if record and source != "legacy":
        identity = json.dumps([source, record, point.fields.get("value"), point.tags.get("valueUnit"),
                               point.fields.get("period_start"), point.fields.get("period_end")], default=str)
        return (point.measurement, point.patient_id, identity)
    source = (source, fields.get("source_platform"), fields.get("source_id"), fields.get("source_device_id"))
    return (point.measurement, point.patient_id, source, json.dumps(fields, sort_keys=True, default=str))


async def dedupe(points: AsyncIterator[TelemetryPoint]) -> AsyncIterator[TelemetryPoint]:
    """Drop repeated readings. Expects input sorted by timestamp, so copies are adjacent."""
    current_ts: datetime | None = None
    seen: set[tuple] = set()
    async for point in points:
        if point.timestamp != current_ts:
            current_ts = point.timestamp
            seen = set()
        key = reading_key(point)
        if key in seen:
            continue
        seen.add(key)
        yield point


async def _retry(read: Callable[[], Awaitable[T]], attempts: int = 3) -> T:
    """Repeat a bounded read. A long export makes many requests, and db_lord can close
    a pooled keep-alive connection just as it is reused."""
    for attempt in range(attempts):
        try:
            return await read()
        except (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadError):
            if attempt == attempts - 1:
                raise
    raise AssertionError("unreachable")


async def _read_all(api: DbLordApi, **query) -> list[TelemetryPoint]:
    async with aclosing(api.stream_telemetry(**query)) as stream:
        return [point async for point in stream]


async def _patient_points(
    api: DbLordApi, *, measurement: str | None, start: datetime, end: datetime | None, patient_id: str
) -> AsyncIterator[TelemetryPoint]:
    """Walks back from `end` in windows. Each is read completely before it is passed on, so a
    slow download does not hold a db_lord query open."""
    query = {"measurement": measurement, "patient_id": patient_id}
    window_end = end or datetime.now(UTC)
    while window_end > start:
        window_start = max(start, window_end - settings.patient_window)
        points = await _retry(partial(_read_all, api, **query, start=window_start, end=window_end))
        for point in points:
            yield point
        window_end = window_start
        if not points and window_end > start:
            # Continue at the next older reading instead of asking for every empty window.
            latest = await _retry(partial(api.latest_timestamp, **query, start=start, end=window_end))
            if latest is None:
                return
            window_end = latest + timedelta(microseconds=1)


async def iter_readings(
    api: DbLordApi,
    *,
    measurement: str | None,
    start: datetime,
    end: datetime | None,
    patient_id: str | None,
    source_key: str | None = None,
) -> AsyncIterator[TelemetryPoint]:
    """All matching readings, newest first, without duplicates."""
    if patient_id:
        points = _patient_points(api, measurement=measurement, start=start, end=end, patient_id=patient_id)
    else:
        points = api.stream_telemetry(measurement=measurement, start=start, end=end)

    async with aclosing(points), aclosing(dedupe(points)) as readings:
        async for point in readings:
            if patient_id and point.patient_id != patient_id:
                continue
            if source_key is not None and point.tags.get("source-key", "legacy") != source_key:
                continue
            yield point


async def read_page(readings: AsyncIterator[TelemetryPoint], limit: int) -> MeasurementPage:
    """Take at least `limit` readings, completing the last timestamp so `next_end` can be exclusive."""
    items: list[MeasurementPoint] = []
    has_more = False
    async for point in readings:
        if len(items) >= limit and point.timestamp != items[-1].timestamp:
            has_more = True
            break
        items.append(MeasurementPoint.from_telemetry(point))
    return MeasurementPage(
        items=items,
        has_more=has_more,
        next_end=items[-1].timestamp if has_more else None,
    )
