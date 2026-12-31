import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import orjson
import pytest

from app.core.json_types import JsonObject
from app.core.utils import to_utc
from app.db.clickhouse.client import ClickHouseClient
from app.db.clickhouse.telemetry import ClickHouseTelemetryRepo, ns
from app.telemetry.types import StructuredTelemetryItem, TelemetryWindowResult

type TelemetryWriter = Callable[[list[JsonObject]], Awaitable[None]]

SCOPE_ID = UUID("50000000-0000-0000-0000-000000000000")
DATASET_ID = UUID("da000000-0000-0000-0000-000000000000")
CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:26.3.74.3"
CLICKHOUSE_SQL = Path(__file__).resolve().parents[5] / "gitops/apps/platform/clickhouse-telemetry/sql/init"


class RecordingTelemetryRepo:
    """Returns `items` for every read and records the arguments."""

    def __init__(self) -> None:
        self.items: list[StructuredTelemetryItem] = []
        self.calls: list[dict[str, object]] = []

    async def ready(self) -> bool:
        return True

    async def read_window(self, measurement, start, end, tags, fields, limit, bucket):
        self.calls.append({"measurement": measurement, "tags": tags, "fields": fields, "bucket": bucket})
        return TelemetryWindowResult(self.items, False, None)

    async def read_lines(self, *args):
        page = await self.read_window(*args)
        return TelemetryWindowResult([orjson.dumps(item, option=orjson.OPT_UTC_Z) for item in page.items], False, None)

    async def stream_lines(self, measurement, start, end, tags, fields, limit, bucket, max_points=None):
        self.calls.append({"measurement": measurement, "tags": tags, "fields": fields, "bucket": bucket})
        for item in self.items:
            yield orjson.dumps(item, option=orjson.OPT_APPEND_NEWLINE | orjson.OPT_UTC_Z)


class SingleDatasetRepo(ClickHouseTelemetryRepo):
    """Reads ClickHouse without the PostgreSQL lookup of the dataset."""

    async def dataset(self, bucket: str | None) -> UUID:
        return DATASET_ID


@pytest.fixture
def telemetry_repo() -> RecordingTelemetryRepo:
    return RecordingTelemetryRepo()


@pytest.fixture(scope="session")
def clickhouse_url():
    """Start ClickHouse with the deployed telemetry schema."""
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import HttpWaitStrategy

    container = DockerContainer(CLICKHOUSE_IMAGE).with_exposed_ports(8123)
    container.with_env("CLICKHOUSE_USER", "test").with_env("CLICKHOUSE_PASSWORD", "test")
    container.with_env("CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT", "1")
    for name in ("001_telemetry.sql", "003_readers.sql"):
        container.with_volume_mapping(str(CLICKHOUSE_SQL / name), f"/docker-entrypoint-initdb.d/{name}", "ro")
    # The port opens only after the init scripts have run.
    container.waiting_for(HttpWaitStrategy(8123, "/ping").for_status_code(200))
    with container:
        yield f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8123)}"


@pytest.fixture
async def clickhouse_client(clickhouse_url):
    async with httpx.AsyncClient(base_url=clickhouse_url, auth=("test", "test"), timeout=30) as client:
        yield client


@pytest.fixture
async def integration_telemetry_repo(clickhouse_url, clickhouse_client):
    client = ClickHouseClient(clickhouse_url, "test", "test", 30)
    yield SingleDatasetRepo(client, clickhouse_client, SCOPE_ID)
    await client.close()


@pytest.fixture
def write_telemetry(clickhouse_client) -> TelemetryWriter:
    """Insert readings into the table that db_lord reads."""

    async def write(payloads: list[JsonObject]) -> None:
        rows = [json.dumps(telemetry_row(payload)) for payload in payloads]
        response = await clickhouse_client.post(
            "/", content="INSERT INTO analytics.telemetry_points FORMAT JSONEachRow\n" + "\n".join(rows)
        )
        assert response.status_code == 200, response.text

    return write


def telemetry_row(payload: JsonObject) -> JsonObject:
    entity_ids = {key: value for key, value in payload.items() if key.endswith("_id")}
    fields = payload["fields"]
    return {
        "scope_id": str(SCOPE_ID),
        "dataset_id": str(DATASET_ID),
        "patient_id": payload["patient_id"],
        "measurement": payload["measurement"],
        "storage_time_ns": str(ns(to_utc(datetime.fromisoformat(payload["timestamp"])))),
        "point_id": str(uuid4()),
        "point_tags": {**entity_ids, **payload.get("other_tags", {})},
        "fields": {name: json.dumps(value) for name, value in fields.items()},
        "value": value if isinstance(value := fields.get("value"), int | float) else "nan",
        "typed_offset": 0,
    }
