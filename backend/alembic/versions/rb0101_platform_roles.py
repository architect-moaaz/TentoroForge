"""Platform roles: an organisation's own roles for its Forge members

Revision ID: rb0101_platform_roles
Revises: lx1229_learning_scopes
Create Date: 2027-01-01

A table of its own rather than `org_roles`: those are the roles of the people
who use the organisation's apps, and every app-side picker lists them.
`org_members.custom_role_id` is NULL for every membership that exists, which
is the built-in role alone — exactly what each could do before.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "rb0101_platform_roles"
down_revision = "lx1229_learning_scopes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_roles",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("permissions", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "name", name="uq_platform_role_name"),
    )
    op.create_index("ix_platform_role_org", "platform_roles", ["org_id"])
    op.add_column("org_members", sa.Column("custom_role_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_org_members_custom_role", "org_members", "platform_roles",
                          ["custom_role_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_org_members_custom_role_id", "org_members", ["custom_role_id"])


def downgrade() -> None:
    op.drop_index("ix_org_members_custom_role_id", table_name="org_members")
    op.drop_constraint("fk_org_members_custom_role", "org_members", type_="foreignkey")
    op.drop_column("org_members", "custom_role_id")
    op.drop_index("ix_platform_role_org", table_name="platform_roles")
    op.drop_table("platform_roles")
