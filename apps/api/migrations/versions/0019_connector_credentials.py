"""connector credentials (sealed)

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("data_sources", sa.Column("credential_enc", sa.Text, nullable=True))
    op.add_column("data_sources", sa.Column("credential_hint", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("data_sources", "credential_hint")
    op.drop_column("data_sources", "credential_enc")
