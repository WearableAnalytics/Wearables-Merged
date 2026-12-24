"""ClickHouse implementation of the telemetry repository."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import orjson
from sqlalchemy import text

from app.core.config import settings
from app.core.exceptions import BadRequestError, TelemetryUnavailableError
from app.core.json_types import JsonObject
from app.core.utils import to_utc
from app.db.postgres.engine import AsyncSessionLocal
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT, TELEMETRY_MAX_LIMIT
from app.telemetry.types import MeasurementSummary, NewestPoint, StructuredTelemetryItem, TelemetryWindowResult

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# storage_time_ns floored to microseconds, the precision of the returned timestamps.
MICROSECOND = "intDiv(storage_time_ns, 1000) - (storage_time_ns % 1000 < 0)"
# Streams read one time chunk per query, starting small for windows near the end.
CHUNK_INITIAL_NS = 86_400 * 10**9
CHUNK_MAX_NS = 7 * 86_400 * 10**9
CHUNK_GROWTH = 4
NON_DOWNSAMPLED_SQL = (
    "(startsWith(upper(measurement), 'SLEEP') "
    "OR upper(measurement) = 'BLOOD_PRESSURE' "
    "OR startsWith(upper(measurement), 'STEP') "
    "OR positionCaseInsensitive(measurement, 'CALORIE') > 0 "
    "OR startsWith(upper(measurement), 'ACTIVE_ENERGY') "
    "OR startsWith(upper(measurement), 'DISTANCE') "
    "OR startsWith(upper(measurement), 'FLOOR') "
    "OR startsWith(upper(measurement), 'WORKOUT') "
    "OR startsWith(upper(measurement), 'EXERCISE'))"
)

NEWEST_MEASUREMENTS = (
    "heart-rate",
    "blood-oxygen",
    "oxygen-saturation",
    "respiratory-rate",
    "body-temperature",
)
NEWEST_MAX_AGE = timedelta(days=7)
# Everything that names the source and its device.
SOURCE_SQL = (
    "[point_tags['source-key'], point_tags['source-device-id'], "
    "fields['source_platform'], fields['source_name'], fields['source_device_id']]"
)
# The overview asks again after a minute.
NEWEST_TIMEOUT_SQL = "SETTINGS max_execution_time = 10"


def ns(value: datetime) -> int:
    delta = to_utc(value) - EPOCH
    return ((delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1_000


def timestamp(value: int | str) -> datetime:
    return EPOCH + timedelta(microseconds=int(value) // 1_000)


def field_values(fields: dict[str, str]) -> JsonObject:
    """Decode the fields map, whose values are JSON texts."""
    return {name: orjson.loads(value) for name, value in sorted(fields.items())}


def normalize_measurement(measurement: str | None) -> str | None:
    if measurement is None:
        return None
    normalized = measurement.strip()
    if not normalized:
        raise ValueError("measurement must be a non-empty string when provided")
    return normalized


def resolve_bucket(bucket: str | None) -> str:
    normalized = settings.TELEMETRY_DEFAULT_BUCKET if bucket is None else bucket.strip()
    if not normalized:
        raise ValueError("bucket must be a non-empty string when provided")
    return normalized


def time_bounds(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    """Return the UTC range to read; without a start it covers the last 24 hours before the end."""
    end = to_utc(end) if end is not None else datetime.now(UTC)
    start = to_utc(start) if start is not None else end - timedelta(hours=24)
    if start > end:
        raise ValueError("start must be <= end")
    return start, end


class ClickHouseTelemetryRepo:
    def __init__(self, client: httpx.AsyncClient, scope_id: UUID):
        self.client = client
        self.scope_id = scope_id

    async def ready(self) -> bool:
        try:
            async with aclosing(self.query("SELECT point_id FROM analytics.deduplicated_points LIMIT 0")) as rows:
                return await anext(rows, None) is None
        except TelemetryUnavailableError:
            return False

    async def dataset(self, bucket: str | None) -> UUID:
        async with AsyncSessionLocal() as session:
            dataset = await session.scalar(
                text("SELECT dataset_id FROM telemetry.bucket_alias WHERE scope_id = :scope AND alias = :alias"),
                {"scope": self.scope_id, "alias": resolve_bucket(bucket)},
            )
        if dataset is None:
            raise BadRequestError("Unknown telemetry bucket")
        return dataset

    async def query(self, sql: str, **params) -> AsyncIterator[dict]:
        query_params = {"param_" + name: str(value) for name, value in params.items()}
        query_params["max_execution_time"] = str(settings.CLICKHOUSE_TIMEOUT_SECONDS)
        try:
            async with self.client.stream(
                "POST", "/", params=query_params, content=sql + " FORMAT JSONEachRow"
            ) as response:
                response.raise_for_status()
                rest = b""
                async for data in response.aiter_bytes():
                    *lines, rest = (rest + data).split(b"\n")
                    for line in lines:
                        yield orjson.loads(line)
                if rest:
                    yield orjson.loads(rest)
        except (httpx.HTTPError, ValueError) as error:
            raise TelemetryUnavailableError("ClickHouse telemetry query failed") from error

    async def select(self, projection, bucket, where=(), suffix="", outer_order="", dataset=None, **params):
        conditions = ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}", *where]
        where_sql = " AND ".join(conditions)
        sql = f"SELECT {projection} FROM analytics.deduplicated_points WHERE {where_sql} {suffix}"
        if outer_order:
            sql = f"SELECT * FROM ({sql}) ORDER BY {outer_order}"
        async with aclosing(
            self.query(
                sql,
                scope=self.scope_id,
                dataset=dataset or await self.dataset(bucket),
                **params,
            )
        ) as rows:
            async for row in rows:
                yield row

    @staticmethod
    def _filters(measurement, tags, fields):
        conditions, params = [], {}
        if measurement := normalize_measurement(measurement):
            conditions.append("measurement = {measurement:String}")
            params["measurement"] = measurement
        if fields:
            conditions.append("hasAny(mapKeys(fields), JSONExtract({fields:String}, 'Array(String)'))")
            params["fields"] = orjson.dumps(fields).decode()
        for index, (key, values) in enumerate((tags or {}).items()):
            name, allowed = f"tag_{index}", f"values_{index}"
            conditions.append(
                f"mapContains(point_tags, {{{name}:String}}) "
                f"AND has(JSONExtract({{{allowed}:String}}, 'Array(String)'), point_tags[{{{name}:String}}])"
            )
            if key in {"device-id", "device-id-reference"}:
                patients = []
                for value in values:
                    selector = value.removeprefix("Patient/") if key == "device-id-reference" else value
                    try:
                        patients.append(str(UUID(selector)))
                    except ValueError:
                        continue
                conditions.append(
                    f"patient_id IN (SELECT arrayJoin(JSONExtract({{patients_{index}:String}}, 'Array(UUID)')))"
                )
                params[f"patients_{index}"] = orjson.dumps(patients).decode()
            params[name], params[allowed] = key, orjson.dumps(values).decode()
        return conditions, params

    async def _latest_before(self, dataset, conditions, params, lower, upper):
        """Return the newest storage_time_ns in [lower, upper), or None."""
        rows = self.select(
            "max(storage_time_ns) AS latest, count() AS points",
            None,
            [*conditions, "storage_time_ns >= {lower:Int64}", "storage_time_ns < {upper:Int128}"],
            dataset=dataset,
            lower=str(lower),
            upper=str(upper),
            **params,
        )
        async with aclosing(rows):
            row = await anext(rows)
        return int(row["latest"]) if int(row["points"]) else None

    async def _stream(
        self,
        measurement,
        start,
        end,
        tags,
        fields,
        limit,
        bucket,
        window=False,
        only_non_downsampled=False,
    ):
        """Yield points, newest first.

        Reads one time chunk per query, newest first, so memory stays bounded by the chunk.
        With window=True, each query keeps every point of
        the last microsecond it returns (LIMIT ... WITH TIES), so a page never splits a
        timestamp.
        """
        if limit is not None and not window and not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        start, end = time_bounds(start, end)
        if start >= end:
            return
        dataset = await self.dataset(bucket)
        conditions, params = self._filters(measurement, tags, fields)
        if only_non_downsampled:
            conditions.append(NON_DOWNSAMPLED_SQL)
        selected = "mapFilter((k, v) -> has(JSONExtract({fields:String}, 'Array(String)'), k), fields)"
        projection = f"storage_time_ns, measurement, point_id, point_tags, {selected if fields else 'fields'} AS fields"
        order = "storage_time_ns DESC, measurement, point_id"
        lower, upper = max(ns(start), -(2**63)), min(ns(end), 2**63)
        chunk, yielded = CHUNK_INITIAL_NS, 0
        while upper > lower:
            chunk_lower = max(lower, upper - chunk)
            suffix, outer_order = f"ORDER BY {order}", ""
            if limit is not None:
                params["limit"] = str(limit - yielded)
                if window:
                    suffix = f"ORDER BY {MICROSECOND} DESC LIMIT {{limit:UInt32}} WITH TIES"
                    outer_order = order
                else:
                    suffix += " LIMIT {limit:UInt32}"
            rows = self.select(
                projection,
                None,
                [*conditions, "storage_time_ns >= {lower:Int64}", "storage_time_ns < {upper:Int128}"],
                suffix,
                outer_order,
                dataset=dataset,
                lower=str(chunk_lower),
                upper=str(upper),
                **params,
            )
            points = 0
            async with aclosing(rows):
                async for row in rows:
                    points += 1
                    yield StructuredTelemetryItem(
                        timestamp=timestamp(row["storage_time_ns"]),
                        measurement=row["measurement"],
                        tags=row["point_tags"],
                        fields=field_values(row["fields"]),
                    )
                    yielded += 1
                    if limit is not None and not window and yielded >= limit:
                        return
            if limit is not None and window and yielded >= limit:
                return
            upper, chunk = chunk_lower, min(chunk * CHUNK_GROWTH, CHUNK_MAX_NS)
            if not points and upper > lower:
                # Skip the empty span before the next chunk.
                latest = await self._latest_before(dataset, conditions, params, lower, upper)
                if latest is None:
                    return
                upper = (latest // 1_000 + 1) * 1_000

    async def _stream_downsampled_dense(
        self,
        measurement,
        start,
        end,
        tags,
        fields,
        bucket,
        max_points: int,
    ):
        """Stream min-max decimated dense continuous series directly via ClickHouse SQL."""
        start, end = time_bounds(start, end)
        if start >= end:
            return
        lower, upper = max(ns(start), -(2**63)), min(ns(end), 2**63)
        bucket_ns = max(1_000_000_000, (upper - lower) // max(1, max_points // 2))
        dataset = await self.dataset(bucket)
        conditions, params = self._filters(measurement, tags, fields)
        conditions.extend(
            [
                "storage_time_ns >= {lower:Int64}",
                "storage_time_ns < {upper:Int128}",
                f"NOT {NON_DOWNSAMPLED_SQL}",
            ]
        )
        val_expr = (
            "coalesce("
            "toFloat64OrNull(fields['value']), "
            "toFloat64OrNull(fields['bpm']), "
            "toFloat64OrNull(fields['hr']), "
            "toFloat64OrNull(fields['spo2']), "
            "toFloat64OrNull(fields['rmssd']), "
            "toFloat64OrNull(fields['sdnn'])"
            ")"
        )
        conditions.append(f"{val_expr} IS NOT NULL")
        selected = "mapFilter((k, v) -> has(JSONExtract({fields:String}, 'Array(String)'), k), fields)"
        fields_expr = selected if fields else "fields"
        projection = (
            "measurement, "
            "intDiv(storage_time_ns, {bucket_ns:Int64}) AS bucket_idx, "
            f"argMin(storage_time_ns, {val_expr}) AS min_ts, "
            f"argMin(point_tags, {val_expr}) AS min_tags, "
            f"argMin({fields_expr}, {val_expr}) AS min_fields, "
            f"argMax(storage_time_ns, {val_expr}) AS max_ts, "
            f"argMax(point_tags, {val_expr}) AS max_tags, "
            f"argMax({fields_expr}, {val_expr}) AS max_fields"
        )
        suffix = "GROUP BY measurement, point_tags['source'], bucket_idx ORDER BY bucket_idx DESC, measurement"
        rows = self.select(
            projection,
            None,
            conditions,
            suffix,
            dataset=dataset,
            lower=str(lower),
            upper=str(upper),
            bucket_ns=str(bucket_ns),
            **params,
        )
        async with aclosing(rows):
            async for row in rows:
                min_ts = int(row["min_ts"])
                max_ts = int(row["max_ts"])
                min_fields = field_values(row["min_fields"])
                max_fields = field_values(row["max_fields"])
                if min_ts == max_ts and min_fields == max_fields:
                    yield StructuredTelemetryItem(
                        timestamp=timestamp(min_ts),
                        measurement=row["measurement"],
                        tags=row["min_tags"],
                        fields=min_fields,
                    )
                else:
                    pts = sorted(
                        [
                            (max_ts, row["max_tags"], max_fields),
                            (min_ts, row["min_tags"], min_fields),
                        ],
                        key=lambda item: item[0],
                        reverse=True,
                    )
                    for ts_ns, pt_tags, pt_fields in pts:
                        yield StructuredTelemetryItem(
                            timestamp=timestamp(ts_ns),
                            measurement=row["measurement"],
                            tags=pt_tags,
                            fields=pt_fields,
                        )

    async def stream_structured(
        self,
        measurement=None,
        start=None,
        end=None,
        tags=None,
        fields=None,
        limit=None,
        bucket=None,
        max_points: int | None = None,
    ):
        if max_points is not None and limit is None:
            yielded_dense = False
            try:
                async for item in self._stream_downsampled_dense(
                    measurement, start, end, tags, fields, bucket, max_points
                ):
                    yielded_dense = True
                    yield item
            except TelemetryUnavailableError:
                if yielded_dense:
                    raise
                async for item in self._stream(measurement, start, end, tags, fields, limit, bucket):
                    yield item
                return
            async for item in self._stream(
                measurement,
                start,
                end,
                tags,
                fields,
                limit,
                bucket,
                only_non_downsampled=True,
            ):
                yield item
            return

        async for item in self._stream(measurement, start, end, tags, fields, limit, bucket):
            yield item

    async def read_window(
        self, measurement=None, start=None, end=None, tags=None, fields=None, limit=TELEMETRY_DEFAULT_LIMIT, bucket=None
    ):
        if not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        page = []
        stream = self._stream(measurement, start, end, tags, fields, limit + 1, bucket, window=True)
        async with aclosing(stream):
            async for item in stream:
                if len(page) >= limit and page[-1]["timestamp"] != item["timestamp"]:
                    return TelemetryWindowResult(page, True, page[-1]["timestamp"])
                page.append(item)
        if len(page) <= limit:
            return TelemetryWindowResult(page, False, None)
        # The query stopped at the end of the last timestamp, past the limit; older rows may remain.
        start, _ = time_bounds(start, end)
        conditions, params = self._filters(measurement, tags, fields)
        older = await self._latest_before(
            await self.dataset(bucket), conditions, params, max(ns(start), -(2**63)), ns(page[-1]["timestamp"])
        )
        more = older is not None
        return TelemetryWindowResult(page, more, page[-1]["timestamp"] if more else None)

    async def latest_timestamp(
        self,
        measurement=None,
        start=None,
        end=None,
        tags=None,
        bucket=None,
    ) -> datetime | None:
        effective_start = to_utc(start) if start is not None else EPOCH
        effective_end = to_utc(end) if end is not None else datetime.now(UTC)
        if effective_start >= effective_end:
            return None
        dataset = await self.dataset(bucket)
        conditions, params = self._filters(measurement, tags, None)
        lower, upper = max(ns(effective_start), -(2**63)), min(ns(effective_end), 2**63)
        latest_ns = await self._latest_before(dataset, conditions, params, lower, upper)
        return timestamp(latest_ns) if latest_ns is not None else None

    async def newest_points(self, patient_ids: Iterable[UUID], now: datetime) -> dict[UUID, list[NewestPoint]]:
        """Newest vitals of the last 7 days per patient, measurement and source.

        Per source, because an average from one source must not hide a reading from another one.
        Heart rates also carry the last hour, at most the newest reading per minute, oldest first.
        """
        conditions = [
            "patient_id IN (SELECT arrayJoin(JSONExtract({patients:String}, 'Array(UUID)')))",
            "storage_time_ns >= {lower:Int64}",
            "storage_time_ns <= {upper:Int64}",
            "isFinite(value)",
        ]
        params = {
            "dataset": await self.dataset(None),
            "patients": orjson.dumps([str(patient) for patient in patient_ids]).decode(),
            "upper": ns(now),
        }
        newest = self.select(
            f"patient_id, measurement, {SOURCE_SQL} AS source, max(storage_time_ns) AS newest_ns, "
            "argMax(point_tags, storage_time_ns) AS newest_tags, argMax(fields, storage_time_ns) AS newest_fields",
            None,
            [*conditions, "has(JSONExtract({measurements:String}, 'Array(String)'), measurement)"],
            f"GROUP BY patient_id, measurement, source ORDER BY patient_id, measurement, source {NEWEST_TIMEOUT_SQL}",
            measurements=orjson.dumps(NEWEST_MEASUREMENTS).decode(),
            lower=ns(now - NEWEST_MAX_AGE),
            **params,
        )
        last_hour = self.select(
            f"patient_id, {SOURCE_SQL} AS source, storage_time_ns, value",
            None,
            [*conditions, "measurement = 'heart-rate'"],
            "ORDER BY storage_time_ns DESC LIMIT 1 BY patient_id, source, intDiv(storage_time_ns, 60000000000) "
            + NEWEST_TIMEOUT_SQL,
            lower=ns(now - timedelta(hours=1)),
            **params,
        )

        async def collect(rows):
            async with aclosing(rows):
                return [row async for row in rows]

        newest_rows, last_hour_rows = await asyncio.gather(collect(newest), collect(last_hour))

        lines: dict[tuple, list[tuple[int, float]]] = {}
        for row in reversed(last_hour_rows):
            reading = (int(row["storage_time_ns"]) // 10**9, row["value"])
            lines.setdefault((row["patient_id"], *row["source"]), []).append(reading)

        points: dict[UUID, list[NewestPoint]] = {}
        for row in newest_rows:
            point = NewestPoint(
                measurement=row["measurement"],
                timestamp=timestamp(row["newest_ns"]),
                tags=row["newest_tags"],
                fields={name: orjson.loads(value) for name, value in sorted(row["newest_fields"].items())},
                last_hour=None,
            )
            if row["measurement"] == "heart-rate":
                point["last_hour"] = lines.get((row["patient_id"], *row["source"]), [])
            points.setdefault(UUID(row["patient_id"]), []).append(point)
        return points

    async def measurements(self, bucket=None, measurement=None, patient_id: UUID | None = None):
        """Summarize each measurement from the catalog that ClickHouse updates on insert."""
        where, params = ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}"], {}
        if measurement := normalize_measurement(measurement):
            where.append("measurement = {measurement:String}")
            params["measurement"] = measurement
        if patient_id is not None:
            where.append("patient_id = {patient:UUID}")
            params["patient"] = patient_id
        rows = self.query(
            "SELECT measurement, groupUniqArrayArray(field_keys) AS fields, groupUniqArrayArray(tag_keys) AS tags, "
            "groupUniqArrayArray(source_keys) AS sources, min(first_time_ns) AS first, max(last_time_ns) AS last "
            f"FROM analytics.measurement_catalog WHERE {' AND '.join(where)} "
            "GROUP BY measurement ORDER BY measurement",
            scope=self.scope_id,
            dataset=await self.dataset(bucket),
            **params,
        )
        return [
            MeasurementSummary(
                measurement=row["measurement"],
                field_keys=sorted(row["fields"]),
                tag_keys=sorted(row["tags"]),
                source_keys=sorted(row["sources"]),
                first_timestamp=timestamp(row["first"]),
                last_timestamp=timestamp(row["last"]),
            )
            async for row in rows
        ]

    async def tag_values(self, measurement, tag_key, limit=500, bucket=None):
        """List a tag's values by scanning the measurement's readings."""
        name = normalize_measurement(measurement)
        if name is None:
            raise ValueError("measurement must be a non-empty string")
        return [
            row["tag_value"]
            async for row in self.select(
                "DISTINCT point_tags[{key:String}] AS tag_value",
                bucket,
                ["measurement = {name:String}", "mapContains(point_tags, {key:String})"],
                "ORDER BY tag_value LIMIT {limit:UInt32}",
                name=name,
                key=tag_key,
                limit=limit,
            )
        ]
