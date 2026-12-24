import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from influxdb_client.rest import ApiException

import app.main as main_module
from app.db.clickhouse.telemetry import ClickHouseTelemetryRepo, ns
from app.main import create_app
from tests.fixtures.app import LEGACY_HEADERS

SCOPE = UUID("50000000-0000-0000-0000-000000000000")
DATASET = UUID("da000000-0000-0000-0000-000000000000")
ANNA = UUID("5b000000-0000-0000-0000-000000000001")
MAX = UUID("5b000000-0000-0000-0000-000000000002")
NOW = datetime(2026, 12, 24, 13, 32, 10, tzinfo=UTC)
POLAR = ["key", "", '"bluetooth-le"', "", '"Polar 360"']
WITHINGS = ["key", "cloud-connector:withings", '"withings"', "", ""]


def newest_row(patient, measurement, value, age, source=POLAR):
    return {
        "patient_id": str(patient),
        "measurement": measurement,
        "source": source,
        "newest_ns": str(ns(NOW - age)),
        "newest_tags": {"source-key": source[0]},
        "newest_fields": {"value": json.dumps(value), "source_platform": source[2]},
    }


def reading_row(patient, value, age, source=POLAR):
    return {"patient_id": str(patient), "source": source, "storage_time_ns": str(ns(NOW - age)), "value": value}


class FakeClickHouse:
    def __init__(self, newest=(), last_hour=(), fail=False):
        self.newest, self.last_hour, self.fail = newest, last_hour, fail
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sql = request.content.decode()
        self.requests.append((sql, dict(request.url.params)))
        if self.fail:
            raise httpx.ConnectError("connection refused")
        rows = self.newest if "argMax(fields" in sql else self.last_hour
        return httpx.Response(200, text="".join(json.dumps(row) + "\n" for row in rows))


def repo_for(server):
    client = httpx.AsyncClient(transport=httpx.MockTransport(server), base_url="http://clickhouse")
    repo = ClickHouseTelemetryRepo(client, SCOPE)
    repo.dataset = AsyncMock(return_value=DATASET)
    return repo


@pytest.mark.asyncio
async def test_joins_the_last_hour_to_the_heart_rate_of_the_same_source():
    server = FakeClickHouse(
        newest=[
            newest_row(ANNA, "heart-rate", 72, timedelta(minutes=6)),
            newest_row(ANNA, "heart-rate", 61, timedelta(minutes=1), WITHINGS),
            newest_row(ANNA, "blood-oxygen", 97, timedelta(hours=8)),
            newest_row(MAX, "heart-rate", 80, timedelta(days=2)),
        ],
        # Newest first, as ClickHouse answers
        last_hour=[
            reading_row(ANNA, 61, timedelta(minutes=1), WITHINGS),
            reading_row(ANNA, 72, timedelta(minutes=6)),
            reading_row(ANNA, 70, timedelta(minutes=11)),
        ],
    )
    points = await repo_for(server).newest_points([ANNA, MAX], NOW)

    end = int(NOW.timestamp())
    polar, withings, oxygen = points[ANNA]
    assert polar["timestamp"] == NOW - timedelta(minutes=6)
    assert polar["fields"] == {"source_platform": "bluetooth-le", "value": 72}
    assert polar["last_hour"] == [(end - 660, 70), (end - 360, 72)]
    assert withings["last_hour"] == [(end - 60, 61)]
    assert oxygen["last_hour"] is None
    assert points[MAX][0]["last_hour"] == []


@pytest.mark.asyncio
async def test_asks_for_seven_days_and_one_hour_and_never_for_the_future():
    server = FakeClickHouse()
    assert await repo_for(server).newest_points([ANNA], NOW) == {}
    (_, newest), (_, last_hour) = sorted(server.requests, key=lambda request: "argMax(fields" not in request[0])
    assert int(newest["param_upper"]) == int(last_hour["param_upper"]) == ns(NOW)
    assert int(newest["param_lower"]) == ns(NOW - timedelta(days=7))
    assert int(last_hour["param_lower"]) == ns(NOW - timedelta(hours=1))
    assert json.loads(newest["param_patients"]) == [str(ANNA)]
    assert newest["param_scope"] == str(SCOPE) and newest["param_dataset"] == str(DATASET)
    assert "blood-pressure-systolic" in newest["param_measurements"]


