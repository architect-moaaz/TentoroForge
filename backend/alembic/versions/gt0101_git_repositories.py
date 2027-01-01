"""Git repositories: an organisation's GitHub connection, and the repository each app is pushed to

Revision ID: gt0101_git_repositories
Revises: fs0101_feature_skills
Create Date: 2027-01-01
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "gt0101_git_repositories"
down_revision = "fs0101_feature_skills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "git_connections",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("provider", sa.String(32), nullable=False, server_default="github"),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("account", sa.String(100)),
        sa.Column("account_type", sa.String(20)),
        sa.Column("installation_id", sa.String(32)),
        sa.Column("token_ct", sa.Text()),
        sa.Column("token_iv", sa.Text()),
        sa.Column("token_hint", sa.String(8)),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_git_connections_org_id", "git_connections", ["org_id"], unique=True)

    op.create_table(
        "app_git_links",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("provider", sa.String(32), nullable=False, server_default="github"),
        sa.Column("repo", sa.String(200), nullable=False),
        sa.Column("html_url", sa.Text()),
        sa.Column("default_branch", sa.String(100), nullable=False, server_default="main"),
        sa.Column("forge_branch", sa.String(100), nullable=False, server_default="forge"),
        sa.Column("last_pushed_sha", sa.String(40)),
        sa.Column("last_pushed_at", sa.DateTime(timezone=True)),
        sa.Column("last_imported_sha", sa.String(40)),
        sa.Column("last_imported_at", sa.DateTime(timezone=True)),
        sa.Column("pr_number", sa.Integer()),
        sa.Column("pr_url", sa.Text()),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_error_at", sa.DateTime(timezone=True)),
        sa.Column("conflicts", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_app_git_links_project_id", "app_git_links", ["project_id"], unique=True)
    op.create_index("ix_app_git_links_org_id", "app_git_links", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_app_git_links_org_id", table_name="app_git_links")
    op.drop_index("ix_app_git_links_project_id", table_name="app_git_links")
    op.drop_table("app_git_links")
    op.drop_index("ix_git_connections_org_id", table_name="git_connections")
    op.drop_table("git_connections")
