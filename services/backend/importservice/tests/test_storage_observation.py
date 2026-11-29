import asyncio
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.worker import Worker


def worker_for(settings, handler, backend="clickhouse"):
    settings.telemetry_storage_backend = backend
    settings.clickhouse_receipt_url = "http://clickhouse:8123"
    settings.clickhouse_receipt_user, settings.clickhouse_receipt_password = "verifier", "secret"
    worker = Worker(SimpleNamespace(), SimpleNamespace(), settings)
    worker.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return worker


def row(index):
    return {"id": uuid4(), "generation": 1, "output_sha256": f"{index:064x}", "timestamp_ns": 1_700_000_000 + index}


async def test_one_request_carries_the_whole_batch_as_an_external_table(settings):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text="")

    rows = [row(i) for i in range(500)]
    await worker_for(settings, handler).observed_rows(rows)
    assert len(seen) == 1
    request = seen[0]
    assert request.url.params["wanted_structure"] == "receipt_id UUID, hash String, ts Int64"
    assert "analytics.receipt_index" in request.url.params["query"]
    assert len(str(request.url)) < 4000, "rows must not be placed in the URL"
    body = request.content.decode()
    assert all(f"{r['id']}\t{r['output_sha256']}\t{r['timestamp_ns']}" in body for r in rows)


async def test_only_rows_reported_by_clickhouse_are_returned(settings):
    rows = [row(i) for i in range(4)]
    found = f"{rows[1]['id']}\n{rows[3]['id']}\n"
    worker = worker_for(settings, lambda request: httpx.Response(200, text=found))
    assert await worker.observed_rows(rows) == [rows[1], rows[3]]
    assert await worker.storage_observed(rows[1]) is True


async def test_clickhouse_error_raises_so_no_row_is_confirmed(settings):
    worker = worker_for(settings, lambda request: httpx.Response(500, text="boom"))
    with pytest.raises(httpx.HTTPStatusError):
        await worker.observed_rows([row(1)])


async def test_observe_drains_full_batches_without_sleeping_then_polls(settings):
    settings.observation_batch_size, settings.observation_poll_seconds = 2, 0.05
    pages = [[row(1), row(2)], [row(3), row(4)], [row(5)], []]
    calls, confirmed = [], []

    async def unconfirmed(limit, retry, retry_max):
        calls.append((limit, retry, retry_max, asyncio.get_running_loop().time()))
        if pages:
            return pages.pop(0)
        raise asyncio.CancelledError

    async def confirm(rows):
        confirmed.extend(rows)

    worker = worker_for(settings, lambda request: httpx.Response(200, text=""))
    worker.repo = SimpleNamespace(unconfirmed=unconfirmed, confirm_storage_batch=confirm)

    async def observed(rows):
        return rows

    worker.observed_rows = observed
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert [c[:3] for c in calls] == [
        (2, settings.observation_retry_seconds, settings.observation_retry_max_seconds)
    ] * 5
    assert len(confirmed) == 5
    assert calls[1][3] - calls[0][3] < 0.04, "a full batch should be followed immediately by another"
    assert calls[3][3] - calls[2][3] >= 0.04, "a partial batch should wait for the poll interval"


async def test_client_waits_longer_than_the_server_query_limit(settings):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text="")

    await worker_for(settings, handler).observed_rows([row(1)])
    server_limit = float(seen[0].url.params["max_execution_time"])
    client_limit = seen[0].extensions["timeout"]["read"]
    assert client_limit > server_limit


async def test_a_failed_full_batch_waits_for_the_poll_interval(settings, caplog):
    settings.observation_batch_size, settings.observation_poll_seconds = 2, 0.05
    calls = []

    async def unconfirmed(limit, retry, retry_max):
        calls.append(asyncio.get_running_loop().time())
        if len(calls) > 2:
            raise asyncio.CancelledError
        return [row(1), row(2)]

    async def confirm(rows):
        raise AssertionError("nothing may be confirmed while ClickHouse fails")

    worker = worker_for(settings, lambda request: httpx.Response(503, text="unavailable"))
    worker.repo = SimpleNamespace(unconfirmed=unconfirmed, confirm_storage_batch=confirm)
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert calls[1] - calls[0] >= 0.04, "a failure must not trigger an immediate next batch"
    assert "ingestion_storage_observation_unavailable: HTTPStatusError" in caplog.text
    assert "unavailable" not in caplog.text.replace("observation_unavailable", "")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("observation_batch_size", 0),
        ("observation_batch_size", 5001),
        ("observation_poll_seconds", 0.01),
        ("observation_retry_seconds", 0.1),
        ("observation_retry_max_seconds", 0.9),
    ],
)
def test_observation_limits_are_validated(name, value):
    settings = Settings(jwt_secret="x" * 40)
    setattr(settings, name, value)
    with pytest.raises(ValueError, match="storage observation"):
        settings.validate()
