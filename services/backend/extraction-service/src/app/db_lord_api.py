from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

import httpx

from .schemas import DotDependencyFileResponse, FhirMappingResponse, TelemetryPoint

# db_lord answers when the file is complete, after at most 270 seconds.
EXPORT_TIMEOUT_SECONDS = 290.0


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
        patient_id: str | None = None,
    ) -> AsyncIterator[TelemetryPoint]:
        """Stream structured telemetry from db_lord, newest first, for the whole time range."""
        params: dict[str, str] = {"start": start.isoformat()}
        if measurement:
            params["measurement"] = measurement
        if end:
            params["end"] = end.isoformat()
        if patient_id:
            params["patient_id"] = patient_id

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

    async def open_export(
        self,
        file_format: str,
        *,
        measurement: str | None,
        start: datetime,
        end: datetime | None,
        patient_id: str | None,
        source_key: str | None,
    ) -> httpx.Response:
        """Request an export file. The caller reads and closes the response."""
        params = {
            "measurement": measurement,
            "start": start.isoformat(),
            "end": end and end.isoformat(),
            "patient_id": patient_id,
            "source-key": source_key,
        }
        request = self._client.build_request(
            "GET",
            f"/telemetry/export.{file_format}",
            params={name: value for name, value in params.items() if value},
            timeout=EXPORT_TIMEOUT_SECONDS,
        )
        return await self._client.send(request, stream=True)

    async def latest_timestamp(
        self, *, measurement: str | None, start: datetime, end: datetime, patient_id: str
    ) -> datetime | None:
        params = {"start": start.isoformat(), "end": end.isoformat(), "patient_id": patient_id}
        if measurement:
            params["measurement"] = measurement
        r = await self._client.get("/telemetry/latest", params=params)
        r.raise_for_status()
        latest = r.json()["latest_timestamp"]
        return datetime.fromisoformat(latest) if latest else None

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
