import asyncio
from unittest.mock import AsyncMock

import pytest
from clickhouse_connect.driver.asyncclient import AsyncClient
from clickhouse_connect.driver.exceptions import OperationalError

from app.db.clickhouse import client as client_module
from app.db.clickhouse.client import ClickHouseClient

pytestmark = pytest.mark.anyio


@pytest.fixture
def connect(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(client_module, "get_async_client", connect)
    return connect


async def test_connects_again_after_a_failure_and_only_once_for_all_requests(connect):
    connected = AsyncMock(spec=AsyncClient)
    connect.side_effect = [OperationalError("down"), connected]
    client = ClickHouseClient("https://clickhouse", "reader", "synthetic", 30)
    with pytest.raises(OperationalError):
        await client.get()
    assert await asyncio.gather(client.get(), client.get()) == [connected, connected]
    assert connect.call_count == 2
    assert (connect.call_args.kwargs["interface"], connect.call_args.kwargs["port"]) == ("https", 443)
    await client.close()
    connected.close.assert_awaited_once()


async def test_a_cancelled_request_does_not_stop_the_connection_of_the_others(connect):
    release = asyncio.Event()

    async def slow(**_):
        await release.wait()
        return "connected"

    connect.side_effect = slow
    client = ClickHouseClient("http://clickhouse:8123", "reader", "synthetic", 30)
    first, second = asyncio.create_task(client.get()), asyncio.create_task(client.get())
    await asyncio.sleep(0)
    first.cancel()
    release.set()
    assert await second == "connected"
    assert connect.call_count == 1
