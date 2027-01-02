from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AccessPolicyMode = Literal["approved_staff", "patient_grants"]


class AccessModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccessPolicyResponse(BaseModel):
    mode: AccessPolicyMode


class AccessPolicyUpdate(AccessModel):
    mode: AccessPolicyMode
    actor_id: UUID | None = None


class PatientGrantCreate(AccessModel):
    user_id: UUID
    patient_id: UUID
    granted_by: UUID
    expires_at: datetime | None = None


class PatientGrantResponse(BaseModel):
    user_id: UUID
    user_email: str
    user_name: str | None = None
    patient_id: UUID
    patient_name: str
    granted_by: UUID
    created_at: datetime
    expires_at: datetime | None = None


class PatientGrantListResponse(BaseModel):
    grants: list[PatientGrantResponse]


class AccessGroupCreate(AccessModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    actor_id: UUID | None = None


class AccessGroupUpdate(AccessModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    actor_id: UUID | None = None


class AccessGroupMemberAdd(AccessModel):
    user_id: UUID
    actor_id: UUID | None = None


class AccessGroupPatientAdd(AccessModel):
    patient_id: UUID
    actor_id: UUID | None = None


class AccessGroupMemberInfo(BaseModel):
    user_id: UUID
    email: str
    name: str | None = None
    status: str = "approved"
    is_admin: bool
    roles: list[str]
    added_at: datetime


class AccessGroupPatientInfo(BaseModel):
    patient_id: UUID
    name: str
    added_at: datetime


class AccessGroupResponse(BaseModel):
    id: UUID
    name: str
    description: str
    created_at: datetime
    members: list[AccessGroupMemberInfo] = Field(default_factory=list)
    patients: list[AccessGroupPatientInfo] = Field(default_factory=list)


class AccessGroupListResponse(BaseModel):
    groups: list[AccessGroupResponse]


class UserPatientAccessResponse(BaseModel):
    mode: AccessPolicyMode
    unrestricted: bool
    patient_ids: list[UUID] = Field(default_factory=list)
