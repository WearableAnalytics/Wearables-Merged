import json
from datetime import UTC, datetime
from uuid import uuid7

import pytest
from httpx import AsyncClient

from app.core.exceptions import TelemetryUnavailableError
from tests.helpers.api import assert_api_error as _assert_api_error

pytestmark = pytest.mark.anyio

ITEM = {
    "timestamp": datetime(2026, 1, 1, tzinfo=UTC),
    "measurement": "sensor_readings",
    "tags": {"patient_id": "p1"},
    "fields": {"heart_rate": 72},
}


@pytest.mark.parametrize("path", ["/telemetry/", "/telemetry/stream"])
async def test_reads_return_items_and_pass_the_bucket(client: AsyncClient, telemetry_repo, path):
    telemetry_repo.items = [ITEM]
    response = await client.get(path, params={"bucket": "research_data", "patient_id": "p1"})
    assert response.status_code == 200
    items = (
        response.json()["items"] if path == "/telemetry/" else [json.loads(line) for line in response.text.splitlines()]
    )
    assert items == [{**ITEM, "timestamp": "2026-01-01T00:00:00Z"}]
    assert telemetry_repo.calls == [
        {"measurement": None, "tags": {"patient_id": ["p1"]}, "fields": None, "bucket": "research_data"}
    ]


async def test_unknown_query_params_are_tag_filters(client: AsyncClient, telemetry_repo):
    params = [("measurement", "sensor_readings"), ("sensor_type", "ecg"), ("sensor_type", "spo2"), ("site", "icu")]
    response = await client.get("/telemetry/", params=params)
    assert response.status_code == 200
    assert telemetry_repo.calls[0]["tags"] == {"sensor_type": ["ecg", "spo2"], "site": ["icu"]}


async def test_entity_ids_are_tag_filters(client: AsyncClient, telemetry_repo):
    names = ("patient_id", "device_id", "wearable_id", "case_id", "context_id", "mapping_id", "dot_dependency_file_id")
    ids = {name: str(uuid7()) for name in names}
    response = await client.get("/telemetry/", params=ids)
    assert response.status_code == 200
    assert telemetry_repo.calls[0]["tags"] == {name: [value] for name, value in ids.items()}


@pytest.mark.parametrize("value", ["sensor_type=heart_rate", "sensor_type:heart_rate"])
async def test_tag_query_param_is_rejected(client: AsyncClient, value):
    response = await client.get("/telemetry/", params={"tag": value})
    _assert_api_error(response, status_code=422, detail_contains="Unsupported telemetry tag format")


async def test_naive_start_is_rejected(client: AsyncClient):
    response = await client.get("/telemetry/", params={"start": "2026-01-01T00:00:00"})
    assert _assert_api_error(response, status_code=422)["detail"][0]["type"] == "timezone_aware"


async def test_dot_dependency_file_id_must_be_a_uuid(client: AsyncClient):
    response = await client.get("/telemetry/", params={"dot_dependency_file_id": "heart_rate"})
    assert _assert_api_error(response, status_code=422)["detail"][0]["type"] == "uuid_parsing"


async def test_clickhouse_failure_returns_503(client: AsyncClient, telemetry_repo, monkeypatch):
    async def fail(*args):
        raise TelemetryUnavailableError("ClickHouse telemetry query failed")

    monkeypatch.setattr(telemetry_repo, "read_window", fail)
    _assert_api_error(await client.get("/telemetry/"), status_code=503, code="telemetry_unavailable")


@pytest.mark.parametrize("path", ["/telemetry/", "/telemetry/batch"])
async def test_telemetry_cannot_be_written(client: AsyncClient, path):
    assert (await client.post(path, json=[])).status_code in {404, 405}


async def test_export_accepts_only_known_formats(client):
    response = await client.get("/telemetry/export.xlsx")
    assert response.status_code == 422
