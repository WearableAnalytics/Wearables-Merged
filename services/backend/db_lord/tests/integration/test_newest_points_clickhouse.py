"""Newest vitals against a real ClickHouse; invented patients only."""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
import pytest
from testcontainers.core.container import DockerContainer

from app.db.clickhouse.telemetry import ClickHouseTelemetryRepo, ns

WORKSPACE = Path(__file__).resolve().parents[5]
INIT = WORKSPACE / "gitops/apps/platform/clickhouse-telemetry/sql/init"
IMAGE = "clickhouse/clickhouse-server:26.3.74.3"
SCOPE, DATASET = uuid4(), uuid4()
NOW = datetime(2026, 12, 24, 13, 32, 10, tzinfo=UTC)
POLAR = ({"source-key": "polar"}, {"source_platform": "bluetooth-le", "source_device_id": "Polar 360"})
WITHINGS = ({"source-key": "withings", "source-device-id": "cloud-connector:withings"}, {"source_platform": "withings"})
pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def clickhouse_url():
    container = (
        DockerContainer(IMAGE)
        .with_env("CLICKHOUSE_USER", "telemetry_admin")
        .with_env("CLICKHOUSE_PASSWORD", "synthetic")
        .with_env("CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT", "1")
        .with_bind_ports(8123, ("127.0.0.1", None))
    )
    with container:
        url = f"http://127.0.0.1:{container.get_exposed_port(8123)}"
        for _ in range(60):
            try:
                if httpx.get(f"{url}/ping").status_code == 200:
                    break
            except httpx.TransportError:
                pass
            time.sleep(1)
        for name in ("001_telemetry.sql", "003_readers.sql"):
            client = ["clickhouse-client", "--user", "telemetry_admin", "--password", "synthetic", "--multiquery", "-q"]
            code, output = container.exec([*client, (INIT / name).read_text()])
            assert code == 0, output
        yield url


@pytest.fixture
async def repo(clickhouse_url):
    async with httpx.AsyncClient(base_url=clickhouse_url, auth=("telemetry_admin", "synthetic"), timeout=30) as client:
        repo = ClickHouseTelemetryRepo(client, SCOPE)
        repo.dataset = AsyncMock(return_value=DATASET)
        yield repo


async def store(repo, patient, measurement, *readings, source=POLAR, scope=SCOPE):
    """One insert per reading, like separate deliveries: (age, value, offset)."""
    tags, fields = source
    for age, value, offset in readings:
        at = ns(NOW - age)
        row = {
            "scope_id": str(scope),
            "dataset_id": str(DATASET),
            "patient_id": str(patient),
            "measurement": measurement,
            "storage_time_ns": at,
            # The same time, measurement and tags are the same point
            "point_id": str(uuid5(NAMESPACE_URL, f"{patient}{measurement}{tags}{at}")),
            "point_tags": tags,
            "fields": {name: json.dumps(field) for name, field in {**fields, "value": value}.items()},
            "value": value,
            "typed_offset": offset,
        }
        reply = await repo.client.post(
            "/",
            params={"query": "INSERT INTO analytics.telemetry_points FORMAT JSONEachRow"},
            content=json.dumps(row),
        )
        reply.raise_for_status()


def minutes(value):
    return timedelta(minutes=value)


async def test_late_repeated_and_corrected_values(repo):
    patient = uuid4()
    await store(
        repo,
        patient,
        "heart-rate",
        (minutes(5), 80, 1),
        (minutes(5), 80, 1),  # repeated
        (minutes(5), 72, 2),  # corrected
        (minutes(20), 65, 3),  # late: arrives last, but is older
    )
    (point,) = (await repo.newest_points([patient], NOW))[patient]
    end = int(NOW.timestamp())
    assert point["timestamp"] == NOW - minutes(5)
    assert point["fields"]["value"] == 72
    assert point["fields"]["source_device_id"] == "Polar 360"
    assert point["last_hour"] == [(end - 1200, 65), (end - 300, 72)]


async def test_ignores_the_future_old_values_other_scopes_and_other_patients(repo):
    patient, other = uuid4(), uuid4()
    await store(repo, patient, "heart-rate", (minutes(-3), 99, 1), (timedelta(days=6), 61, 2))
    await store(repo, patient, "blood-oxygen", (timedelta(days=8), 97, 1))
    await store(repo, patient, "steps", (minutes(1), 12, 1))
    await store(repo, patient, "heart-rate", (minutes(1), 111, 1), scope=uuid4())
    await store(repo, other, "heart-rate", (minutes(1), 88, 1))
    points = await repo.newest_points([patient], NOW)
    assert list(points) == [patient]
    (point,) = points[patient]
    assert (point["fields"]["value"], point["last_hour"]) == (61, [])


async def test_keeps_sources_apart_and_one_reading_per_minute(repo):
    patient = uuid4()
    start = NOW.replace(second=0) - minutes(10)
    ages = [NOW - (start + timedelta(seconds=15 * step)) for step in range(8)]
    await store(repo, patient, "heart-rate", *((age, 60 + step, step) for step, age in enumerate(ages)))
    await store(repo, patient, "heart-rate", (minutes(2), 90, 1), source=WITHINGS)
    points = (await repo.newest_points([patient], NOW))[patient]
    lines = {point["tags"]["source-key"]: [value for _, value in point["last_hour"]] for point in points}
    assert lines == {"polar": [63, 67], "withings": [90]}


async def test_no_patients_still_asks_clickhouse(repo):
    assert await repo.newest_points([], NOW) == {}


async def test_the_reader_account_may_run_the_query(repo, clickhouse_url):
    for statement in (
        "CREATE USER reader IDENTIFIED BY 'synthetic'",
        "GRANT telemetry_db_lord TO reader",
    ):
        (await repo.client.post("/", content=statement)).raise_for_status()
    async with httpx.AsyncClient(base_url=clickhouse_url, auth=("reader", "synthetic")) as client:
        reader = ClickHouseTelemetryRepo(client, SCOPE)
        reader.dataset = AsyncMock(return_value=DATASET)
        assert await reader.newest_points([UUID(int=1)], NOW) == {}
