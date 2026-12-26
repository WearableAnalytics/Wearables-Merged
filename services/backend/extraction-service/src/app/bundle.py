"""Writing a FHIR Bundle to a file, so that a download only starts when the Bundle is complete."""

from __future__ import annotations

import asyncio
import json
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from tempfile import TemporaryFile
from uuid import NAMESPACE_URL, uuid5

import orjson
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from src.fhir_serde.fhir_builder import FhirParser

from .fhir import ObservationBuilder, build_observation
from .points import reading_key
from .schemas import TelemetryPoint

BATCH_SIZE = 500


class EncryptedFile:
    """A temporary file with patient data. Its key is only in memory, so nobody can read what stays on the disk."""

    def __init__(self) -> None:
        self._file = TemporaryFile()  # noqa: SIM115 (close() closes it)
        self._cipher = AESGCM(AESGCM.generate_key(bit_length=256))
        self._sizes: list[int] = []

    @staticmethod
    def _nonce(block: int) -> bytes:
        return block.to_bytes(12, "big")  # must never repeat with the same key

    def write(self, data: bytes) -> None:
        encrypted = self._cipher.encrypt(self._nonce(len(self._sizes)), data, None)
        self._sizes.append(len(encrypted))
        self._file.write(encrypted)

    def blocks(self) -> Iterator[bytes]:
        self._file.seek(0)
        for block, size in enumerate(self._sizes):
            yield self._cipher.decrypt(self._nonce(block), self._file.read(size), None)

    def close(self) -> None:
        self._file.close()

    @property
    def closed(self) -> bool:
        return self._file.closed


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
) -> EncryptedFile:
    """Write a compressed Bundle with one Observation per reading that has a mapping. The caller closes the file."""
    file = EncryptedFile()
    try:
        await _write_entries(file, readings, builder, is_disconnected)
    except BaseException:
        file.close()
        raise
    return file


async def _write_entries(
    file: EncryptedFile,
    readings: AsyncIterator[TelemetryPoint],
    builder: ObservationBuilder,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> None:
    compressor = zlib.compressobj(level=1)
    separator = b""

    def write_batch(batch: list[tuple[FhirParser, TelemetryPoint]]) -> None:
        nonlocal separator
        file.write(compressor.compress(separator + b",".join(bundle_entry(*item) for item in batch)))
        separator = b","

    file.write(compressor.compress(b'{"resourceType":"Bundle","type":"collection","entry":['))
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
            await asyncio.to_thread(write_batch, batch)
            batch = []
    if batch:
        await asyncio.to_thread(write_batch, batch)
    file.write(compressor.compress(b"]}") + compressor.flush())


def read_bundle(file: EncryptedFile) -> Iterator[bytes]:
    decompressor = zlib.decompressobj()
    for block in file.blocks():
        if data := decompressor.decompress(block):
            yield data


class BundleResponse(StreamingResponse):
    """Sends the Bundle and closes its file, also when the client leaves before or during the download."""

    def __init__(self, file: EncryptedFile, **kwargs):
        super().__init__(read_bundle(file), media_type="application/fhir+json", **kwargs)
        self._file = file

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._file.close()
