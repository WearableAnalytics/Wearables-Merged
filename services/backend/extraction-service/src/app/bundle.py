"""Writing a FHIR Bundle to a file, so that a download only starts when the Bundle is complete."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from gzip import GzipFile
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import NAMESPACE_URL, uuid5

import orjson
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from src.fhir_serde.fhir_builder import FhirParser

from .fhir import ObservationBuilder, build_observation
from .points import reading_key
from .schemas import TelemetryPoint

BATCH_SIZE = 500
CHUNK_BYTES = 256 * 1024


def _dumps(resource: dict) -> bytes:
    try:
        return orjson.dumps(resource)
    except TypeError:  # orjson has no integers above 64 bits
        return json.dumps(resource, ensure_ascii=False).encode()


def bundle_entry(parser: FhirParser, point: TelemetryPoint) -> bytes:
    observation = build_observation(parser, point)
    reading = json.dumps([point.timestamp.isoformat(), reading_key(point)], sort_keys=True, default=str)
    resource_id = str(uuid5(NAMESPACE_URL, reading))
    observation["id"] = resource_id
    return _dumps({"fullUrl": f"urn:uuid:{resource_id}", "resource": observation})


async def write_bundle(
    readings: AsyncIterator[TelemetryPoint],
    builder: ObservationBuilder,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> BinaryIO:
    """Write a gzipped Bundle with one Observation per reading that has a mapping to a temporary file."""
    file = TemporaryFile()  # noqa: SIM115 (BundleResponse closes it)
    try:
        await _write_entries(file, readings, builder, is_disconnected)
    except BaseException:
        file.close()
        raise
    return file


async def _write_entries(
    file: BinaryIO,
    readings: AsyncIterator[TelemetryPoint],
    builder: ObservationBuilder,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> None:
    separator = b""

    def write_batch(output: GzipFile, batch: list[tuple[FhirParser, TelemetryPoint]]) -> None:
        nonlocal separator
        output.write(separator + b",".join(bundle_entry(*item) for item in batch))
        separator = b","

    with GzipFile(fileobj=file, mode="wb", compresslevel=1) as output:
        output.write(b'{"resourceType":"Bundle","type":"collection","entry":[')
        batch = []
        async for point in readings:
            parser = await builder.parser_for(point)
            if parser is None:
                continue
            batch.append((parser, point))
            if len(batch) == BATCH_SIZE:
                if await is_disconnected():
                    raise ClientDisconnect
                # In a thread, so that other requests are answered meanwhile.
                await asyncio.to_thread(write_batch, output, batch)
                batch = []
        if batch:
            await asyncio.to_thread(write_batch, output, batch)
        output.write(b"]}")


def read_bundle(file: BinaryIO) -> Iterator[bytes]:
    file.seek(0)
    with GzipFile(fileobj=file) as bundle:
        while data := bundle.read(CHUNK_BYTES):
            yield data


class BundleResponse(StreamingResponse):
    """Sends the Bundle and closes its file, also when the client leaves before or during the download."""

    def __init__(self, file: BinaryIO, **kwargs):
        super().__init__(read_bundle(file), media_type="application/fhir+json", **kwargs)
        self._file = file

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._file.close()
