from collections.abc import AsyncIterator
from datetime import datetime
from uuid import UUID

from app.db.clickhouse.export import ExportFormat
from app.db.clickhouse.telemetry import ClickHouseTelemetryRepo
from app.telemetry.constants import TELEMETRY_DEFAULT_LIMIT
from app.telemetry.types import (
    MeasurementSummary,
    StructuredTelemetryItem,
    TelemetryTags,
    TelemetryWindowResult,
)


class TelemetryService:
    def __init__(self, repo: ClickHouseTelemetryRepo):
        self.repo = repo

    async def latest_timestamp(
        self,
        measurement: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tags: TelemetryTags | None = None,
        bucket: str | None = None,
    ) -> datetime | None:
        return await self.repo.latest_timestamp(measurement, start, end, tags, bucket)

    async def read_window(
        self,
        measurement: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tags: TelemetryTags | None = None,
        fields: list[str] | None = None,
        limit: int = TELEMETRY_DEFAULT_LIMIT,
        bucket: str | None = None,
    ) -> TelemetryWindowResult[StructuredTelemetryItem]:
        return await self.repo.read_window(measurement, start, end, tags, fields, limit, bucket)

    async def read_lines(
        self,
        measurement: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tags: TelemetryTags | None = None,
        fields: list[str] | None = None,
        limit: int = TELEMETRY_DEFAULT_LIMIT,
        bucket: str | None = None,
    ) -> TelemetryWindowResult[bytes]:
        return await self.repo.read_lines(measurement, start, end, tags, fields, limit, bucket)

    def stream_lines(
        self,
        measurement: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tags: TelemetryTags | None = None,
        fields: list[str] | None = None,
        limit: int | None = None,
        bucket: str | None = None,
        max_points: int | None = None,
    ) -> AsyncIterator[bytes]:
        return self.repo.stream_lines(measurement, start, end, tags, fields, limit, bucket, max_points=max_points)

    async def export(
        self,
        file_format: ExportFormat,
        measurement: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tags: TelemetryTags | None = None,
        bucket: str | None = None,
    ) -> AsyncIterator[bytes]:
        return await self.repo.export(file_format, measurement, start, end, tags, bucket)

    async def measurements(
        self, bucket: str | None = None, measurement: str | None = None, patient_id: UUID | None = None
    ) -> list[MeasurementSummary]:
        return await self.repo.measurements(bucket, measurement, patient_id)

    async def tag_values(self, measurement: str, tag_key: str, limit: int, bucket: str | None = None) -> list[str]:
        return await self.repo.tag_values(measurement, tag_key, limit, bucket)
