"""ClickHouse implementation of the telemetry repository."""

import json
from collections.abc import AsyncIterator, Iterable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from influxdb_client.rest import ApiException
from sqlalchemy import text

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.core.utils import to_utc
from app.db.influx.telemetry.queries import normalize_measurement, resolve_bucket
from app.db.influx.telemetry.reads import TelemetryReader
from app.db.postgres.engine import AsyncSessionLocal
from app.schemas.telemetry import TelemetryCreate
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT, TELEMETRY_MAX_LIMIT
from app.telemetry.types import MeasurementSchema, RawTelemetryItem, StructuredTelemetryItem, TelemetryWindowResult

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def ns(value: datetime) -> int:
    delta = to_utc(value) - EPOCH
    return ((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1_000


def timestamp(value: int | str) -> datetime:
    return EPOCH + timedelta(microseconds=int(value) // 1_000)


class ClickHouseTelemetryRepo:
    def __init__(self, client: httpx.AsyncClient, scope_id: UUID, writer):
        self.client = client
        self.scope_id = scope_id
        self.writer = writer

    async def ready(self) -> bool:
        try:
            async with aclosing(self.query("SELECT delivery_id FROM analytics.manual_deliveries LIMIT 0")) as rows:
                return await anext(rows, None) is None
        except ApiException:
            return False

    async def dataset(self, bucket: str | None) -> UUID:
        async with AsyncSessionLocal() as session:
            dataset = await session.scalar(
                text("SELECT dataset_id FROM telemetry.bucket_alias WHERE scope_id = :scope AND alias = :alias"),
                {"scope": self.scope_id, "alias": resolve_bucket(settings.INFLUX_BUCKET, bucket)},
            )
        if dataset is None:
            raise BadRequestError("Unknown telemetry bucket")
        return dataset

    async def query(self, sql: str, **params) -> AsyncIterator[dict]:
        query_params = {"param_" + name: str(value) for name, value in params.items()}
        query_params["max_execution_time"] = str((settings.INFLUX_TIMEOUT_MS or 60_000) / 1_000)
        try:
            async with self.client.stream(
                "POST", "/", params=query_params, content=sql + " FORMAT JSONEachRow"
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line:
                        yield json.loads(line)
        except (httpx.HTTPError, ValueError) as error:
            raise ApiException(status=503, reason="ClickHouse telemetry query failed") from error

    async def select(self, projection, bucket, where=(), suffix="", **params):
        conditions = ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}", *where]
        async with aclosing(
            self.query(
                f"SELECT {projection} FROM analytics.compatibility_fields WHERE "
                + " AND ".join(conditions)
                + " "
                + suffix,
                scope=self.scope_id,
                dataset=await self.dataset(bucket),
                **params,
            )
        ) as rows:
            async for row in rows:
                yield row

    async def write_point(self, point: TelemetryCreate) -> None:
        await self.write_batch([point])

    async def write_batch(self, points: Iterable[TelemetryCreate]) -> None:
        batch = list(points)
        if batch:
            await self.writer(self, await self.dataset(None), batch)

    async def _stream(self, raw, measurement, start, end, tags, fields, limit, bucket):
        if limit is not None and not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        start, end = TelemetryReader._requested_time_bounds(start, end)
        if start >= end:
            return
        conditions = ["storage_time_ns >= {start:Int64}", "storage_time_ns < {end:Int128}"]
        params = {"start": str(max(ns(start), -(2**63))), "end": str(min(ns(end), 2**63))}
        if measurement := normalize_measurement(measurement):
            conditions.append("measurement = {measurement:String}")
            params["measurement"] = measurement
        if fields:
            conditions.append("has(JSONExtract({fields:String}, 'Array(String)'), field_name)")
            params["fields"] = json.dumps(fields)
        for index, (key, values) in enumerate((tags or {}).items()):
            name, allowed = f"tag_{index}", f"values_{index}"
            conditions.append(
                f"mapContains(point_tags, {{{name}:String}}) "
                f"AND has(JSONExtract({{{allowed}:String}}, 'Array(String)'), point_tags[{{{name}:String}}])"
            )
            params[name], params[allowed] = key, json.dumps(values)
        projection = "storage_time_ns, measurement, point_id, point_tags, field_name, value_json"
        order = "ORDER BY storage_time_ns DESC, measurement, point_id, field_name"
        if not raw:
            projection = (
                "storage_time_ns, measurement, point_id, any(point_tags) AS tags, "
                "groupArray((field_name, value_json)) AS fields"
            )
            order = (
                "GROUP BY storage_time_ns, measurement, point_id ORDER BY storage_time_ns DESC, measurement, point_id"
            )
        if limit is not None:
            order += " LIMIT {limit:UInt32}"
            params["limit"] = str(limit)
        async with aclosing(self.select(projection, bucket, conditions, order, **params)) as rows:
            async for row in rows:
                if raw:
                    yield RawTelemetryItem(
                        timestamp=timestamp(row["storage_time_ns"]),
                        measurement=row["measurement"],
                        tags=row["point_tags"],
                        field=row["field_name"],
                        value=json.loads(row["value_json"]),
                    )
                else:
                    yield StructuredTelemetryItem(
                        timestamp=timestamp(row["storage_time_ns"]),
                        measurement=row["measurement"],
                        tags=row["tags"],
                        fields={name: json.loads(value) for name, value in row["fields"]},
                    )

    def stream_raw(self, measurement=None, start=None, end=None, tags=None, fields=None, limit=None, bucket=None):
        return self._stream(True, measurement, start, end, tags, fields, limit, bucket)

    def stream_structured(
        self, measurement=None, start=None, end=None, tags=None, fields=None, limit=None, bucket=None
    ):
        return self._stream(False, measurement, start, end, tags, fields, limit, bucket)

    async def _window(self, stream, limit):
        if not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        page = []
        async with aclosing(stream):
            async for item in stream:
                if len(page) >= limit and page[-1]["timestamp"] != item["timestamp"]:
                    return TelemetryWindowResult(page, True, page[-1]["timestamp"])
                page.append(item)
        return TelemetryWindowResult(page, False, None)

    async def read_window(
        self, measurement=None, start=None, end=None, tags=None, fields=None, limit=TELEMETRY_DEFAULT_LIMIT, bucket=None
    ):
        return await self._window(self.stream_structured(measurement, start, end, tags, fields, None, bucket), limit)

    async def read_raw_window(
        self, measurement=None, start=None, end=None, tags=None, fields=None, limit=TELEMETRY_DEFAULT_LIMIT, bucket=None
    ):
        return await self._window(self.stream_raw(measurement, start, end, tags, fields, None, bucket), limit)

    async def list_measurements(self, bucket=None):
        return [
            row["measurement"]
            async for row in self.select("DISTINCT measurement", bucket, suffix="ORDER BY measurement")
        ]

    async def describe_measurement(self, measurement, bucket=None):
        name = normalize_measurement(measurement)
        if name is None:
            raise ValueError("measurement must be a non-empty string")
        rows = self.select(
            "groupUniqArrayArray(mapKeys(point_tags)) AS tags, groupUniqArray(field_name) AS fields",
            bucket,
            ["measurement = {name:String}"],
            name=name,
        )
        async with aclosing(rows):
            row = await anext(rows)
        return MeasurementSchema(tuple(sorted(row["tags"])), frozenset(row["fields"]))

    async def get_measurement_tag_values(self, measurement, tag_key, limit=500, bucket=None):
        name = normalize_measurement(measurement)
        if name is None:
            raise ValueError("measurement must be a non-empty string")
        return [
            row["tag_value"]
            async for row in self.select(
                "DISTINCT point_tags[{key:String}] AS tag_value",
                bucket,
                ["measurement = {name:String}", "mapContains(point_tags, {key:String})"],
                "ORDER BY tag_value" + (" LIMIT {limit:UInt32}" if limit is not None else ""),
                name=name,
                key=tag_key,
                limit=limit,
            )
        ]
