import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest
from influxdb_client.rest import ApiException

from app.core.exceptions import BadRequestError
from app.db.clickhouse.telemetry import CHUNK_MAX_NS, ClickHouseTelemetryRepo, ns
from app.telemetry.constants import TELEMETRY_MAX_LIMIT

pytestmark = pytest.mark.anyio

SCOPE = UUID("50000000-0000-0000-0000-000000000000")
DATASET = UUID("da000000-0000-0000-0000-000000000000")
END = datetime(2025, 6, 1, tzinfo=UTC)


class FakeClickHouse:
    """Answers db_lord's queries: point queries from `points`, probes from `latest`."""

    def __init__(self, points=(), latest=None, fail=False):
        self.points = list(points)
        self.latest = latest
        self.fail = fail
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sql = request.content.decode()
        params = {key: values[0] for key, values in parse_qs(request.url.query.decode()).items()}
        self.requests.append((sql, params))
        if self.fail:
            return httpx.Response(500, text="Code: 241. DB::Exception: memory limit")
        lower, upper = int(params["param_lower"]), int(params["param_upper"])
        if "max(storage_time_ns) AS latest" in sql:
            older = [p for p in self.points if lower <= int(p["storage_time_ns"]) < upper]
            latest = max((int(p["storage_time_ns"]) for p in older), default=0)
            return httpx.Response(200, text=json.dumps({"latest": str(latest), "points": str(len(older))}) + "\n")
        rows = [p for p in self.points if lower <= int(p["storage_time_ns"]) < upper]
        rows.sort(key=lambda p: -int(p["storage_time_ns"]))
        if "param_limit" in params:
            limit = int(params["param_limit"])
            if "WITH TIES" in sql and len(rows) > limit:
                last = int(rows[limit - 1]["storage_time_ns"]) // 1_000
                rows = [r for r in rows if int(r["storage_time_ns"]) // 1_000 >= last]
            elif "WITH TIES" not in sql:
                rows = rows[:limit]
        return httpx.Response(200, text="".join(json.dumps(r) + "\n" for r in rows))

    def point_queries(self):
        return [(sql, params) for sql, params in self.requests if "max(storage_time_ns)" not in sql]


def point(at, fields, measurement="heart-rate", tags=None, point_id="00000000-0000-0000-0000-0000000000a1"):
    return {
        "storage_time_ns": str(at if isinstance(at, int) else ns(at)),
        "measurement": measurement,
        "point_id": point_id,
        "point_tags": tags or {"device-id": "patient-1"},
        "fields": {name: json.dumps(value) for name, value in fields.items()},
    }


@pytest.fixture
def repo_for():
    clients = []

    def build(server):
        client = httpx.AsyncClient(transport=httpx.MockTransport(server), base_url="http://clickhouse")
        clients.append(client)
        repo = ClickHouseTelemetryRepo(client, SCOPE)

        async def dataset(bucket):
            return DATASET

        repo.dataset = dataset
        return repo

    yield build


async def test_writes_are_rejected(repo_for):
    repo = repo_for(FakeClickHouse())
    with pytest.raises(BadRequestError, match="importservice"):
        await repo.write_point(None)
    with pytest.raises(BadRequestError, match="importservice"):
        await repo.write_batch([])


async def test_device_id_filter_narrows_by_patient_and_keeps_the_tag_condition(repo_for):
    server = FakeClickHouse([point(END - timedelta(hours=1), {"value": 60})])
    repo = repo_for(server)
    result = await repo.read_raw_window("heart-rate", END - timedelta(days=30), END, {"device-id": [str(SCOPE)]})
    assert [item["value"] for item in result.items] == [60]
    sql, params = server.point_queries()[0]
    assert "FROM analytics.deduplicated_points" in sql
    assert "patient_id IN (SELECT arrayJoin" in sql
    assert "point_tags[{tag_0:String}]" in sql
    assert params["param_scope"] == str(SCOPE) and params["param_dataset"] == str(DATASET)
    assert params["param_measurement"] == "heart-rate"
    assert json.loads(params["param_values_0"]) == [str(SCOPE)]
    assert json.loads(params["param_patients_0"]) == [str(SCOPE)]


async def test_patient_reference_keeps_exact_tags_and_filters_invalid_uuids(repo_for):
    server = FakeClickHouse()
    values = [f"Patient/{SCOPE}", "Patient/invalid"]
    await repo_for(server).read_window(None, END - timedelta(days=1), END, {"device-id-reference": values})
    sql, params = server.point_queries()[0]
    assert "patient_id IN (SELECT arrayJoin" in sql
    assert params["param_tag_0"] == "device-id-reference"
    assert json.loads(params["param_values_0"]) == values
    assert json.loads(params["param_patients_0"]) == [str(SCOPE)]


@pytest.mark.parametrize("tag", ["patient-id", "patient_id", "source-key"])
async def test_other_tags_keep_the_exact_tag_condition(repo_for, tag):
    server = FakeClickHouse()
    await repo_for(server).read_window("heart-rate", END - timedelta(days=1), END, {tag: ["value"]})
    sql, params = server.point_queries()[0]
    assert "patient_id IN" not in sql
    assert "point_tags[{tag_0:String}]" in sql and params["param_tag_0"] == tag


async def test_window_reads_the_newest_day_first_with_ties(repo_for):
    server = FakeClickHouse([point(END - timedelta(minutes=5), {"value": 1})])
    repo = repo_for(server)
    await repo.read_window("heart-rate", END - timedelta(days=365), END, limit=100)
    sql, params = server.point_queries()[0]
    assert "LIMIT {limit:UInt32} WITH TIES" in sql
    assert params["param_limit"] == "101"
    assert int(params["param_upper"]) - int(params["param_lower"]) == 86_400 * 10**9


async def test_raw_items_follow_field_order_and_keep_64_bit_values(repo_for):
    big = 9223372036854775807
    server = FakeClickHouse([point(END - timedelta(seconds=1), {"value": 1.5, "count": big, "unit": "bpm"})])
    repo = repo_for(server)
    result = await repo.read_raw_window(None, END - timedelta(days=1), END)
    fields = [(item["field"], item["value"]) for item in result.items]
    assert fields == [("count", big), ("unit", "bpm"), ("value", 1.5)]


async def test_window_does_not_split_a_timestamp_and_probes_for_older_points(repo_for):
    at = END - timedelta(minutes=1)
    points = [
        point(at, {"value": 1}, point_id="00000000-0000-0000-0000-000000000001"),
        point(at, {"value": 2}, point_id="00000000-0000-0000-0000-000000000002"),
        point(END - timedelta(days=3), {"value": 3}),
    ]
    server = FakeClickHouse(points)
    result = await repo_for(server).read_window("heart-rate", END - timedelta(days=10), END, limit=1)
    assert [item["fields"]["value"] for item in result.items] == [1, 2]
    assert result.has_more and result.next_end == at
    assert any("max(storage_time_ns)" in sql for sql, _ in server.requests)


async def test_window_without_older_points_has_no_more(repo_for):
    at = END - timedelta(minutes=1)
    points = [
        point(at, {"value": 1}, point_id="00000000-0000-0000-0000-000000000001"),
        point(at, {"value": 2}, point_id="00000000-0000-0000-0000-000000000002"),
    ]
    result = await repo_for(FakeClickHouse(points)).read_window("heart-rate", END - timedelta(days=10), END, limit=1)
    assert len(result.items) == 2 and not result.has_more and result.next_end is None


async def test_window_stops_at_a_newer_timestamp_without_probing(repo_for):
    points = [point(END - timedelta(minutes=1), {"value": 1}), point(END - timedelta(minutes=2), {"value": 2})]
    server = FakeClickHouse(points)
    result = await repo_for(server).read_window("heart-rate", END - timedelta(days=1), END, limit=1)
    assert [item["fields"]["value"] for item in result.items] == [1]
    assert result.has_more and result.next_end == END - timedelta(minutes=1)
    assert not any("max(storage_time_ns)" in sql for sql, _ in server.requests)


async def test_stream_reads_bounded_chunks_and_skips_empty_spans(repo_for):
    old = END - timedelta(days=200)
    server = FakeClickHouse([point(END - timedelta(hours=2), {"value": 1}), point(old, {"value": 2})])
    items = [item async for item in repo_for(server).stream_structured(None, END - timedelta(days=365), END)]
    assert [item["fields"]["value"] for item in items] == [1, 2]
    chunks = [(int(p["param_lower"]), int(p["param_upper"])) for _, p in server.point_queries()]
    assert all(upper - lower <= CHUNK_MAX_NS for lower, upper in chunks)
    assert chunks == sorted(chunks, reverse=True)
    # The empty span between the two points costs one probe, not one query per week.
    assert len(chunks) <= 4
    assert any(lower <= ns(old) < upper for lower, upper in chunks)


async def test_stream_limit_counts_raw_items(repo_for):
    server = FakeClickHouse([point(END - timedelta(minutes=1), {"a": 1, "b": 2, "c": 3})])
    items = [item async for item in repo_for(server).stream_raw(None, END - timedelta(days=1), END, limit=2)]
    assert [item["field"] for item in items] == ["a", "b"]


async def test_field_filter_selects_fields_in_clickhouse(repo_for):
    server = FakeClickHouse()
    await repo_for(server).read_window(None, END - timedelta(days=1), END, fields=["value"])
    sql, params = server.point_queries()[0]
    assert "hasAny(mapKeys(fields)" in sql and "mapFilter(" in sql
    assert json.loads(params["param_fields"]) == ["value"]


async def test_failed_queries_raise_service_unavailable(repo_for):
    with pytest.raises(ApiException) as error:
        await repo_for(FakeClickHouse(fail=True)).read_window(None, END - timedelta(days=1), END)
    assert error.value.status == 503


@pytest.mark.parametrize("limit", [0, TELEMETRY_MAX_LIMIT + 1])
async def test_window_rejects_invalid_limits(repo_for, limit):
    with pytest.raises(ValueError):
        await repo_for(FakeClickHouse()).read_window(None, END - timedelta(days=1), END, limit=limit)
