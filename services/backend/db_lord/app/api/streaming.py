import asyncio
from collections.abc import AsyncIterator, Coroutine
from functools import lru_cache
from typing import Annotated, Any

import orjson
from fastapi import HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, TypeAdapter

NDJSON_MEDIA_TYPE = "application/x-ndjson"
# Lines are sent together up to this size, because each sent chunk has a fixed cost.
CHUNK_BYTES = 64 * 1024
STREAM_BATCH_SIZE_DEFAULT = 500
STREAM_BATCH_SIZE_MAX = 10_000
StreamBatchSizeParam = Annotated[int, Query(ge=1, le=STREAM_BATCH_SIZE_MAX)]


@lru_cache(maxsize=64)
def _schema_adapter(schema: type[BaseModel]) -> TypeAdapter[Any]:
    return TypeAdapter(schema)


async def iter_ndjson(items: AsyncIterator[Any], schema: type[BaseModel] | None = None) -> AsyncIterator[bytes]:
    """
    Convert an async iterator of items to an async iterator of NDJSON bytes. If a Pydantic schema is provided,
    each item will be validated and serialized using the schema. Otherwise it will fall back to orjson serialization"""
    adapter = _schema_adapter(schema) if schema is not None else None
    chunk = bytearray()
    async for item in items:
        if adapter is None:
            chunk += orjson.dumps(item, option=orjson.OPT_APPEND_NEWLINE | orjson.OPT_UTC_Z)
        else:
            chunk += adapter.dump_json(adapter.validate_python(item)) + b"\n"
        if len(chunk) >= CHUNK_BYTES:
            yield bytes(chunk)
            chunk.clear()
    if chunk:
        yield bytes(chunk)


async def cancel_when_client_leaves[T](request: Request, work: Coroutine[Any, Any, T]) -> T:
    """Stop the work when the client disconnects. FastAPI itself only notices that once a response has started."""
    task = asyncio.create_task(work)

    async def watch() -> None:
        while not await request.is_disconnected():
            await asyncio.sleep(1)
        task.cancel()

    watcher = asyncio.create_task(watch())
    try:
        return await task
    except asyncio.CancelledError as error:
        current = asyncio.current_task()
        if current and current.cancelling():
            raise
        raise HTTPException(499, "The client closed the request") from error
    finally:
        watcher.cancel()


def stream_as_ndjson(items: AsyncIterator[Any], schema: type[BaseModel] | None = None) -> StreamingResponse:
    return StreamingResponse(iter_ndjson(items, schema=schema), media_type=NDJSON_MEDIA_TYPE)
