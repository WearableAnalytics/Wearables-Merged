"""Add access groups and include group grants in Grafana access view."""

from alembic import op

revision = "a4f9c2e81b03"
down_revision = "e1b7c93d5a42"
branch_labels = None
depends_on = None

GRAFANA_GRANTS_WITH_GROUPS = """
    SELECT user_id, scope_id, subject_key
    FROM telemetry.dashboard_grant
    WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > statement_timestamp())
    UNION
    SELECT gm.user_id, s.scope_id, s.subject_key
    FROM telemetry.access_group_member gm
    JOIN telemetry.access_group_patient gp ON gp.group_id = gm.group_id
    JOIN telemetry.subject s ON s.patient_id = gp.patient_id
    UNION
    SELECT u.id AS user_id, s.scope_id, s.subject_key
    FROM public.control_users u
    CROSS JOIN telemetry.subject s
    WHERE u.status = 'approved' AND u.is_admin = true
"""

GRAFANA_GRANTS_DIRECT_ONLY = """
    SELECT user_id, scope_id, subject_key
    FROM telemetry.dashboard_grant
    WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > statement_timestamp())
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE telemetry.access_group (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
            description text NOT NULL DEFAULT '',
            created_by uuid REFERENCES public.control_users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.access_group_member (
            group_id uuid NOT NULL REFERENCES telemetry.access_group(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES public.control_users(id) ON DELETE CASCADE,
            added_by uuid REFERENCES public.control_users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (group_id, user_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_access_group_member_user_id
        ON telemetry.access_group_member (user_id)
    """)
    op.execute("""
        CREATE TABLE telemetry.access_group_patient (
            group_id uuid NOT NULL REFERENCES telemetry.access_group(id) ON DELETE CASCADE,
            patient_id uuid NOT NULL REFERENCES public.patients(id) ON DELETE CASCADE,
            added_by uuid REFERENCES public.control_users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (group_id, patient_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_access_group_patient_patient_id
        ON telemetry.access_group_patient (patient_id)
    """)
    op.execute(f"CREATE OR REPLACE VIEW telemetry.grafana_grants AS {GRAFANA_GRANTS_WITH_GROUPS}")
    op.execute("ALTER TABLE telemetry.grafana_access_policy ALTER COLUMN mode SET DEFAULT 'patient_grants'")


def downgrade() -> None:
    op.execute("ALTER TABLE telemetry.grafana_access_policy ALTER COLUMN mode SET DEFAULT 'approved_staff'")
    op.execute(f"CREATE OR REPLACE VIEW telemetry.grafana_grants AS {GRAFANA_GRANTS_DIRECT_ONLY}")
    op.execute("DROP TABLE telemetry.access_group_patient")
    op.execute("DROP TABLE telemetry.access_group_member")
    op.execute("DROP TABLE telemetry.access_group")
