"""feature skills: an organisation's library of packages that build a whole feature into an app

Revision ID: fs0101_feature_skills
Revises: rb0101_platform_roles
Create Date: 2027-01-01
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "fs0101_feature_skills"
down_revision = "rb0101_platform_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One row per VERSION: a version is never rewritten, so an app that applied it can always say what it took in.
    op.create_table(
        "feature_skills",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(32), nullable=False, server_default="product"),
        sa.Column("agents", postgresql.JSONB(), nullable=True),
        sa.Column("guidance", sa.Text(), nullable=False, server_default=""),
        sa.Column("fragment", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("parameters", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("components", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("proofs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("author", sa.String(128), nullable=False, server_default=""),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", "slug", "version", name="uq_feature_skills_org_slug_version"),
    )
    op.create_index("ix_feature_skills_org_slug", "feature_skills", ["org_id", "slug"])


def downgrade() -> None:
    op.drop_index("ix_feature_skills_org_slug", table_name="feature_skills")
    op.drop_table("feature_skills")
