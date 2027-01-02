from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.control_auth import require_control_read, require_control_write
from app.api.dependencies import PgSessionDep
from app.schemas.access import (
    AccessGroupCreate,
    AccessGroupListResponse,
    AccessGroupMemberAdd,
    AccessGroupPatientAdd,
    AccessGroupResponse,
    AccessGroupUpdate,
    AccessPolicyResponse,
    AccessPolicyUpdate,
    PatientGrantCreate,
    PatientGrantListResponse,
    PatientGrantResponse,
    UserPatientAccessResponse,
)
from app.services.access_service import AccessService

router = APIRouter()
read = [Depends(require_control_read)]
write = [Depends(require_control_write)]


def get_access_service(db: PgSessionDep) -> AccessService:
    return AccessService(db)


Service = Annotated[AccessService, Depends(get_access_service)]


@router.get("/policy", response_model=AccessPolicyResponse, dependencies=read)
async def get_access_policy(svc: Service):
    return await svc.get_policy()


@router.put("/policy", response_model=AccessPolicyResponse, dependencies=write)
async def update_access_policy(item: AccessPolicyUpdate, svc: Service):
    return await svc.set_policy(item.mode, actor_id=item.actor_id)


@router.get("/grants", response_model=PatientGrantListResponse, dependencies=write)
async def list_patient_grants(svc: Service):
    return await svc.list_grants()


@router.post("/grants", response_model=PatientGrantResponse, status_code=201, dependencies=write)
async def create_patient_grant(item: PatientGrantCreate, svc: Service):
    return await svc.create_grant(item)


ActorIdQuery = Annotated[UUID | None, Query()]


@router.delete("/grants/{user_id:uuid}/{patient_id:uuid}", dependencies=write)
async def revoke_patient_grant(
    user_id: UUID,
    patient_id: UUID,
    svc: Service,
    actor_id: ActorIdQuery = None,
):
    await svc.revoke_grant(user_id, patient_id, actor_id=actor_id)
    return {"ok": True}


@router.get("/groups", response_model=AccessGroupListResponse, dependencies=write)
async def list_access_groups(svc: Service):
    return await svc.list_groups()


@router.post("/groups", response_model=AccessGroupResponse, status_code=201, dependencies=write)
async def create_access_group(item: AccessGroupCreate, svc: Service):
    return await svc.create_group(item)


@router.patch("/groups/{group_id:uuid}", response_model=AccessGroupResponse, dependencies=write)
async def update_access_group(group_id: UUID, item: AccessGroupUpdate, svc: Service):
    return await svc.update_group(group_id, item)


@router.delete("/groups/{group_id:uuid}", dependencies=write)
async def delete_access_group(
    group_id: UUID,
    svc: Service,
    actor_id: ActorIdQuery = None,
):
    await svc.delete_group(group_id, actor_id=actor_id)
    return {"ok": True}


@router.post("/groups/{group_id:uuid}/members", dependencies=write)
async def add_group_member(group_id: UUID, item: AccessGroupMemberAdd, svc: Service):
    await svc.add_group_member(group_id, item.user_id, actor_id=item.actor_id)
    return {"ok": True}


@router.delete("/groups/{group_id:uuid}/members/{user_id:uuid}", dependencies=write)
async def remove_group_member(
    group_id: UUID,
    user_id: UUID,
    svc: Service,
    actor_id: ActorIdQuery = None,
):
    await svc.remove_group_member(group_id, user_id, actor_id=actor_id)
    return {"ok": True}


@router.post("/groups/{group_id:uuid}/patients", dependencies=write)
async def add_group_patient(group_id: UUID, item: AccessGroupPatientAdd, svc: Service):
    await svc.add_group_patient(group_id, item.patient_id, actor_id=item.actor_id)
    return {"ok": True}


@router.delete("/groups/{group_id:uuid}/patients/{patient_id:uuid}", dependencies=write)
async def remove_group_patient(
    group_id: UUID,
    patient_id: UUID,
    svc: Service,
    actor_id: ActorIdQuery = None,
):
    await svc.remove_group_patient(group_id, patient_id, actor_id=actor_id)
    return {"ok": True}


@router.get("/users/{user_id:uuid}/patients", response_model=UserPatientAccessResponse, dependencies=read)
async def get_user_patient_access(user_id: UUID, svc: Service):
    return await svc.get_user_patient_access(user_id)
