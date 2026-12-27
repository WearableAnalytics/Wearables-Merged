from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, Field

from app.model_constants import HOSPITAL_CASE_ID_MAX_LEN

from .common import TunedBase, TunedUpdateBase
from .context import ContextResponse
from .device import DeviceResponse
from .patient import PatientResponse
from .wearable import WearableResponse


class CaseStatus(StrEnum):
    PLANNED = "PLANNED"
    ONGOING = "ONGOING"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"
    OTHER = "OTHER"


class CaseExpandableFields(StrEnum):
    DEVICES = "devices"
    WEARABLES = "wearables"
    CONTEXTS = "contexts"
    PATIENT = "patient"


class CaseBase(TunedBase):
    status: CaseStatus = Field(default=CaseStatus.PLANNED, description="Current lifecycle status of the case.")
    patient_id: UUID = Field(description="Patient identifier.")


class CaseCreate(CaseBase):
    pass


class CaseUpdate(TunedUpdateBase):
    status: CaseStatus | None = None
    patient_id: UUID | None = None


class CaseResponse(CaseBase):
    id: UUID
    hospital_case_id: str | None = Field(default=None, description="Hospital case number the case was created from.")


class ActiveCaseRequest(TunedBase):
    hospital_case_id: str = Field(
        min_length=1, max_length=HOSPITAL_CASE_ID_MAX_LEN, description="Stored if a new case is created."
    )


class ActiveCaseResponse(TunedBase):
    created: bool = Field(description="False if the patient already had an active case.")
    case: CaseResponse


# Expanded response shape
class CaseDeviceAssignmentExpandedResponse(TunedBase):
    assigned_from: AwareDatetime = Field(description="Assignment start timestamp.")
    assigned_to: AwareDatetime | None = Field(default=None, description="Assignment end timestamp when closed.")
    device: DeviceResponse = Field(description="Assigned device details.")


class CaseWearableAssignmentExpandedResponse(TunedBase):
    assigned_from: AwareDatetime = Field(description="Assignment start timestamp.")
    assigned_to: AwareDatetime | None = Field(default=None, description="Assignment end timestamp when closed.")
    wearable: WearableResponse = Field(description="Assigned wearable details.")


class CaseExpanded(CaseResponse):
    devices: list[CaseDeviceAssignmentExpandedResponse] = Field(
        default_factory=list,
        description="Expanded device assignments for the case.",
    )
    wearables: list[CaseWearableAssignmentExpandedResponse] = Field(
        default_factory=list,
        description="Expanded wearable assignments for the case.",
    )
    contexts: list[ContextResponse] = Field(default_factory=list, description="Contexts linked to the case.")
    patient: PatientResponse | None = Field(default=None, description="Expanded patient details.")
