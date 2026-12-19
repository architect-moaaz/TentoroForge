"""keys the platform issues for an app's data APIs

Every data API of an app answers a signed-in person or a key made in Forge for
that app (`services.deploy.app_keys`). This is the platform's record of each
key; the app's own database holds its digest.

Revision ID: ak1216_app_api_keys
Revises: ds1209_data_studio
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "ak1216_app_api_keys"
down_revision = "ds1209_data_studio"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_api_keys",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("role", sa.String(255), nullable=False),
        sa.Column("last4", sa.String(8), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_app_api_keys_project_id", "app_api_keys", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_app_api_keys_project_id", table_name="app_api_keys")
    op.drop_table("app_api_keys")
