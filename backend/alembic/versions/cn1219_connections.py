"""connections an organisation makes to other systems, and which one each application uses

One connection per organisation and system, with a Test and a Live set of keys (encrypted), or one set for both;
each application points at a connection per thing it needs, separately for Test and Live.
Plan: docs/plans/2026-12-19-connections.md.

Revision ID: cn1219_connections
Revises: ak1216_app_api_keys
Create Date: 2026-12-19
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "cn1219_connections"
down_revision = "ak1216_app_api_keys"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector", sa.String(64), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("shared", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("test_ct", sa.Text),
        sa.Column("test_iv", sa.Text),
        sa.Column("live_ct", sa.Text),
        sa.Column("live_iv", sa.Text),
        sa.Column("fields_set", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("source", JSONB),
        sa.Column("checks", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("setup", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_by", UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("updated_by", UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_connections_org_id", "connections", ["org_id"])
    op.create_table(
        "app_connections",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("project_id", UUID, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("need", sa.String(128), nullable=False),
        sa.Column("test_connection_id", UUID, sa.ForeignKey("connections.id", ondelete="SET NULL")),
        sa.Column("live_connection_id", UUID, sa.ForeignKey("connections.id", ondelete="SET NULL")),
        sa.Column("updated_by", UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "need", name="uq_app_connections_project_need"),
    )
    op.create_index("ix_app_connections_project_id", "app_connections", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_app_connections_project_id", table_name="app_connections")
    op.drop_table("app_connections")
    op.drop_index("ix_connections_org_id", table_name="connections")
    op.drop_table("connections")
