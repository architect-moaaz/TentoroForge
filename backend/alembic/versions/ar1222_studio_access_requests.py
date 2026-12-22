"""Data Studio: asking an item's owner for access

Opening something you cannot see offers "Ask for access"; the owner approves or declines (spec §4.1).

Revision ID: ar1222_studio_access_requests
Revises: cn1220_custom_connectors
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "ar1222_studio_access_requests"
down_revision = "cn1220_custom_connectors"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "studio_access_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requester_id", UUID(as_uuid=True), nullable=False),
        sa.Column("requester_email", sa.String(255), nullable=False),
        sa.Column("level", sa.String(8), nullable=False, server_default="viewer"),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("decided_by", sa.String(255), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_studio_access_requests_org_id_status", "studio_access_requests", ["org_id", "status"])
    op.create_index("ix_studio_access_requests_item_id", "studio_access_requests", ["item_id"])
    # one open request per person per item
    op.create_index("uq_studio_access_requests_open", "studio_access_requests", ["item_id", "requester_id"],
                    unique=True, postgresql_where=sa.text("status = 'pending'"))


def downgrade() -> None:
    op.drop_index("uq_studio_access_requests_open", table_name="studio_access_requests")
    op.drop_index("ix_studio_access_requests_item_id", table_name="studio_access_requests")
    op.drop_index("ix_studio_access_requests_org_id_status", table_name="studio_access_requests")
    op.drop_table("studio_access_requests")
