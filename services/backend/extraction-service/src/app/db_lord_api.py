from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

import httpx

from .schemas import DotDependencyFileResponse, FhirMappingResponse, TelemetryPoint


class DbLordApi:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def has_telemetry_access(self) -> bool:
        try:
            response = await self._client.head("/telemetry/ready", timeout=2.0)
        except httpx.RequestError:
            return False
        return response.status_code == 204

    async def stream_telemetry(
        self,
        *,
        measurement: str | None,
        start: datetime,
        end: datetime | None = None,
        tags: dict[str, str] | None = None,
    ) -> AsyncIterator[TelemetryPoint]:
        """Stream structured telemetry from db_lord, newest first, for the whole time range."""
        params: dict[str, str] = {"start": start.isoformat()}
        if measurement:
            params["measurement"] = measurement
        if end:
            params["end"] = end.isoformat()
        # db_lord treats unknown query params as tag filters (e.g. ?device-id=...).
        params.update(tags or {})

        async with self._client.stream("GET", "/telemetry/stream", params=params) as r:
            r.raise_for_status()
            # Not aiter_lines(): it also splits at characters such as U+2028, which JSON allows in strings.
            rest = b""
            async for data in r.aiter_bytes():
                *lines, rest = (rest + data).split(b"\n")
                for line in lines:
                    yield TelemetryPoint.model_validate_json(line)
            if rest:
                yield TelemetryPoint.model_validate_json(rest)

    async def list_measurements(self) -> list[dict]:
        r = await self._client.get("/telemetry/measurements")
        r.raise_for_status()
        return r.json()

    async def get_fhir_mapping(self, mapping_id: str) -> FhirMappingResponse:
        r = await self._client.get(f"/fhir-mappings/{mapping_id}")
        r.raise_for_status()
        return FhirMappingResponse.model_validate(r.json())

    async def get_dot_dependency_file(self, file_id: str) -> DotDependencyFileResponse:
        r = await self._client.get(f"/fhir-mappings/dot_dependency_file/{file_id}")
        r.raise_for_status()
        return DotDependencyFileResponse.model_validate(r.json())
