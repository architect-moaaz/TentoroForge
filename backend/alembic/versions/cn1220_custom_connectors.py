"""connectors made from a system's API documentation, kept per organisation or shared with every one

Revision ID: cn1220_custom_connectors
Revises: cn1219_connections
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "cn1220_custom_connectors"
down_revision = "cn1219_connections"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB


def upgrade() -> None:
    op.create_table(
        "custom_connectors",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_id", sa.String(64), nullable=False),
        sa.Column("shared", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("docs_url", sa.Text),
        sa.Column("created_by", UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("org_id", "connector_id", name="uq_custom_connectors_org_connector"),
    )
    op.create_index("ix_custom_connectors_org_id", "custom_connectors", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_custom_connectors_org_id", table_name="custom_connectors")
    op.drop_table("custom_connectors")
