from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.postgres.orm import Patient
from app.db.postgres.repos.base import BaseRepo
from app.schemas.patient import PatientCreate, PatientUpdate

# The rules of the patient dashboards (gitops/apps/platform/clickhouse-telemetry/sql/grafana.sql), from the same views.
MAY_VIEW = text("""
    SELECT EXISTS (
        SELECT 1 FROM telemetry.grafana_patients p
        WHERE p.scope_id = :scope AND p.patient_id = :patient
            AND EXISTS (SELECT 1 FROM telemetry.grafana_staff WHERE user_id = :viewer)
            AND (p.access_mode = 'approved_staff' OR EXISTS (
                SELECT 1 FROM telemetry.grafana_grants g
                WHERE g.scope_id = p.scope_id AND g.subject_key = p.subject_key AND g.user_id = :viewer
            ))
    )
""")


class PatientRepo(BaseRepo[Patient, PatientCreate, PatientUpdate]):
    def __init__(self, db: AsyncSession):
        super().__init__(Patient, db)

    async def get_with_cases(self, id: UUID) -> Patient | None:
        """Fetch a patient with related cases preloaded for expanded reads."""
        query = select(Patient).where(Patient.id == id).options(selectinload(Patient.cases))
        return await self.db.scalar(query)

    async def may_view(self, id: UUID, viewer: UUID, scope: UUID) -> bool:
        return bool(await self.db.scalar(MAY_VIEW, {"patient": id, "viewer": viewer, "scope": scope}))
