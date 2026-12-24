from uuid import UUID

from pydantic import AwareDatetime, Field

from app.core.json_types import JsonObject
from app.schemas.common import TunedBase


class TelemetryPointResponse(TunedBase):
    measurement: str = Field(description="Measurement name.")
    timestamp: AwareDatetime = Field(description="Timestamp of the grouped telemetry item.")
    tags: dict[str, str] = Field(
        default_factory=dict,
        description="Tags present on the grouped item.",
    )
    fields: JsonObject = Field(
        default_factory=dict,
        description="Field values grouped into one logical telemetry item.",
    )


class NewestPointsRequest(TunedBase):
    patient_ids: list[UUID] = Field(max_length=64, description="Up to 64 patients. Empty: only checks the connection.")


class NewestPointResponse(TelemetryPointResponse):
    last_hour: list[tuple[int, float]] | None = Field(
        default=None,
        description="Only for heart-rate: the readings of this source in the last hour, at most the newest one per "
        "minute, oldest first, each as [seconds since 1970, value].",
    )


class NewestPointsOfPatient(TunedBase):
    patient_id: UUID
    items: list[NewestPointResponse]


class NewestPointsResponse(TunedBase):
    generated_at: AwareDatetime = Field(description="When the points were read. No point is newer.")
    patients: list[NewestPointsOfPatient] = Field(description="In the order of the request, also without points.")


class MeasurementResponse(TunedBase):
    measurement: str = Field(description="Measurement name.")
    field_keys: list[str] = Field(description="Names of the fields that readings have.")
    tag_keys: list[str] = Field(description="Names of the tags that readings have.")
    source_keys: list[str] = Field(description="Data sources that sent readings.")
    first_timestamp: AwareDatetime = Field(description="Timestamp of the oldest reading.")
    last_timestamp: AwareDatetime = Field(description="Timestamp of the newest reading.")


class TelemetryWindowResponse(TunedBase):
    items: list[TelemetryPointResponse] = Field(default_factory=list)
    has_more: bool = Field(default=False, description="Whether older matching telemetry exists beyond this window.")
    next_end: AwareDatetime | None = Field(
        default=None,
        description="Exclusive end timestamp to use for the next older window request.",
    )
