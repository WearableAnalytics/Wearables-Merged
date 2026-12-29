import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from clickhouse_connect.driver.exceptions import DatabaseError, OperationalError

from app.config import Settings
from app.worker import Worker


class FakeClickHouse:
    def __init__(self, found=(), error=None):
        self.found, self.error, self.queries = found, error, []

    async def query(self, query, external_data):
        self.queries.append((query, external_data))
        if self.error:
            raise self.error
        return SimpleNamespace(result_rows=[(receipt_id,) for receipt_id in self.found])


def worker_for(settings, clickhouse=None, backend="clickhouse"):
    settings.telemetry_storage_backend = backend
    settings.clickhouse_receipt_url = "http://clickhouse:8123"
    settings.clickhouse_receipt_user, settings.clickhouse_receipt_password = "verifier", "secret"
    worker = Worker(SimpleNamespace(), SimpleNamespace(), settings)
    worker.clickhouse = clickhouse
    return worker


async def none_expired(max_age):
    return 0


@pytest.fixture
def sleeps(monkeypatch):
    """Record the sleeps the worker asks for without waiting."""
    requested = []

    async def sleep(seconds):
        requested.append(seconds)

    monkeypatch.setattr("app.worker.asyncio.sleep", sleep)
    return requested


def row(index):
    return {"id": uuid4(), "generation": 1, "output_sha256": f"{index:064x}", "timestamp_ns": 1_700_000_000 + index}


async def test_one_request_carries_the_whole_batch_as_an_external_table(settings):
    clickhouse = FakeClickHouse()
    rows = [row(i) for i in range(500)]
    await worker_for(settings, clickhouse).observed_rows(rows)
    [(query, wanted)] = clickhouse.queries
    assert wanted.query_params["wanted_structure"] == "receipt_id UUID, hash String, ts Int64"
    assert "analytics.receipt_index" in query
    assert str(rows[0]["id"]) not in query, "rows must not be placed in the URL"
    body = wanted.files[0].data.decode()
    assert all(f"{r['id']}\t{r['output_sha256']}\t{r['timestamp_ns']}" in body for r in rows)


async def test_only_rows_reported_by_clickhouse_are_returned(settings):
    rows = [row(i) for i in range(4)]
    worker = worker_for(settings, FakeClickHouse(found=[rows[1]["id"], rows[3]["id"]]))
    assert await worker.observed_rows(rows) == [rows[1], rows[3]]


async def test_clickhouse_error_raises_so_no_row_is_confirmed(settings):
    worker = worker_for(settings, FakeClickHouse(error=DatabaseError("boom")))
    with pytest.raises(DatabaseError):
        await worker.observed_rows([row(1)])


async def test_observe_drains_full_batches_without_sleeping_then_polls(settings, sleeps):
    settings.observation_batch_size, settings.observation_poll_seconds = 2, 0.05
    pages = [[row(1), row(2)], [row(3), row(4)], [row(5)], []]
    calls, confirmed = [], []

    async def unconfirmed(limit, retry, retry_max):
        calls.append((limit, retry, retry_max))
        if pages:
            return pages.pop(0)
        raise asyncio.CancelledError

    async def confirm(rows):
        confirmed.extend(rows)

    worker = worker_for(settings)
    worker.repo = SimpleNamespace(
        unconfirmed=unconfirmed, confirm_storage_batch=confirm, give_up_unverified=none_expired
    )

    async def observed(rows):
        return rows

    worker.observed_rows = observed
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert calls == [(2, settings.observation_retry_seconds, settings.observation_retry_max_seconds)] * 5
    assert len(confirmed) == 5
    assert sleeps == [0, 0, 0.05, 0.05], "only a full batch is followed immediately by another"


async def test_client_waits_longer_than_the_server_query_limit(settings, monkeypatch):
    connect = AsyncMock(return_value=FakeClickHouse())
    monkeypatch.setattr("app.worker.get_async_client", connect)
    await worker_for(settings).observed_rows([row(1)])
    options = connect.call_args.kwargs
    assert options["send_receive_timeout"] > options["settings"]["max_execution_time"]


