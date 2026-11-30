"""Add case identity registration, dashboard grants and the Grafana access views.

Roles and their grants are provisioned per environment.
"""

from alembic import op

revision = "b9ea4c9b987a"
down_revision = "f89ae5545f7a"
branch_labels = None
depends_on = None

REGISTER_CASE_IDENTITY = """
    CREATE FUNCTION telemetry.register_case_identity(p_scope uuid, p_patient uuid, p_case uuid)
    RETURNS TABLE (subject_key uuid, case_key uuid)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
    DECLARE
        registered_subject uuid;
        registered_case uuid;
    BEGIN
        PERFORM 1 FROM public.cases c
        WHERE c.id = p_case AND c.patient_id = p_patient
        FOR KEY SHARE;
        IF NOT FOUND THEN
            RETURN;
        END IF;

        INSERT INTO telemetry.subject AS s (scope_id, patient_id)
        VALUES (p_scope, p_patient)
        ON CONFLICT ON CONSTRAINT subject_scope_id_patient_id_key DO UPDATE SET patient_id = EXCLUDED.patient_id
        RETURNING s.subject_key INTO registered_subject;

        INSERT INTO telemetry.case_identity AS c (scope_id, subject_key, case_id, patient_id)
        VALUES (p_scope, registered_subject, p_case, p_patient)
        ON CONFLICT ON CONSTRAINT case_identity_scope_id_case_id_key DO UPDATE
            SET case_id = EXCLUDED.case_id
            WHERE c.subject_key = EXCLUDED.subject_key AND c.patient_id = EXCLUDED.patient_id
        RETURNING c.case_key INTO registered_case;

        IF registered_case IS NOT NULL THEN
            RETURN QUERY SELECT registered_subject, registered_case;
        END IF;
    END
    $$
"""

VIEWS = {
    "telemetry.grafana_staff": """
        SELECT id AS user_id
        FROM public.control_users
        WHERE status = 'approved' AND (is_admin OR roles @> '["practitioner"]'::jsonb)
    """,
    "telemetry.grafana_patients": """
        SELECT s.scope_id, s.subject_key, s.patient_id, p.mode AS access_mode
        FROM telemetry.subject s
        JOIN telemetry.grafana_access_policy p ON p.scope_id = s.scope_id
    """,
    "telemetry.grafana_grants": """
        SELECT user_id, scope_id, subject_key
        FROM telemetry.dashboard_grant
        WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > statement_timestamp())
    """,
}


def upgrade() -> None:
    op.execute(REGISTER_CASE_IDENTITY)
    op.execute("REVOKE ALL ON FUNCTION telemetry.register_case_identity(uuid, uuid, uuid) FROM PUBLIC")
    op.execute("""
        CREATE TABLE telemetry.dashboard_grant (
            user_id uuid NOT NULL REFERENCES public.control_users(id),
            scope_id uuid NOT NULL,
            subject_key uuid NOT NULL,
            granted_by uuid NOT NULL REFERENCES public.control_users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz,
            revoked_at timestamptz,
            PRIMARY KEY (user_id, scope_id, subject_key),
            FOREIGN KEY (scope_id, subject_key)
                REFERENCES telemetry.subject(scope_id, subject_key) ON DELETE CASCADE,
            CHECK (expires_at IS NULL OR expires_at > created_at)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.grafana_access_policy (
            scope_id uuid PRIMARY KEY,
            mode text NOT NULL DEFAULT 'approved_staff'
                CHECK (mode IN ('approved_staff', 'patient_grants'))
        )
    """)
    for name, query in VIEWS.items():
        op.execute(f"CREATE VIEW {name} AS {query}")


def downgrade() -> None:
    for name in reversed(VIEWS):
        op.execute(f"DROP VIEW {name}")
    op.execute("DROP TABLE telemetry.grafana_access_policy")
    op.execute("DROP TABLE telemetry.dashboard_grant")
    op.execute("DROP FUNCTION telemetry.register_case_identity(uuid, uuid, uuid)")