def client_for(repo):
    app = create_app()
    app.state.newest_values_repo = repo
    return TestClient(app, headers=LEGACY_HEADERS)


def test_route_keeps_the_order_and_names_patients_without_points():
    server = FakeClickHouse(newest=[newest_row(ANNA, "blood-oxygen", 97, timedelta(hours=8))])
    response = client_for(repo_for(server)).post("/telemetry/newest", json={"patient_ids": [str(MAX), str(ANNA)]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [patient["patient_id"] for patient in body["patients"]] == [str(MAX), str(ANNA)]
    assert body["patients"][0]["items"] == []
    (item,) = body["patients"][1]["items"]
    assert item["measurement"] == "blood-oxygen" and "last_hour" not in item
    assert datetime.fromisoformat(body["generated_at"]).tzinfo


def test_route_is_off_by_default():
    response = client_for(None).post("/telemetry/newest", json={"patient_ids": []})
    assert response.status_code == 404
    assert response.json() == {"detail": "NOT_ENABLED"}


def test_route_answers_503_without_clickhouse_even_for_no_patients():
    response = client_for(repo_for(FakeClickHouse(fail=True))).post("/telemetry/newest", json={"patient_ids": []})
    assert response.status_code == 503


@pytest.mark.parametrize("patient_ids", [[str(ANNA)] * 65, ["no-uuid"]])
def test_route_rejects_bad_patient_ids(patient_ids):
    server = FakeClickHouse()
    response = client_for(repo_for(server)).post("/telemetry/newest", json={"patient_ids": patient_ids})
    assert response.status_code == 422
    assert server.requests == []


def test_route_needs_the_operator_token():
    response = TestClient(create_app()).post("/telemetry/newest", json={"patient_ids": []})
    assert response.status_code == 401


@pytest.fixture
def influx_app(monkeypatch):
    """db_lord on InfluxDB, with PostgreSQL and InfluxDB replaced."""
    settings = main_module.settings
    monkeypatch.setattr(settings, "TELEMETRY_STORAGE_BACKEND", "influxdb")
    monkeypatch.setattr(settings, "TELEMETRY_SCOPE_ID", SCOPE)
    monkeypatch.setattr(settings, "CLICKHOUSE_URL", "http://127.0.0.1:9")  # nobody listens there
    monkeypatch.setattr(settings, "CLICKHOUSE_USER", "reader")
    monkeypatch.setattr(settings, "CLICKHOUSE_PASSWORD", "synthetic")
    connection = AsyncMock()
    connection.__aenter__.return_value = connection
    engine = SimpleNamespace(begin=lambda: connection, connect=lambda: connection, dispose=AsyncMock())
    monkeypatch.setattr(main_module, "pg_engine", engine)
    monkeypatch.setattr(main_module, "create_influx_client", lambda: MagicMock(close=AsyncMock()))
    monkeypatch.setattr(main_module, "_probe_influx_http", AsyncMock(return_value=True))
    monkeypatch.setattr(ClickHouseTelemetryRepo, "dataset", AsyncMock(return_value=DATASET))
    return create_app()


def test_starts_and_stays_ready_while_clickhouse_is_down(influx_app, monkeypatch):
    monkeypatch.setattr(main_module.settings, "NEWEST_VALUES_ENABLED", True)
    with TestClient(influx_app, headers=LEGACY_HEADERS) as client:
        assert client.get("/readyz").status_code == 200
        assert client.post("/telemetry/newest", json={"patient_ids": []}).status_code == 503


def test_does_not_connect_while_switched_off(influx_app):
    with TestClient(influx_app, headers=LEGACY_HEADERS) as client:
        assert client.post("/telemetry/newest", json={"patient_ids": []}).status_code == 404


def test_needs_the_login_when_switched_on(influx_app, monkeypatch):
    monkeypatch.setattr(main_module.settings, "NEWEST_VALUES_ENABLED", True)
    monkeypatch.setattr(main_module.settings, "CLICKHOUSE_PASSWORD", "")
    with pytest.raises(ValueError, match="NEWEST_VALUES_ENABLED"), TestClient(influx_app):
        pass


@pytest.mark.asyncio
async def test_failed_query_raises_the_error_that_becomes_503():
    with pytest.raises(ApiException):
        await repo_for(FakeClickHouse(fail=True)).newest_points([ANNA], NOW)
