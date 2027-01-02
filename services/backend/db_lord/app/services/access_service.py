from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictError, EntityNotFoundError
from app.schemas.access import (
    AccessGroupCreate,
    AccessGroupListResponse,
    AccessGroupMemberInfo,
    AccessGroupPatientInfo,
    AccessGroupResponse,
    AccessGroupUpdate,
    AccessPolicyMode,
    AccessPolicyResponse,
    PatientGrantCreate,
    PatientGrantListResponse,
    PatientGrantResponse,
    UserPatientAccessResponse,
)
from app.services.control_authority import authority_transaction
from app.services.control_service import audit


def _format_patient_name(name: str | None, patient_id: UUID) -> str:
    cleaned = (name or "").strip()
    return cleaned or str(patient_id)


class AccessService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _db_now(self) -> datetime:
        if self.db.get_bind().dialect.name == "postgresql":
            db_now = (await self.db.execute(text("SELECT now()"))).scalar_one()
            return db_now if db_now.tzinfo else db_now.replace(tzinfo=UTC)
        return datetime.now(UTC)

    async def _lookup_scope_id(self) -> UUID | None:
        if settings.TELEMETRY_SCOPE_ID is not None:
            return settings.TELEMETRY_SCOPE_ID

        row = (
            await self.db.execute(
                text("SELECT scope_id FROM telemetry.grafana_access_policy ORDER BY scope_id LIMIT 1")
            )
        ).first()
        if row is not None:
            return row[0]

        scope_row = (await self.db.execute(text("SELECT id FROM telemetry.scope ORDER BY id LIMIT 1"))).first()
        return scope_row[0] if scope_row is not None else None

    async def _resolve_scope_id(self) -> UUID:
        if settings.TELEMETRY_SCOPE_ID is not None:
            scope_id = settings.TELEMETRY_SCOPE_ID
            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.scope (id, code)
                    VALUES (:scope_id, :code)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"scope_id": scope_id, "code": str(scope_id)},
            )
            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.grafana_access_policy (scope_id, mode)
                    VALUES (:scope_id, 'approved_staff')
                    ON CONFLICT (scope_id) DO NOTHING
                    """
                ),
                {"scope_id": scope_id},
            )
            return scope_id

        row = (
            await self.db.execute(
                text("SELECT scope_id FROM telemetry.grafana_access_policy ORDER BY scope_id LIMIT 1")
            )
        ).first()
        if row is not None:
            scope_id = row[0]
            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.scope (id, code)
                    VALUES (:scope_id, :code)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"scope_id": scope_id, "code": str(scope_id)},
            )
            return scope_id

        scope_row = (await self.db.execute(text("SELECT id FROM telemetry.scope ORDER BY id LIMIT 1"))).first()
        if scope_row is not None:
            scope_id = scope_row[0]
        else:
            inserted = (
                await self.db.execute(
                    text(
                        "INSERT INTO telemetry.scope (code) VALUES ('default') "
                        "ON CONFLICT (code) DO UPDATE SET code = EXCLUDED.code RETURNING id"
                    )
                )
            ).first()
            scope_id = inserted[0]

        await self.db.execute(
            text(
                "INSERT INTO telemetry.grafana_access_policy (scope_id, mode) "
                "VALUES (:scope_id, 'approved_staff') ON CONFLICT (scope_id) DO NOTHING"
            ),
            {"scope_id": scope_id},
        )
        return scope_id

    async def _read_policy_mode(self, scope_id: UUID | None) -> AccessPolicyMode:
        if scope_id is None:
            return "approved_staff"
        row = (
            await self.db.execute(
                text("SELECT mode FROM telemetry.grafana_access_policy WHERE scope_id = :scope_id"),
                {"scope_id": scope_id},
            )
        ).first()
        return "patient_grants" if row and row[0] == "patient_grants" else "approved_staff"

    async def _ensure_subject_key(self, scope_id: UUID, patient_id: UUID) -> UUID:
        existing = (
            await self.db.execute(
                text(
                    "SELECT subject_key FROM telemetry.subject "
                    "WHERE scope_id = :scope_id AND patient_id = :patient_id"
                ),
                {"scope_id": scope_id, "patient_id": patient_id},
            )
        ).first()
        if existing is not None:
            return existing[0]

        patient = (
            await self.db.execute(
                text("SELECT id FROM public.patients WHERE id = :patient_id"),
                {"patient_id": patient_id},
            )
        ).first()
        if patient is None:
            raise EntityNotFoundError("Patient", str(patient_id))

        created = (
            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.subject (scope_id, patient_id)
                    VALUES (:scope_id, :patient_id)
                    ON CONFLICT (scope_id, patient_id) DO UPDATE SET patient_id = EXCLUDED.patient_id
                    RETURNING subject_key
                    """
                ),
                {"scope_id": scope_id, "patient_id": patient_id},
            )
        ).first()
        return created[0]

    async def _get_group(self, group_id: UUID) -> AccessGroupResponse:
        group = (
            await self.db.execute(
                text("SELECT id, name, description, created_at FROM telemetry.access_group WHERE id = :id"),
                {"id": group_id},
            )
        ).mappings().first()
        if group is None:
            raise EntityNotFoundError("AccessGroup", str(group_id))

        member_rows = (
            await self.db.execute(
                text(
                    """
                    SELECT gm.user_id, u.email, u.name, u.status, u.is_admin, u.roles, gm.created_at
                    FROM telemetry.access_group_member gm
                    JOIN public.control_users u ON u.id = gm.user_id
                    WHERE gm.group_id = :group_id
                    ORDER BY lower(u.email)
                    """
                ),
                {"group_id": group_id},
            )
        ).mappings().all()

        patient_rows = (
            await self.db.execute(
                text(
                    """
                    SELECT gp.patient_id, p.name, gp.created_at
                    FROM telemetry.access_group_patient gp
                    JOIN public.patients p ON p.id = gp.patient_id
                    WHERE gp.group_id = :group_id
                    ORDER BY lower(coalesce(p.name, '')), gp.patient_id
                    """
                ),
                {"group_id": group_id},
            )
        ).mappings().all()

        return AccessGroupResponse(
            id=group["id"],
            name=group["name"],
            description=group["description"],
            created_at=group["created_at"],
            members=[
                AccessGroupMemberInfo(
                    user_id=r["user_id"],
                    email=r["email"],
                    name=r["name"],
                    status=r["status"],
                    is_admin=bool(r["is_admin"]),
                    roles=list(r["roles"] or []),
                    added_at=r["created_at"],
                )
                for r in member_rows
            ],
            patients=[
                AccessGroupPatientInfo(
                    patient_id=r["patient_id"],
                    name=_format_patient_name(r["name"], r["patient_id"]),
                    added_at=r["created_at"],
                )
                for r in patient_rows
            ],
        )

    async def get_policy(self) -> AccessPolicyResponse:
        async with authority_transaction(self.db):
            scope_id = await self._lookup_scope_id()
            return AccessPolicyResponse(mode=await self._read_policy_mode(scope_id))

    async def set_policy(self, mode: AccessPolicyMode, actor_id: UUID | None = None) -> AccessPolicyResponse:
        async with authority_transaction(self.db):
            scope_id = await self._resolve_scope_id()
            await self.db.execute(
                text("UPDATE telemetry.grafana_access_policy SET mode = :mode WHERE scope_id = :scope_id"),
                {"mode": mode, "scope_id": scope_id},
            )
            audit(self.db, actor_id, "access.policy.update", scope_id, None, reason=mode)
            return AccessPolicyResponse(mode=mode)

    async def list_grants(self) -> PatientGrantListResponse:
        async with authority_transaction(self.db):
            scope_id = await self._lookup_scope_id()
            if scope_id is None:
                return PatientGrantListResponse(grants=[])

            rows = (
                await self.db.execute(
                    text(
                        """
                        SELECT
                            g.user_id,
                            u.email AS user_email,
                            u.name AS user_name,
                            s.patient_id,
                            p.name AS patient_name,
                            g.granted_by,
                            g.created_at,
                            g.expires_at
                        FROM telemetry.dashboard_grant g
                        JOIN public.control_users u ON u.id = g.user_id
                        JOIN telemetry.subject s ON s.scope_id = g.scope_id AND s.subject_key = g.subject_key
                        JOIN public.patients p ON p.id = s.patient_id
                        WHERE g.scope_id = :scope_id
                          AND g.revoked_at IS NULL
                          AND (g.expires_at IS NULL OR g.expires_at > now())
                        ORDER BY g.created_at DESC
                        """
                    ),
                    {"scope_id": scope_id},
                )
            ).mappings().all()

            return PatientGrantListResponse(
                grants=[
                    PatientGrantResponse(
                        user_id=row["user_id"],
                        user_email=row["user_email"],
                        user_name=row["user_name"],
                        patient_id=row["patient_id"],
                        patient_name=_format_patient_name(row["patient_name"], row["patient_id"]),
                        granted_by=row["granted_by"],
                        created_at=row["created_at"],
                        expires_at=row["expires_at"],
                    )
                    for row in rows
                ]
            )

    async def create_grant(self, item: PatientGrantCreate) -> PatientGrantResponse:
        async with authority_transaction(self.db):
            if item.expires_at is not None:
                exp = item.expires_at if item.expires_at.tzinfo else item.expires_at.replace(tzinfo=UTC)
                # Compare against DB time so Postgres CHECK (expires_at > created_at) never trips on clock skew
                db_now = await self._db_now()
                if exp <= max(db_now, datetime.now(UTC)):
                    raise HTTPException(422, "EXPIRES_AT_MUST_BE_IN_FUTURE")
            else:
                exp = None

            user = (
                await self.db.execute(
                    text("SELECT id, email, name, status FROM public.control_users WHERE id = :user_id"),
                    {"user_id": item.user_id},
                )
            ).mappings().first()
            if user is None:
                raise EntityNotFoundError("User", str(item.user_id))
            if user["status"] != "approved":
                raise HTTPException(422, "USER_NOT_APPROVED")

            patient = (
                await self.db.execute(
                    text("SELECT id, name FROM public.patients WHERE id = :patient_id"),
                    {"patient_id": item.patient_id},
                )
            ).mappings().first()
            if patient is None:
                raise EntityNotFoundError("Patient", str(item.patient_id))

            scope_id = await self._resolve_scope_id()
            subject_key = await self._ensure_subject_key(scope_id, item.patient_id)

            row = (
                await self.db.execute(
                    text(
                        """
                        INSERT INTO telemetry.dashboard_grant
                            (user_id, scope_id, subject_key, granted_by, created_at, expires_at, revoked_at)
                        VALUES
                            (:user_id, :scope_id, :subject_key, :granted_by, now(), :expires_at, NULL)
                        ON CONFLICT (user_id, scope_id, subject_key)
                        DO UPDATE SET
                            granted_by = EXCLUDED.granted_by,
                            created_at = now(),
                            expires_at = EXCLUDED.expires_at,
                            revoked_at = NULL
                        RETURNING created_at, expires_at
                        """
                    ),
                    {
                        "user_id": item.user_id,
                        "scope_id": scope_id,
                        "subject_key": subject_key,
                        "granted_by": item.granted_by,
                        "expires_at": exp,
                    },
                )
            ).mappings().first()

            audit(self.db, item.granted_by, "access.grant.create", f"{item.user_id}:{item.patient_id}", None)

            return PatientGrantResponse(
                user_id=item.user_id,
                user_email=user["email"],
                user_name=user["name"],
                patient_id=item.patient_id,
                patient_name=_format_patient_name(patient["name"], item.patient_id),
                granted_by=item.granted_by,
                created_at=row["created_at"],
                expires_at=row["expires_at"],
            )

    async def revoke_grant(self, user_id: UUID, patient_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            scope_id = await self._lookup_scope_id()
            if scope_id is None:
                raise EntityNotFoundError("PatientGrant", f"{user_id}:{patient_id}")

            result = await self.db.execute(
                text(
                    """
                    UPDATE telemetry.dashboard_grant AS g
                    SET revoked_at = now()
                    FROM telemetry.subject AS s
                    WHERE g.scope_id = s.scope_id
                      AND g.subject_key = s.subject_key
                      AND g.scope_id = :scope_id
                      AND g.user_id = :user_id
                      AND s.patient_id = :patient_id
                      AND g.revoked_at IS NULL
                    """
                ),
                {"scope_id": scope_id, "user_id": user_id, "patient_id": patient_id},
            )
            if result.rowcount == 0:
                raise EntityNotFoundError("PatientGrant", f"{user_id}:{patient_id}")
            audit(self.db, actor_id, "access.grant.revoke", f"{user_id}:{patient_id}", None)

    async def list_groups(self) -> AccessGroupListResponse:
        async with authority_transaction(self.db):
            group_rows = (
                await self.db.execute(
                    text(
                        "SELECT id, name, description, created_at "
                        "FROM telemetry.access_group ORDER BY lower(name), id"
                    )
                )
            ).mappings().all()

            member_rows = (
                await self.db.execute(
                    text(
                        """
                        SELECT gm.group_id, gm.user_id, u.email, u.name, u.status, u.is_admin, u.roles, gm.created_at
                        FROM telemetry.access_group_member gm
                        JOIN public.control_users u ON u.id = gm.user_id
                        ORDER BY lower(u.email)
                        """
                    )
                )
            ).mappings().all()

            patient_rows = (
                await self.db.execute(
                    text(
                        """
                        SELECT gp.group_id, gp.patient_id, p.name, gp.created_at
                        FROM telemetry.access_group_patient gp
                        JOIN public.patients p ON p.id = gp.patient_id
                        ORDER BY lower(coalesce(p.name, '')), gp.patient_id
                        """
                    )
                )
            ).mappings().all()

            members_by_group: dict[UUID, list[AccessGroupMemberInfo]] = {}
            for r in member_rows:
                members_by_group.setdefault(r["group_id"], []).append(
                    AccessGroupMemberInfo(
                        user_id=r["user_id"],
                        email=r["email"],
                        name=r["name"],
                        status=r["status"],
                        is_admin=bool(r["is_admin"]),
                        roles=list(r["roles"] or []),
                        added_at=r["created_at"],
                    )
                )

            patients_by_group: dict[UUID, list[AccessGroupPatientInfo]] = {}
            for r in patient_rows:
                patients_by_group.setdefault(r["group_id"], []).append(
                    AccessGroupPatientInfo(
                        patient_id=r["patient_id"],
                        name=_format_patient_name(r["name"], r["patient_id"]),
                        added_at=r["created_at"],
                    )
                )

            return AccessGroupListResponse(
                groups=[
                    AccessGroupResponse(
                        id=g["id"],
                        name=g["name"],
                        description=g["description"],
                        created_at=g["created_at"],
                        members=members_by_group.get(g["id"], []),
                        patients=patients_by_group.get(g["id"], []),
                    )
                    for g in group_rows
                ]
            )

    async def create_group(self, item: AccessGroupCreate) -> AccessGroupResponse:
        name = item.name.strip()
        if not name:
            raise HTTPException(422, "GROUP_NAME_REQUIRED")
        description = item.description.strip()
        try:
            async with authority_transaction(self.db):
                row = (
                    await self.db.execute(
                        text(
                            """
                            INSERT INTO telemetry.access_group (name, description, created_by)
                            VALUES (:name, :description, :created_by)
                            RETURNING id, name, description, created_at
                            """
                        ),
                        {"name": name, "description": description, "created_by": item.actor_id},
                    )
                ).mappings().first()
                audit(self.db, item.actor_id, "access.group.create", row["id"], None, reason=name)
                return AccessGroupResponse(
                    id=row["id"],
                    name=row["name"],
                    description=row["description"],
                    created_at=row["created_at"],
                    members=[],
                    patients=[],
                )
        except IntegrityError as exc:
            raise ConflictError("An access group with this name already exists") from exc

    async def update_group(self, group_id: UUID, item: AccessGroupUpdate) -> AccessGroupResponse:
        try:
            async with authority_transaction(self.db):
                existing = (
                    await self.db.execute(
                        text("SELECT id, name, description, created_at FROM telemetry.access_group WHERE id = :id"),
                        {"id": group_id},
                    )
                ).mappings().first()
                if existing is None:
                    raise EntityNotFoundError("AccessGroup", str(group_id))

                new_name = item.name.strip() if item.name is not None else existing["name"]
                if not new_name:
                    raise HTTPException(422, "GROUP_NAME_REQUIRED")
                new_description = item.description.strip() if item.description is not None else existing["description"]

                await self.db.execute(
                    text("UPDATE telemetry.access_group SET name = :name, description = :description WHERE id = :id"),
                    {"id": group_id, "name": new_name, "description": new_description},
                )
                audit(self.db, item.actor_id, "access.group.update", group_id, None, reason=new_name)
                return await self._get_group(group_id)
        except IntegrityError as exc:
            raise ConflictError("An access group with this name already exists") from exc

    async def delete_group(self, group_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            result = await self.db.execute(
                text("DELETE FROM telemetry.access_group WHERE id = :id"),
                {"id": group_id},
            )
            if result.rowcount == 0:
                raise EntityNotFoundError("AccessGroup", str(group_id))
            audit(self.db, actor_id, "access.group.delete", group_id, None)

    async def add_group_member(self, group_id: UUID, user_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            group = (
                await self.db.execute(text("SELECT id FROM telemetry.access_group WHERE id = :id"), {"id": group_id})
            ).first()
            if group is None:
                raise EntityNotFoundError("AccessGroup", str(group_id))

            user = (
                await self.db.execute(
                    text("SELECT id, status FROM public.control_users WHERE id = :id"),
                    {"id": user_id},
                )
            ).mappings().first()
            if user is None:
                raise EntityNotFoundError("User", str(user_id))
            if user["status"] != "approved":
                raise HTTPException(422, "USER_NOT_APPROVED")

            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.access_group_member (group_id, user_id, added_by)
                    VALUES (:group_id, :user_id, :added_by)
                    ON CONFLICT (group_id, user_id) DO NOTHING
                    """
                ),
                {"group_id": group_id, "user_id": user_id, "added_by": actor_id},
            )
            audit(self.db, actor_id, "access.group.member.add", f"{group_id}:{user_id}", None)

    async def remove_group_member(self, group_id: UUID, user_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            result = await self.db.execute(
                text("DELETE FROM telemetry.access_group_member WHERE group_id = :group_id AND user_id = :user_id"),
                {"group_id": group_id, "user_id": user_id},
            )
            if result.rowcount == 0:
                raise EntityNotFoundError("AccessGroupMember", f"{group_id}:{user_id}")
            audit(self.db, actor_id, "access.group.member.remove", f"{group_id}:{user_id}", None)

    async def add_group_patient(self, group_id: UUID, patient_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            group = (
                await self.db.execute(text("SELECT id FROM telemetry.access_group WHERE id = :id"), {"id": group_id})
            ).first()
            if group is None:
                raise EntityNotFoundError("AccessGroup", str(group_id))

            scope_id = await self._resolve_scope_id()
            await self._ensure_subject_key(scope_id, patient_id)

            await self.db.execute(
                text(
                    """
                    INSERT INTO telemetry.access_group_patient (group_id, patient_id, added_by)
                    VALUES (:group_id, :patient_id, :added_by)
                    ON CONFLICT (group_id, patient_id) DO NOTHING
                    """
                ),
                {"group_id": group_id, "patient_id": patient_id, "added_by": actor_id},
            )
            audit(self.db, actor_id, "access.group.patient.add", f"{group_id}:{patient_id}", None)

    async def remove_group_patient(self, group_id: UUID, patient_id: UUID, actor_id: UUID | None = None) -> None:
        async with authority_transaction(self.db):
            result = await self.db.execute(
                text(
                    "DELETE FROM telemetry.access_group_patient "
                    "WHERE group_id = :group_id AND patient_id = :patient_id"
                ),
                {"group_id": group_id, "patient_id": patient_id},
            )
            if result.rowcount == 0:
                raise EntityNotFoundError("AccessGroupPatient", f"{group_id}:{patient_id}")
            audit(self.db, actor_id, "access.group.patient.remove", f"{group_id}:{patient_id}", None)

    async def get_user_patient_access(self, user_id: UUID) -> UserPatientAccessResponse:
        async with authority_transaction(self.db):
            scope_id = await self._lookup_scope_id()
            mode = await self._read_policy_mode(scope_id)

            user = (
                await self.db.execute(
                    text("SELECT status, is_admin FROM public.control_users WHERE id = :user_id"),
                    {"user_id": user_id},
                )
            ).mappings().first()

            if user is None or user["status"] != "approved":
                return UserPatientAccessResponse(mode=mode, unrestricted=False, patient_ids=[])

            if user["is_admin"] or mode == "approved_staff":
                return UserPatientAccessResponse(mode=mode, unrestricted=True, patient_ids=[])

            if scope_id is not None:
                rows = (
                    await self.db.execute(
                        text(
                            """
                            SELECT DISTINCT patient_id
                            FROM (
                                SELECT s.patient_id
                                FROM telemetry.dashboard_grant g
                                JOIN telemetry.subject s
                                  ON s.scope_id = g.scope_id AND s.subject_key = g.subject_key
                                WHERE g.user_id = :user_id
                                  AND g.scope_id = :scope_id
                                  AND g.revoked_at IS NULL
                                  AND (g.expires_at IS NULL OR g.expires_at > now())
                                UNION
                                SELECT gp.patient_id
                                FROM telemetry.access_group_member gm
                                JOIN telemetry.access_group_patient gp ON gp.group_id = gm.group_id
                                WHERE gm.user_id = :user_id
                            ) AS allowed
                            ORDER BY patient_id
                            """
                        ),
                        {"user_id": user_id, "scope_id": scope_id},
                    )
                ).scalars().all()
            else:
                rows = (
                    await self.db.execute(
                        text(
                            """
                            SELECT DISTINCT gp.patient_id
                            FROM telemetry.access_group_member gm
                            JOIN telemetry.access_group_patient gp ON gp.group_id = gm.group_id
                            WHERE gm.user_id = :user_id
                            ORDER BY gp.patient_id
                            """
                        ),
                        {"user_id": user_id},
                    )
                ).scalars().all()

            return UserPatientAccessResponse(mode=mode, unrestricted=False, patient_ids=list(rows))
