"""scheduled report e-mail

Revision ID: 0024
Revises: 0023
"""
import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reports", sa.Column("schedule", sa.String(10), nullable=True))
    op.add_column("reports", sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("reports", "last_sent_at")
    op.drop_column("reports", "schedule")
