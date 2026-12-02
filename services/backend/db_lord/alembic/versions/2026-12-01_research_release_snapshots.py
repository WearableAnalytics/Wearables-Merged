"""Authorize research reads through verified ClickHouse snapshots."""

import sqlalchemy as sa

from alembic import op

revision = "db1cf31021a7"
down_revision = "46a9b3e7cc19"
branch_labels = None
depends_on = None

AUTHORIZATION = """
    CREATE OR REPLACE FUNCTION research.authorized_generation(p_release uuid, p_user uuid)
    RETURNS uuid LANGUAGE sql STABLE AS $$
        SELECT r.{id_column}
        FROM research.dataset_release r
        JOIN public.control_users u ON u.id = p_user AND u.status = 'approved'
        WHERE r.id = p_release
            AND r.{id_column} IS NOT NULL
            AND r.published_at <= statement_timestamp()
            AND r.expires_at > statement_timestamp()
            AND r.revoked_at IS NULL
            AND EXISTS (
                SELECT 1 FROM research.access_grant g
                WHERE (g.scope_id, g.study_id, g.purpose) = (r.scope_id, r.study_id, r.purpose)
                    AND g.user_id = p_user AND g.revoked_at IS NULL
                    AND g.validity @> statement_timestamp()
            )
            AND NOT EXISTS (
                SELECT 1
                FROM research.release_subject s
                WHERE s.release_id = r.id AND NOT COALESCE((
                    SELECT c.allowed
                    FROM research.consent_event c
                    WHERE (c.scope_id, c.study_id, c.enrollment_id, c.purpose) =
                        (s.scope_id, s.study_id, s.enrollment_id, r.purpose)
                        AND c.effective_at <= statement_timestamp()
                        AND c.recorded_at <= statement_timestamp()
                    ORDER BY c.effective_at DESC, c.revision DESC LIMIT 1
                ), false)
            )
    $$
"""


def upgrade() -> None:
    op.add_column("dataset_release", sa.Column("snapshot_id", sa.Uuid()), schema="research")
    op.create_unique_constraint(
        "dataset_release_snapshot_id_key", "dataset_release", ["snapshot_id"], schema="research"
    )
    op.execute(AUTHORIZATION.format(id_column="snapshot_id"))


def downgrade() -> None:
    op.execute(AUTHORIZATION.format(id_column="generation_id"))
    op.drop_column("dataset_release", "snapshot_id", schema="research")
