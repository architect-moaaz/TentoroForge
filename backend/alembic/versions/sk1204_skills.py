"""skills: an organisation's own imported skills, and the ones it switched on

Revision ID: sk1204_skills
Revises: tk1208_tick_key_on_the_project
Create Date: 2026-12-04
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "sk1204_skills"
down_revision = "tk1208_tick_key_on_the_project"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "org_skills",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("summary", sa.String(200), nullable=False, server_default=""),
        sa.Column("category", sa.String(32), nullable=False, server_default="engineering"),
        sa.Column("tags", postgresql.JSONB(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author", sa.String(128), nullable=False, server_default=""),
        sa.Column("license", sa.String(64), nullable=False, server_default=""),
        sa.Column("source_url", sa.String(1024), nullable=False, server_default=""),
        sa.Column("source_ref", sa.String(64), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", "slug", name="uq_org_skills_org_slug"),
    )
    op.create_index("ix_org_skills_org_id", "org_skills", ["org_id"])
    op.create_table(
        "skill_uses",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("skill_ref", sa.String(80), nullable=False),
        sa.Column("added_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", "skill_ref", name="uq_skill_uses_org_ref"),
    )
    op.create_index("ix_skill_uses_org", "skill_uses", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_skill_uses_org", table_name="skill_uses")
    op.drop_table("skill_uses")
    op.drop_index("ix_org_skills_org_id", table_name="org_skills")
    op.drop_table("org_skills")
