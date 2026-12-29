"""Learning: app profiles, the taxonomy, reference patterns, experiments

Revision ID: lx1229_learning_scopes
Revises: lw1229_learning_watch_and_replay
Create Date: 2026-12-29
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "lx1229_learning_scopes"
down_revision = "lw1229_learning_watch_and_replay"
branch_labels = None
depends_on = None


def _json(default: str):
    return dict(nullable=False, server_default=sa.text(f"'{default}'"))


def upgrade() -> None:
    op.create_table(
        "learning_app_profiles",
        sa.Column("project_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", UUID(as_uuid=True)),
        sa.Column("app", sa.String(64)),
        sa.Column("type", sa.JSON(), **_json("[]")),
        sa.Column("domain", sa.JSON(), **_json("[]")),
        sa.Column("users", sa.JSON(), **_json("[]")),
        sa.Column("traits", sa.JSON(), **_json("[]")),
        sa.Column("region", sa.String(32)),
        sa.Column("confirmed_by_person", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("embedding", sa.JSON(), **_json("[]")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_learning_app_profiles_org_id", "learning_app_profiles", ["org_id"])
    op.create_table(
        "learning_taxonomy",
        sa.Column("kind", sa.String(16), primary_key=True),
        sa.Column("value", sa.String(64), primary_key=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("synonyms", sa.JSON(), **_json("[]")),
        sa.Column("status", sa.String(16), nullable=False, server_default="approved"),
        sa.Column("proposed_from", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "learning_reference_patterns",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("type", sa.String(64)),
        sa.Column("domain", sa.String(64)),
        sa.Column("component", sa.String(32), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("fragment", sa.JSON(), **_json("{}")),
        sa.Column("orgs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("apps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("accepted_rate", sa.Numeric(5, 3)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_learning_reference_cell", "learning_reference_patterns", ["type", "domain", "component"])
    op.create_table(
        "learning_experiments",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("setting", sa.String(120), nullable=False),
        sa.Column("arms", sa.JSON(), **_json("[]")),
        sa.Column("share", sa.Numeric(4, 3), nullable=False, server_default="0.1"),
        sa.Column("measure", sa.String(32), nullable=False, server_default="repairs"),
        sa.Column("budget_usd", sa.Numeric(10, 2), nullable=False, server_default="20"),
        sa.Column("spent_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("min_runs", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("result", sa.JSON(), **_json("{}")),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_learning_experiments_setting", "learning_experiments", ["setting"])


def downgrade() -> None:
    op.drop_index("ix_learning_experiments_setting", table_name="learning_experiments")
    op.drop_table("learning_experiments")
    op.drop_index("ix_learning_reference_cell", table_name="learning_reference_patterns")
    op.drop_table("learning_reference_patterns")
    op.drop_table("learning_taxonomy")
    op.drop_index("ix_learning_app_profiles_org_id", table_name="learning_app_profiles")
    op.drop_table("learning_app_profiles")
