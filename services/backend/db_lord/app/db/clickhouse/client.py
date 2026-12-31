"""Connection to ClickHouse."""

import asyncio
from urllib.parse import urlsplit

from clickhouse_connect import get_async_client
from clickhouse_connect.driver.asyncclient import AsyncClient

# The library tries twice, so an unreachable server fails after 5 seconds.
CONNECT_SECONDS = 2.5
MAX_CONNECTIONS = 100


class ClickHouseClient:
    """Connects on first use and again after a failure, so db_lord can start while ClickHouse is down."""

    def __init__(self, url: str, user: str, password: str, timeout_seconds: float) -> None:
        server = urlsplit(url)
        self._options = {
            "interface": server.scheme,
            "host": server.hostname,
            "port": server.port or (443 if server.scheme == "https" else 80),
            "username": user,
            "password": password,
            "connect_timeout": CONNECT_SECONDS,
            "send_receive_timeout": timeout_seconds,
            "connector_limit_per_host": MAX_CONNECTIONS,
            # raw_stream does not unpack compressed output.
            "compress": False,
            # ClickHouse runs only one query at a time per session.
            "autogenerate_session_id": False,
            "settings": {"max_execution_time": timeout_seconds},
        }
        self._connecting: asyncio.Task[AsyncClient] | None = None

    async def get(self) -> AsyncClient:
        task = self._connecting
        if task is None or (task.done() and (task.cancelled() or task.exception())):
            task = self._connecting = asyncio.create_task(get_async_client(**self._options))
        # Requests that arrive together share one attempt, so none of them may cancel it.
        return await asyncio.shield(task)

    async def close(self) -> None:
        if self._connecting is None:
            return
        self._connecting.cancel()
        [client] = await asyncio.gather(self._connecting, return_exceptions=True)
        if isinstance(client, AsyncClient):
            await client.close()
