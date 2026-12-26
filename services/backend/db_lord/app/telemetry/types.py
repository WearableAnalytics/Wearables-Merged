from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict

from app.core.json_types import JsonObject

type TelemetryTagValues = list[str]
type TelemetryTagInput = str | TelemetryTagValues
type TelemetryTags = dict[str, TelemetryTagValues]
type TelemetryRecordTags = dict[str, str]


class StructuredTelemetryItem(TypedDict):
    timestamp: datetime
    measurement: str
    tags: TelemetryRecordTags
    fields: JsonObject


class NewestPoint(StructuredTelemetryItem):
    last_hour: list[tuple[int, float]] | None


@dataclass(frozen=True)
class TelemetryWindowResult[TItem]:
    items: list[TItem]
    has_more: bool
    next_end: datetime | None


@dataclass(frozen=True)
class MeasurementSummary:
    measurement: str
    field_keys: list[str]
    tag_keys: list[str]
    source_keys: list[str]
    first_timestamp: datetime
    last_timestamp: datetime
