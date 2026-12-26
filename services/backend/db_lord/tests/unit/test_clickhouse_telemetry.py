import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest

from app.core.exceptions import TelemetryUnavailableError
from app.db.clickhouse import telemetry
from app.db.clickhouse.telemetry import CHUNK_MAX_NS, ClickHouseTelemetryRepo, ns, timestamp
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
        return httpx.Response(200, text="".join(reading_line(r) for r in rows))

    def point_queries(self):
        return [(sql, params) for sql, params in self.requests if "max(storage_time_ns)" not in sql]


def point(at, fields, measurement="heart-rate", tags=None, point_id="00000000-0000-0000-0000-0000000000a1"):
    return {
        "storage_time_ns": str(at if isinstance(at, int) else ns(at)),
        "measurement": measurement,
        "point_id": point_id,
        "point_tags": tags or {"device-id": "patient-1"},
        "fields": fields,
    }


def reading_line(row):
    reading = {"measurement": row["measurement"], "timestamp": timestamp(row["storage_time_ns"]).isoformat()}
    return json.dumps({**reading, "tags": row["point_tags"], "fields": row["fields"]}) + "\n"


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


async def test_device_id_filter_narrows_by_patient_and_keeps_the_tag_condition(repo_for):
    server = FakeClickHouse([point(END - timedelta(hours=1), {"value": 60})])
    repo = repo_for(server)
    result = await repo.read_window("heart-rate", END - timedelta(days=30), END, {"device-id": [str(SCOPE)]})
    assert [item["fields"] for item in result.items] == [{"value": 60}]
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


async def test_patient_id_filters_the_patient_column_only(repo_for):
    server = FakeClickHouse()
    await repo_for(server).read_window(None, END - timedelta(days=1), END, {"patient_id": [str(SCOPE), "invalid"]})
    sql, params = server.point_queries()[0]
    assert "patient_id IN (SELECT arrayJoin" in sql and "mapContains" not in sql
    assert json.loads(params["param_patients_0"]) == [str(SCOPE)]


@pytest.mark.parametrize("tag", ["patient-id", "source-device-id"])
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
    blocks = [block async for block in repo_for(server).stream_lines(None, END - timedelta(days=365), END)]
    items = [json.loads(line) for line in b"".join(blocks).splitlines()]
    assert [item["fields"]["value"] for item in items] == [1, 2]
    chunks = [(int(p["param_lower"]), int(p["param_upper"])) for _, p in server.point_queries()]
    assert all(upper - lower <= CHUNK_MAX_NS for lower, upper in chunks)
    assert chunks == sorted(chunks, reverse=True)
    # The empty span between the two points costs one probe, not one query per week.
    assert len(chunks) <= 4
    assert any(lower <= ns(old) < upper for lower, upper in chunks)


async def test_field_filter_selects_fields_in_clickhouse(repo_for):
    server = FakeClickHouse()
    await repo_for(server).read_window(None, END - timedelta(days=1), END, fields=["value"])
    sql, params = server.point_queries()[0]
    assert "hasAny(mapKeys(fields)" in sql and "mapFilter(" in sql
    assert json.loads(params["param_fields"]) == ["value"]


async def test_failed_queries_raise_service_unavailable(repo_for):
    with pytest.raises(TelemetryUnavailableError):
        await repo_for(FakeClickHouse(fail=True)).read_window(None, END - timedelta(days=1), END)


@pytest.mark.parametrize("limit", [0, TELEMETRY_MAX_LIMIT + 1])
async def test_window_rejects_invalid_limits(repo_for, limit):
    with pytest.raises(ValueError):
        await repo_for(FakeClickHouse()).read_window(None, END - timedelta(days=1), END, limit=limit)


@pytest.mark.parametrize(
    "body",
    [
        b'{"measurement":"steps"}\n{"measu\r\n__exception__\r\nabc\r\nCode: 241. DB::Exception: memory limit',
        b'{"measurement":"steps"}\n{"measu',
    ],
)
async def test_stream_fails_when_clickhouse_stops_midway(repo_for, body):
    async def send():
        for index in range(0, len(body), 7):
            yield body[index : index + 7]

    received = []
    with pytest.raises(TelemetryUnavailableError):
        stream = repo_for(lambda request: httpx.Response(200, content=send())).stream_lines(start=END, end=None)
        async for block in stream:
            received.append(block)
    assert b"".join(received) == b'{"measurement":"steps"}\n'


async def test_dataset_is_looked_up_again_after_the_cache_expires(monkeypatch):
    lookups = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def scalar(self, statement, params):
            lookups.append(params["alias"])
            return DATASET

    now = 100.0
    monkeypatch.setattr(telemetry, "AsyncSessionLocal", Session)
    monkeypatch.setattr(telemetry.time, "monotonic", lambda: now)
    async with httpx.AsyncClient() as client:
        repo = ClickHouseTelemetryRepo(client, SCOPE)
        assert [await repo.dataset(alias) for alias in ("a", "a", "b")] == [DATASET] * 3
        assert lookups == ["a", "b"]
        now += telemetry.DATASET_CACHE_SECONDS
        await repo.dataset("a")
    assert lookups == ["a", "b", "a"]


@pytest.mark.parametrize("midway", [False, True])
async def test_log_names_the_error_without_the_message(repo_for, caplog, midway):
    report = f"Code: 241. DB::Exception: limit exceeded in patient_id = '{SCOPE}'. (MEMORY_LIMIT_EXCEEDED) (version 26)"
    body = f'{{"measurement":"steps"}}\n\r\n__exception__\r\nabc\r\n{report}' if midway else report
    response = httpx.Response(200 if midway else 500, text=body, headers={"X-ClickHouse-Query-Id": "query-1"})
    with pytest.raises(TelemetryUnavailableError):
        async for _ in repo_for(lambda request: response).stream_lines(start=END):
            pass
    assert "code 241, MEMORY_LIMIT_EXCEEDED, query ID query-1" in caplog.text
    assert str(SCOPE) not in caplog.text


async def test_unreachable_clickhouse_is_logged(repo_for, caplog):
    def refuse(request):
        raise httpx.ConnectError("refused")

    assert not await repo_for(refuse).ready()
    assert "ClickHouse connection failed: ConnectError" in caplog.text
