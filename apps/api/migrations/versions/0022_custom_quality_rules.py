"""customer-written data-quality rules

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("custom_quality_rules", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("tenants", "custom_quality_rules")
