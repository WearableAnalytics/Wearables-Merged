"""Store the hospital case number a case was created from."""

import sqlalchemy as sa

from alembic import op

revision = "e1b7c93d5a42"
down_revision = "c4d8e2a7f310"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("hospital_case_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("cases", "hospital_case_id")
