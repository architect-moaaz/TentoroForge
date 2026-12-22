"""Data Studio keys: read-only keys an outside tool (Power BI, Excel, Tableau…) reads chosen reports, boards and
datasets with, as CSV, JSON or OData

Plan: docs/plans/2026-12-22-data-studio-bi.md, part 4.

Revision ID: ds1223_studio_keys
Revises: ds1222_studio_alerts
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "ds1223_studio_keys"
down_revision = "ds1222_studio_alerts"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "studio_keys",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("items", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("acts_as", UUID, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("uses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_by", UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_studio_keys_org_id", "studio_keys", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_studio_keys_org_id", table_name="studio_keys")
    op.drop_table("studio_keys")
