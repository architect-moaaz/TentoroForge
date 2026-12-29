"""Learning: patterns, the same fault seen again across apps

Revision ID: lp1228_learning_patterns
Revises: le1228_learning_stream
Create Date: 2026-12-28
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "lp1228_learning_patterns"
down_revision = "le1228_learning_stream"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "learning_patterns",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("component", sa.String(32)),
        sa.Column("node", sa.String(120)),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("events", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("apps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("orgs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contributing_orgs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("events_week", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("events_week_before", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_seen", sa.DateTime(timezone=True)),
        sa.Column("last_seen", sa.DateTime(timezone=True)),
        sa.Column("trend", sa.String(16), nullable=False, server_default="new"),
        sa.Column("status", sa.String(32), nullable=False, server_default="no_lesson"),
        sa.Column("has_stack", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lesson_id", sa.String(16)),
        sa.Column("lesson_in_force_at", sa.DateTime(timezone=True)),
        sa.Column("scope_hint", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("examples", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("note", sa.Text()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_learning_patterns_signature", "learning_patterns", ["signature"], unique=True)
    op.create_index("ix_learning_patterns_status", "learning_patterns", ["status"])
    op.create_index("ix_learning_patterns_component", "learning_patterns", ["component"])


def downgrade() -> None:
    op.drop_table("learning_patterns")