async def test_connects_once_and_again_after_a_failure(settings, monkeypatch):
    connect = AsyncMock(side_effect=[OperationalError("down"), FakeClickHouse()])
    monkeypatch.setattr("app.worker.get_async_client", connect)
    worker = worker_for(settings)
    with pytest.raises(OperationalError):
        await worker.observed_rows([row(1)])
    await worker.observed_rows([row(1)])
    await worker.observed_rows([row(1)])
    assert connect.call_count == 2


async def test_a_failed_full_batch_waits_for_the_poll_interval(settings, caplog, sleeps):
    settings.observation_batch_size, settings.observation_poll_seconds = 2, 0.05
    pages = [[row(1), row(2)], [row(1), row(2)]]

    async def unconfirmed(limit, retry, retry_max):
        if pages:
            return pages.pop(0)
        raise asyncio.CancelledError

    async def confirm(rows):
        raise AssertionError("nothing may be confirmed while ClickHouse fails")

    worker = worker_for(settings, FakeClickHouse(error=DatabaseError("unavailable")))
    worker.repo = SimpleNamespace(
        unconfirmed=unconfirmed, confirm_storage_batch=confirm, give_up_unverified=none_expired
    )
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert sleeps == [0.05, 0.05], "a failure must not trigger an immediate next batch"
    assert "ingestion_storage_observation_unavailable: DatabaseError" in caplog.text
    assert "unavailable" not in caplog.text.replace("observation_unavailable", "")


async def test_records_past_the_give_up_age_are_counted_and_logged(settings, caplog):
    from app.metrics import STORAGE_UNVERIFIED

    ages = []

    async def give_up(max_age):
        ages.append(max_age)
        return 3

    async def unconfirmed(limit, retry, retry_max):
        raise asyncio.CancelledError

    worker = worker_for(settings)
    worker.repo = SimpleNamespace(give_up_unverified=give_up, unconfirmed=unconfirmed)
    before = STORAGE_UNVERIFIED._value.get()
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert ages == [settings.observation_give_up_seconds]
    assert STORAGE_UNVERIFIED._value.get() - before == 3
    assert "ingestion_storage_unverified: 3" in caplog.text


async def test_influxdb_confirms_each_row_every_five_seconds_and_never_gives_up(settings, monkeypatch):
    settings.influxdb_token = "token"
    rows = [row(i) for i in range(3)]
    claims, confirmed, sleeps = [], [], []

    async def unconfirmed(*args):
        claims.append(args)
        return rows

    async def observed(candidate):
        if candidate is rows[2]:
            raise httpx.ConnectError("unavailable")
        return True

    async def confirm(batch):
        confirmed.append(batch)

    async def sleep(seconds):
        sleeps.append(seconds)
        raise asyncio.CancelledError

    worker = worker_for(settings, backend="influxdb")
    worker.repo = SimpleNamespace(unconfirmed=unconfirmed, confirm_storage_batch=confirm)
    worker.storage_observed = observed
    monkeypatch.setattr("app.worker.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await worker.observe()
    assert claims == [()], "the repository defaults apply: 16 records, 10 seconds between checks"
    assert confirmed == [[rows[0]], [rows[1]]], "a failure keeps the rows confirmed before it"
    assert sleeps == [5]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("observation_batch_size", 0),
        ("observation_batch_size", 5001),
        ("observation_poll_seconds", 0.01),
        ("observation_retry_seconds", 0.1),
        ("observation_retry_max_seconds", 0.9),
        ("observation_give_up_seconds", 60),
        ("observation_give_up_seconds", 21 * 86400),
    ],
)
def test_observation_limits_are_validated(name, value):
    settings = Settings(jwt_secret="x" * 40)
    setattr(settings, name, value)
    with pytest.raises(ValueError, match="storage observation"):
        settings.validate()
