"""ClickHouse implementation of the telemetry repository."""

import asyncio
import logging
import re
import time
from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterable
from contextlib import aclosing, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import aiohttp
import httpx
import orjson
from clickhouse_connect.driver.binding import bind_query
from clickhouse_connect.driver.exceptions import ClickHouseError, DatabaseError, error_name_from_body
from sqlalchemy import text

from app.core.config import settings
from app.core.exceptions import BadRequestError, TelemetryBusyError, TelemetryUnavailableError
from app.core.utils import to_utc
from app.db.clickhouse.client import ClickHouseClient
from app.db.clickhouse.export import MICROSECOND, SOURCE_KEY, ExportFormat, export_settings, export_sql
from app.db.postgres.engine import AsyncSessionLocal
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT, TELEMETRY_MAX_LIMIT
from app.telemetry.types import MeasurementSummary, NewestPoint, StructuredTelemetryItem, TelemetryWindowResult

logger = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Streams read one time chunk per query, starting small for windows near the end.
CHUNK_INITIAL_NS = 86_400 * 10**9
CHUNK_MAX_NS = 7 * 86_400 * 10**9
CHUNK_GROWTH = 4
# How long a bucket's dataset is kept before PostgreSQL is asked again.
DATASET_CACHE_SECONDS = 60
# How long an export waits for the one before it. With the export's own time limit this stays below
# the 300 seconds that the BFF waits for a response.
EXPORT_QUEUE_SECONDS = 30
SELECTED_FIELDS = "mapFilter((k, v) -> has({fields:Array(String)}, k), fields)"
LINE_SETTINGS = {
    "output_format_json_escape_forward_slashes": 0,
    # Build the lines in parallel before sorting instead of in one thread afterwards.
    "query_plan_execute_functions_after_sorting": 0,
}
NEWEST_FIRST = "ORDER BY storage_time_ns DESC, measurement, point_id"
# A reading as the JSON line that clients receive. The values in `fields` are JSON texts already.
READING_LINE = (
    """concat('{"measurement":', toJSONString(measurement), ',"timestamp":"', """
    f"formatDateTime(fromUnixTimestamp64Micro({MICROSECOND}, 'UTC'), '%Y-%m-%dT%H:%i:%S.%fZ'), "
    """'","tags":', toJSONString(point_tags), ',"fields":{', """
    "arrayStringConcat(arrayMap((k, v) -> concat(toJSONString(k), ':', v), "
    """mapKeys(mapSort(fields)), mapValues(mapSort(fields))), ','), '}}')"""
)
# Only momentary values may be thinned out: dropping steps or energy readings would change their totals.
# The FHIR mapping can also file distance increments and sleep sessions as momentary.
THINNABLE = (
    "(point_tags['category'] = 'measurements.instantaneous' AND NOT isNaN(value) "
    "AND measurement NOT IN ('distance-delta', 'sleep-session'))"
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


def timestamp(value: int) -> datetime:
    return EPOCH + timedelta(microseconds=value // 1_000)


@contextmanager
def clickhouse_errors(query_id: str) -> Generator[None]:
    """Log why ClickHouse failed and raise TelemetryUnavailableError.

    ClickHouse's message can quote patient IDs from the query, so it is neither logged nor passed on
    as the cause. The query ID finds it in ClickHouse's system.query_log.
    """
    try:
        yield
    except (ClickHouseError, aiohttp.ClientError, httpx.HTTPError) as error:
        if isinstance(error, DatabaseError) and (error.code or error.name):
            logger.error("ClickHouse query failed: code %s, %s, query ID %s", error.code, error.name, query_id)
        else:
            logger.error("ClickHouse connection failed: %s", type(error.__cause__ or error).__name__)
        raise TelemetryUnavailableError("ClickHouse telemetry query failed") from None


def reported_error(report: bytes) -> DatabaseError:
    text = report.decode(errors="replace")
    code = re.search(r"Code: (\d+)", text)
    return DatabaseError(code=int(code[1]) if code else None, name=error_name_from_body(text))


def parse_reading(line: bytes) -> StructuredTelemetryItem:
    item = orjson.loads(line)
    item["timestamp"] = datetime.fromisoformat(item["timestamp"])
    return item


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
    def __init__(self, client: ClickHouseClient, export_client: httpx.AsyncClient, scope_id: UUID):
        self.client = client
        # ClickHouse Connect cannot stop an abandoned export over HTTPS: it leaves the connection open for a while.
        self.export_client = export_client
        self.scope_id = scope_id
        self._datasets: dict[str, tuple[UUID, float]] = {}
        # One export may use more than half of the memory that ClickHouse gives db_lord.
        self._export_slot = asyncio.Semaphore(1)

    async def ready(self) -> bool:
        try:
            await self.query("SELECT point_id FROM analytics.deduplicated_points LIMIT 0")
            return True
        except TelemetryUnavailableError:
            return False

    async def dataset(self, bucket: str | None) -> UUID:
        alias = resolve_bucket(bucket)
        cached = self._datasets.get(alias)
        if cached and time.monotonic() < cached[1]:
            return cached[0]
        async with AsyncSessionLocal() as session:
            dataset = await session.scalar(
                text("SELECT dataset_id FROM telemetry.bucket_alias WHERE scope_id = :scope AND alias = :alias"),
                {"scope": self.scope_id, "alias": alias},
            )
        if dataset is None:
            raise BadRequestError("Unknown telemetry bucket")
        self._datasets[alias] = dataset, time.monotonic() + DATASET_CACHE_SECONDS
        return dataset

    async def query_lines(self, sql: str, **params) -> AsyncGenerator[bytes]:
        """Run a query and yield its output in blocks of whole lines."""
        query_id = str(uuid4())
        with clickhouse_errors(query_id):
            client = await self.client.get()
            stream = await client.raw_stream(sql, params, LINE_SETTINGS | {"query_id": query_id})
            async with stream as received:
                received = cast(AsyncIterator[bytes], received)
                rest = b""
                async for data in received:
                    # An error after the first rows is written into the output, after a carriage return.
                    # JSON escapes that character, so rows never contain it.
                    if b"\r" in data:
                        # ClickHouse also cuts the connection after writing the error.
                        with suppress(aiohttp.ClientError):
                            async for more in received:
                                data += more
                        raise reported_error(data)
                    lines, newline, tail = data.rpartition(b"\n")
                    if newline:
                        yield rest + lines + newline
                        rest = tail
                    else:
                        rest += tail
                if rest:
                    raise TelemetryUnavailableError("ClickHouse telemetry response is incomplete")

    async def query(self, sql: str, **params) -> list[dict]:
        query_id = str(uuid4())
        with clickhouse_errors(query_id):
            client = await self.client.get()
            result = await client.query(sql, params, {"query_id": query_id})
            return list(result.named_results())

    async def select(self, projection, bucket, where=(), suffix="", dataset=None, **params) -> list[dict]:
        conditions = ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}", *where]
        return await self.query(
            f"SELECT {projection} FROM analytics.deduplicated_points WHERE {' AND '.join(conditions)} {suffix}",
            scope=self.scope_id,
            dataset=dataset or await self.dataset(bucket),
            **params,
        )

    @staticmethod
    def _filters(measurement, tags, fields):
        conditions, params = [], {}
        if measurement := normalize_measurement(measurement):
            conditions.append("measurement = {measurement:String}")
            params["measurement"] = measurement
        if fields:
            conditions.append("hasAny(mapKeys(fields), {fields:Array(String)})")
            params["fields"] = fields
        for index, (key, values) in enumerate((tags or {}).items()):
            if key in {"patient_id", "device-id", "device-id-reference"}:
                patients = []
                for value in values:
                    try:
                        patients.append(UUID(value.removeprefix("Patient/")))
                    except ValueError:
                        continue
                conditions.append(f"patient_id IN (SELECT arrayJoin({{patients_{index}:Array(UUID)}}))")
                params[f"patients_{index}"] = patients
            if key == "patient_id":
                # Every reading has its patient in the column, whichever tags it carries.
                continue
            name, allowed = f"tag_{index}", f"values_{index}"
            if key == "source-key":
                # Readings from before sources were recorded count as "legacy".
                conditions.append(f"has({{{allowed}:Array(String)}}, {SOURCE_KEY})")
                params[allowed] = values
                continue
            conditions.append(
                f"mapContains(point_tags, {{{name}:String}}) "
                f"AND has({{{allowed}:Array(String)}}, point_tags[{{{name}:String}}])"
            )
            params[name], params[allowed] = key, values
        return conditions, params

    async def _latest_before(self, dataset, conditions, params, lower, upper):
        """Return the newest storage_time_ns in [lower, upper), or None."""
        [row] = await self.select(
            "max(storage_time_ns) AS latest, count() AS points",
            None,
            [*conditions, "storage_time_ns >= {lower:Int64}", "storage_time_ns < {upper:Int128}"],
            dataset=dataset,
            lower=lower,
            upper=upper,
            **params,
        )
        return row["latest"] if row["points"] else None

    async def _read(
        self, measurement, start, end, tags, fields, bucket, limit=None, complete_timestamps=False, where=()
    ) -> AsyncGenerator[bytes]:
        """Yield blocks of reading lines, newest first.

        Reads one time chunk per query, so memory stays bounded by the chunk. With
        complete_timestamps, the result goes past the limit to include every reading of the
        last microsecond, so a page never splits a timestamp.
        """
        start, end = time_bounds(start, end)
        if start >= end:
            return
        dataset = await self.dataset(bucket)
        conditions, params = self._filters(measurement, tags, fields)
        conditions.extend(where)
        if limit is None:
            page = ""
        elif complete_timestamps:
            page = f"ORDER BY {MICROSECOND} DESC LIMIT {{limit:UInt32}} WITH TIES"
        else:
            page = f"{NEWEST_FIRST} LIMIT {{limit:UInt32}}"
        sql = (
            f"SELECT {READING_LINE} FROM (SELECT measurement, storage_time_ns, point_id, point_tags, "
            f"{SELECTED_FIELDS if fields else 'fields'} AS fields FROM analytics.deduplicated_points "
            f"WHERE {' AND '.join(['scope_id = {scope:UUID}', 'dataset_id = {dataset:UUID}', *conditions])} "
            "AND storage_time_ns >= {lower:Int64} AND storage_time_ns < {upper:Int128} "
            f"{page}) {NEWEST_FIRST} FORMAT TSVRaw"
        )
        lower, upper = max(ns(start), -(2**63)), min(ns(end), 2**63)
        chunk, count = CHUNK_INITIAL_NS, 0
        while upper > lower:
            chunk_lower, before = max(lower, upper - chunk), count
            if limit is not None:
                params["limit"] = limit - count
            blocks = self.query_lines(
                sql, scope=self.scope_id, dataset=dataset, lower=chunk_lower, upper=upper, **params
            )
            async with aclosing(blocks):
                async for block in blocks:
                    count += block.count(b"\n")
                    yield block
            if limit is not None and count >= limit:
                return
            upper, chunk = chunk_lower, min(chunk * CHUNK_GROWTH, CHUNK_MAX_NS)
            if count == before and upper > lower:
                # Skip the empty span before the next chunk.
                params.pop("limit", None)
                latest = await self._latest_before(dataset, conditions, params, lower, upper)
                if latest is None:
                    return
                upper = (latest // 1_000 + 1) * 1_000

    async def _read_thinned(self, measurement, start, end, tags, fields, bucket, max_points) -> AsyncGenerator[bytes]:
        """Yield the lowest and highest thinnable reading per series and time step, newest first."""
        start, end = time_bounds(start, end)
        if start >= end:
            return
        lower, upper = max(ns(start), -(2**63)), min(ns(end), 2**63)
        steps = max_points // 2
        conditions, params = self._filters(measurement, tags, fields)
        where = ["scope_id = {scope:UUID}", "dataset_id = {dataset:UUID}", *conditions, THINNABLE]
        reading = f"(storage_time_ns, point_id, point_tags, {SELECTED_FIELDS if fields else 'fields'})"
        rank = "(value, storage_time_ns, point_id)"
        blocks = self.query_lines(
            f"SELECT {READING_LINE} FROM (SELECT measurement, reading.1 AS storage_time_ns, reading.2 AS point_id, "
            "reading.3 AS point_tags, reading.4 AS fields FROM (SELECT measurement, "
            f"arrayJoin([argMin({reading}, {rank}), argMax({reading}, {rank})]) AS reading "
            f"FROM analytics.deduplicated_points WHERE {' AND '.join(where)} "
            "AND storage_time_ns >= {lower:Int64} AND storage_time_ns < {upper:Int128} "
            "GROUP BY patient_id, measurement, point_tags['source-key'], point_tags['valueUnit'], "
            "intDiv(toInt128(storage_time_ns) - {lower:Int64}, {step:Int64})) "
            f"LIMIT 1 BY storage_time_ns, point_id) {NEWEST_FIRST} FORMAT TSVRaw",
            scope=self.scope_id,
            dataset=await self.dataset(bucket),
            lower=lower,
            upper=upper,
            step=(upper - lower + steps - 1) // steps,
            **params,
        )
        async with aclosing(blocks):
            async for block in blocks:
                yield block

    async def stream_lines(
        self,
        measurement=None,
        start=None,
        end=None,
        tags=None,
        fields=None,
        limit=None,
        bucket=None,
        max_points: int | None = None,
    ) -> AsyncGenerator[bytes]:
        """Yield readings as blocks of JSON lines, newest first.

        With max_points and no limit, thinned series come first and all other readings follow.
        """
        if limit is not None and not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        where = []
        if max_points is not None and limit is None:
            thinned = self._read_thinned(measurement, start, end, tags, fields, bucket, max_points)
            async with aclosing(thinned):
                async for block in thinned:
                    yield block
            where = [f"NOT {THINNABLE}"]
        blocks = self._read(measurement, start, end, tags, fields, bucket, limit, where=where)
        async with aclosing(blocks):
            async for block in blocks:
                yield block

    async def export(
        self, file_format: ExportFormat, measurement=None, start=None, end=None, tags=None, bucket=None
    ) -> AsyncGenerator[bytes]:
        """Let ClickHouse write all matching readings to one file, then return the file's content.

        Copies of a reading are left out. Rows are ordered by patient, measurement and time.
        """
        start, end = time_bounds(start, end)
        conditions, params = self._filters(measurement, tags, None)
        params |= {
            "scope": self.scope_id,
            "dataset": await self.dataset(bucket),
            "lower": max(ns(start), -(2**63)),
            "upper": min(ns(end), 2**63),
        }
        sql = export_sql(
            file_format,
            [
                "scope_id = {scope:UUID}",
                "dataset_id = {dataset:UUID}",
                "storage_time_ns >= {lower:Int64}",
                "storage_time_ns < {upper:Int128}",
                *conditions,
            ],
        )
        query_id = str(uuid4())
        _, query_params = bind_query(sql, params)
        request = self.export_client.build_request(
            "POST",
            "/",
            params={
                **export_settings(settings.CLICKHOUSE_EXPORT_MEMORY_BYTES),
                "max_execution_time": str(settings.CLICKHOUSE_EXPORT_TIMEOUT_SECONDS),
                "query_id": query_id,
                **query_params,
            },
            content=sql,
            # Parquet is compressed already, and httpx asks for gzip by default.
            headers={"Accept-Encoding": "identity"} if file_format == "parquet" else None,
        )
        try:
            async with asyncio.timeout(EXPORT_QUEUE_SECONDS):
                await self._export_slot.acquire()
        except TimeoutError as error:
            raise TelemetryBusyError("Another export is still running. Try again in a few minutes.") from error
        try:
            # The response starts when the file is complete.
            with clickhouse_errors(query_id):
                response = await self.export_client.send(request, stream=True)
                if not response.is_success:
                    async with aclosing(response):
                        raise reported_error(await response.aread())
        finally:
            self._export_slot.release()

        async def content() -> AsyncGenerator[bytes]:
            async with aclosing(response):
                async for data in response.aiter_bytes():
                    yield data

        return content()

    async def read_lines(
        self, measurement=None, start=None, end=None, tags=None, fields=None, limit=TELEMETRY_DEFAULT_LIMIT, bucket=None
    ) -> TelemetryWindowResult[bytes]:
        """Read a page of reading lines that ends with a complete timestamp."""
        if not 1 <= limit <= TELEMETRY_MAX_LIMIT:
            raise ValueError("Invalid telemetry limit")
        lines = []
        blocks = self._read(measurement, start, end, tags, fields, bucket, limit + 1, complete_timestamps=True)
        async with aclosing(blocks):
            async for block in blocks:
                lines += block.splitlines()
        if len(lines) <= limit:
            return TelemetryWindowResult(lines, False, None)
        last, size = parse_reading(lines[limit - 1])["timestamp"], limit
        while size < len(lines) and parse_reading(lines[size])["timestamp"] == last:
            size += 1
        if size < len(lines):
            return TelemetryWindowResult(lines[:size], True, last)
        # The query stopped at the end of the last timestamp, past the limit; older rows may remain.
        start, _ = time_bounds(start, end)
        conditions, params = self._filters(measurement, tags, fields)
        older = await self._latest_before(
            await self.dataset(bucket), conditions, params, max(ns(start), -(2**63)), ns(last)
        )
        more = older is not None
        return TelemetryWindowResult(lines, more, last if more else None)

    async def read_window(self, *args, **kwargs) -> TelemetryWindowResult[StructuredTelemetryItem]:
        page = await self.read_lines(*args, **kwargs)
        return TelemetryWindowResult([parse_reading(line) for line in page.items], page.has_more, page.next_end)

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
            "patient_id IN (SELECT arrayJoin({patients:Array(UUID)}))",
            "storage_time_ns >= {lower:Int64}",
            "storage_time_ns <= {upper:Int64}",
            "isFinite(value)",
        ]
        params = {
            "dataset": await self.dataset(None),
            "patients": list(patient_ids),
            "upper": ns(now),
        }
        newest = self.select(
            f"patient_id, measurement, {SOURCE_SQL} AS source, max(storage_time_ns) AS newest_ns, "
            "argMax(point_tags, storage_time_ns) AS newest_tags, argMax(fields, storage_time_ns) AS newest_fields",
            None,
            [*conditions, "has({measurements:Array(String)}, measurement)"],
            f"GROUP BY patient_id, measurement, source ORDER BY patient_id, measurement, source {NEWEST_TIMEOUT_SQL}",
            measurements=list(NEWEST_MEASUREMENTS),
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

        newest_rows, last_hour_rows = await asyncio.gather(newest, last_hour)

        lines: dict[tuple, list[tuple[int, float]]] = {}
        for row in reversed(last_hour_rows):
            reading = (row["storage_time_ns"] // 10**9, row["value"])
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
            points.setdefault(row["patient_id"], []).append(point)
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
        rows = await self.query(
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
            for row in rows
        ]

    async def tag_values(self, measurement, tag_key, limit=500, bucket=None):
        """List a tag's values by scanning the measurement's readings."""
        name = normalize_measurement(measurement)
        if name is None:
            raise ValueError("measurement must be a non-empty string")
        return [
            row["tag_value"]
            for row in await self.select(
                "DISTINCT point_tags[{key:String}] AS tag_value",
                bucket,
                ["measurement = {name:String}", "mapContains(point_tags, {key:String})"],
                "ORDER BY tag_value LIMIT {limit:UInt32}",
                name=name,
                key=tag_key,
                limit=limit,
            )
        ]
