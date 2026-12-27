"""Add the table that limits hospital case lookups per user."""

import sqlalchemy as sa

from alembic import op

revision = "c4d8e2a7f310"
down_revision = "b9ea4c9b987a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hospital_case_lookups",
        sa.Column("user_hash", sa.String(64), primary_key=True),
        sa.Column("case_hash", sa.String(64), primary_key=True),
        sa.Column("looked_up_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_hospital_case_lookups_looked_up_at", "hospital_case_lookups", ["looked_up_at"])


def downgrade() -> None:
    op.drop_table("hospital_case_lookups")
