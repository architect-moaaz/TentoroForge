"""Data Studio embeds: a board placed on one of the organisation's app pages, showing each person signed in to that
app their own rows

Plan: docs/plans/2026-12-22-data-studio-bi.md, part 2 §4.4 (phase 5).

Revision ID: ds1224_studio_embeds
Revises: ds1223_studio_keys
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "ds1224_studio_embeds"
down_revision = "ds1223_studio_keys"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "studio_embeds",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", UUID, sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app", sa.String(32), nullable=False),
        sa.Column("page_id", sa.String(200)),
        sa.Column("created_by", UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("opens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_opened_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_studio_embeds_org_id", "studio_embeds", ["org_id"])
    op.create_index("ix_studio_embeds_item_id", "studio_embeds", ["item_id"])


def downgrade() -> None:
    op.drop_index("ix_studio_embeds_item_id", table_name="studio_embeds")
    op.drop_index("ix_studio_embeds_org_id", table_name="studio_embeds")
    op.drop_table("studio_embeds")
