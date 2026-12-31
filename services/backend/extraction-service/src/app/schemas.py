from __future__ import annotations

import json
from datetime import datetime
from functools import cached_property
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

PATIENT_REFERENCE_PREFIX = "Patient/"

# Tags that only describe how a point was ingested. They differ between otherwise
# identical copies of a reading and are dropped from the export.
INGESTION_TAGS = frozenset({"host"})
INGESTION_FIELDS = frozenset({"t_ingested"})


class TelemetryPoint(BaseModel):
    """Matches db_lord's TelemetryPointResponse."""

    measurement: str

    timestamp: datetime
    tags: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="allow")

    @property
    def patient_id(self) -> str | None:
        """The patient the point belongs to.

        The ingestion pipeline stores the patient as the `device-id` tag and as
        `device-id-reference=Patient/<id>`; older points only carry one of the two.
        """
        if self.tags.get("patient-id"):
            return self.tags["patient-id"]
        if self.tags.get("patient_id"):
            return self.tags["patient_id"]
        ref = self.tags.get("device-id-reference", "")
        if ref.startswith(PATIENT_REFERENCE_PREFIX):
            return ref[len(PATIENT_REFERENCE_PREFIX) :]
        return self.tags.get("device-id") or None

    @property
    def mapping_id(self) -> str | None:
        return self.tags.get("mapping_id")

    @property
    def dot_dependency_file_id(self) -> str | None:
        return self.tags.get("dot_dependency_file_id")

    @cached_property
    def reading_key(self) -> tuple:
        """Identity of a reading, ignoring how it was ingested.

        The same reading re-sent by the app is stored once per Telegraf pod that ingested it
        (different `host` tag and `t_ingested`), so those are left out of the key.
        """
        fields = {k: v for k, v in self.fields.items() if k not in INGESTION_FIELDS}
        record = fields.get("source_record_id")
        source = self.tags.get("source-key", "legacy")
        if record and source != "legacy":
            identity = json.dumps([source, record, self.fields.get("value"), self.tags.get("valueUnit"),
                                   self.fields.get("period_start"), self.fields.get("period_end")], default=str)
            return (self.measurement, self.patient_id, identity)
        source = (source, fields.get("source_platform"), fields.get("source_id"), fields.get("source_device_id"))
        return (self.measurement, self.patient_id, source, json.dumps(fields, sort_keys=True, default=str))


class MeasurementPoint(BaseModel):
    """One exported reading."""

    timestamp: datetime = Field(description="Time of the reading (UTC).")
    measurement: str = Field(description="Measurement type, e.g. `heart-rate` or `steps`.", examples=["heart-rate"])
    patient_id: str | None = Field(description="db-lord patient id the reading belongs to.")
    category: str | None = Field(
        default=None,
        description="Mapping category, e.g. `measurements.instantaneous`, `measurements.cumulative`.",
    )
    value: Any = Field(default=None, description="The reading's `value` field.")
    fields: dict[str, Any] = Field(default_factory=dict, description="All other fields of the reading.")
    tags: dict[str, str] = Field(default_factory=dict, description="Remaining tags of the reading.")

    @classmethod
    def from_telemetry(cls, point: TelemetryPoint) -> MeasurementPoint:
        fields = {k: v for k, v in point.fields.items() if k not in INGESTION_FIELDS}
        return cls(
            timestamp=point.timestamp,
            measurement=point.measurement,
            patient_id=point.patient_id,
            category=point.tags.get("category"),
            value=fields.pop("value", None),
            fields=fields,
            tags={k: v for k, v in point.tags.items() if k not in INGESTION_TAGS},
        )


class MeasurementPage(BaseModel):
    items: list[MeasurementPoint]
    has_more: bool = Field(default=False, description="Whether older readings exist beyond this page.")
    next_end: datetime | None = Field(
        default=None,
        description="Pass as `end` to fetch the next (older) page. Readings at exactly this time are already included.",
    )


class MeasurementType(BaseModel):
    measurement: str = Field(examples=["heart-rate"])
    field_keys: list[str] = Field(description="Fields stored for this measurement.", examples=[["value"]])


class FhirMappingResponse(BaseModel):
    """Matches db_lord's FHIRMappingResponse."""

    id: str
    version: str
    full_mapping: dict[str, Any]


class DotDependencyFileResponse(BaseModel):
    """Matches db_lord's DotDependencyFileResponse."""

    id: str
    version: str
    category: str
    digraph: dict[str, Any]
    mapping_id: str


class ErrorResponse(BaseModel):
    detail: str
