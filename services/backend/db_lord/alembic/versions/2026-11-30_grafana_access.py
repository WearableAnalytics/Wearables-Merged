"""Add dashboard grants and the Grafana access views.

Roles and their grants are provisioned per environment.
"""

from alembic import op

revision = "b9ea4c9b987a"
down_revision = "f89ae5545f7a"
branch_labels = None
depends_on = None

VIEWS = {
    "telemetry.grafana_staff": """
        SELECT id AS user_id
        FROM public.control_users
        WHERE status = 'approved' AND (is_admin OR roles @> '["practitioner"]'::jsonb)
    """,
    "telemetry.grafana_patients": """
        SELECT p.scope_id, s.subject_key, patient.id AS patient_id, p.mode AS access_mode
        FROM telemetry.grafana_access_policy p
        CROSS JOIN public.patients patient
        LEFT JOIN telemetry.subject s ON s.scope_id = p.scope_id AND s.patient_id = patient.id
    """,
    "telemetry.grafana_grants": """
        SELECT user_id, scope_id, subject_key
        FROM telemetry.dashboard_grant
        WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > statement_timestamp())
    """,
}


def upgrade() -> None:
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
