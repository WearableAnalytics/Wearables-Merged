from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.core.exceptions import EntityNotFoundError
from app.db.postgres.orm import Case, Patient
from app.db.postgres.repos.patient_repo import PatientRepo
from app.schemas.case import CaseStatus
from app.schemas.patient import PatientCreate, PatientUpdate
from app.services.base import BaseService


class PatientService(BaseService[Patient, PatientCreate, PatientUpdate, PatientRepo]):
    def __init__(self, repo: PatientRepo):
        super().__init__(repo)

    async def get_cases(self, id: UUID) -> Sequence[Case]:
        patient = await self.repo.get_with_cases(id)
        if not patient:
            raise EntityNotFoundError("Patient", id)
        return list(patient.cases)

    async def may_view(self, id: UUID, viewer: UUID) -> bool:
        """Whether the dashboards show this patient's data to this user. Without a configured scope, nobody."""
        scope = settings.TELEMETRY_SCOPE_ID
        return scope is not None and await self.repo.may_view(id, viewer, scope)

    async def get_or_create_active_case(self, id: UUID, hospital_case_id: str) -> tuple[Case, bool]:
        async with self.db.begin():
            # The lock makes parallel requests for the same patient wait, so only one creates a case.
            if not await self.db.scalar(select(Patient.id).where(Patient.id == id).with_for_update()):
                raise EntityNotFoundError("Patient", id)
            active = await self.db.scalar(
                select(Case)
                .where(Case.patient_id == id, Case.status.in_([CaseStatus.PLANNED, CaseStatus.ONGOING]))
                .order_by(Case.id.desc())
                .limit(1)
            )
            if active:
                return active, False
            case = Case(patient_id=id, status=CaseStatus.PLANNED, hospital_case_id=hospital_case_id)
            self.db.add(case)
            await self.db.flush()
            return case, True
