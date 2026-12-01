"""Add the telemetry scope, dataset and subject catalog."""

from alembic import op

revision = "f89ae5545f7a"
down_revision = "a8e3b9d47f20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA telemetry")
    op.execute("""
        CREATE TABLE telemetry.scope (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            code text NOT NULL UNIQUE CHECK (code <> '')
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.dataset (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            code text NOT NULL CHECK (code <> ''),
            PRIMARY KEY (scope_id, id),
            UNIQUE (scope_id, code)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.bucket_alias (
            scope_id uuid NOT NULL,
            alias text NOT NULL CHECK (alias <> ''),
            dataset_id uuid NOT NULL,
            PRIMARY KEY (scope_id, alias),
            FOREIGN KEY (scope_id, dataset_id) REFERENCES telemetry.dataset(scope_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.subject (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            subject_key uuid NOT NULL DEFAULT gen_random_uuid(),
            patient_id uuid NOT NULL REFERENCES public.patients(id) ON DELETE CASCADE,
            PRIMARY KEY (scope_id, subject_key),
            UNIQUE (scope_id, patient_id)
        )
    """)


def downgrade() -> None:
    for table in (
        "subject",
        "bucket_alias",
        "dataset",
        "scope",
    ):
        op.execute(f"DROP TABLE telemetry.{table}")
    op.execute("DROP SCHEMA telemetry")
