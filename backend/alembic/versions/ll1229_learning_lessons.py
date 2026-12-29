"""Learning: lessons and their versions, the reviewer's calls and criteria, overlays

Revision ID: ll1229_learning_lessons
Revises: lp1228_learning_patterns
Create Date: 2026-12-29
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "ll1229_learning_lessons"
down_revision = "lp1228_learning_patterns"
branch_labels = None
depends_on = None


def _json(default: str):
    return dict(nullable=False, server_default=sa.text(f"'{default}'"))


def upgrade() -> None:
    op.create_table(
        "learning_lessons",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="candidate"),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("ladder", sa.String(16), nullable=False, server_default="build"),
        sa.Column("pattern_id", UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("in_force_at", sa.DateTime(timezone=True)),
        sa.Column("uses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_learning_lessons_status", "learning_lessons", ["status"])

    op.create_table(
        "learning_lesson_versions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("lesson_id", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("cause", sa.Text(), nullable=False, server_default=""),
        sa.Column("components", sa.JSON(), **_json("[]")),
        sa.Column("rung", sa.String(24), nullable=False),
        sa.Column("ladder", sa.String(16), nullable=False, server_default="build"),
        sa.Column("scope", sa.JSON(), **_json("{}")),
        sa.Column("applies_when", sa.JSON(), **_json("{}")),
        sa.Column("carrier", sa.JSON(), **_json("{}")),
        sa.Column("evidence", sa.JSON(), **_json("{}")),
        sa.Column("proof", sa.JSON(), **_json("{}")),
        sa.Column("replaces", sa.String(16)),
        sa.Column("proposed_by", sa.String(64)),
        sa.Column("approved_by", sa.String(64)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_learning_lesson_versions_lesson", "learning_lesson_versions", ["lesson_id", "version"],
                    unique=True)

    op.create_table(
        "learning_reviews",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("lesson_id", sa.String(16)),
        sa.Column("version", sa.Integer()),
        sa.Column("stage", sa.String(16), nullable=False, server_default="before_rollout"),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Numeric(4, 3)),
        sa.Column("relied_on", sa.JSON(), **_json("{}")),
        sa.Column("checked", sa.JSON(), **_json("[]")),
        sa.Column("hard_rules", sa.JSON(), **_json("[]")),
        sa.Column("reasons", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(64)),
        sa.Column("criteria_version", sa.Integer()),
        sa.Column("release_id", sa.Integer()),
        sa.Column("sent_to_owner", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("why_sent", sa.String(32)),
        sa.Column("owner_decision", sa.String(16)),
        sa.Column("owner_at", sa.DateTime(timezone=True)),
        sa.Column("outcome", sa.String(16)),
        sa.Column("overrules", UUID(as_uuid=True)),
        sa.Column("by", sa.String(64)),
    )
    op.create_index("ix_learning_reviews_at", "learning_reviews", ["at"])
    op.create_index("ix_learning_reviews_lesson", "learning_reviews", ["lesson_id"])

    op.create_table(
        "learning_reviewer_criteria",
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("criteria", sa.JSON(), **_json("{}")),
        sa.Column("change", sa.String(16), nullable=False, server_default="initial"),
        sa.Column("status", sa.String(24), nullable=False, server_default="in_force"),
        sa.Column("note", sa.Text()),
        sa.Column("decided_by", sa.String(64)),
    )

    op.create_table(
        "learning_overlays",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("scope", sa.String(8), nullable=False),
        sa.Column("owner_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("rules", sa.JSON(), **_json("[]")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_learning_overlays_owner", "learning_overlays", ["scope", "owner_id", "version"], unique=True)


def downgrade() -> None:
    for table in ("learning_overlays", "learning_reviewer_criteria", "learning_reviews",
                  "learning_lesson_versions", "learning_lessons"):
        op.drop_table(table)
