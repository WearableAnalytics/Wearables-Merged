import asyncio
import json
from datetime import UTC, datetime

import httpx

from src.app.db_lord_api import DbLordApi


def test_stream_telemetry_reads_lines_split_across_chunks():
    readings = [
        {"measurement": "note", "timestamp": f"2026-01-0{day}T00:00:00Z", "fields": {"text": "a\u2028b", "n": day}}
        for day in (2, 1)
    ]
    body = "".join(json.dumps(reading, ensure_ascii=False) + "\n" for reading in readings).encode()

    async def chunks():
        for start in range(0, len(body), 7):
            yield body[start : start + 7]

    async def read():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=chunks()))
        async with httpx.AsyncClient(transport=transport, base_url="http://db-lord") as client:
            stream = DbLordApi(client).stream_telemetry(measurement=None, start=datetime(2026, 1, 1, tzinfo=UTC))
            return [point.fields async for point in stream]

    assert asyncio.run(read()) == [{"text": "a\u2028b", "n": 2}, {"text": "a\u2028b", "n": 1}]
