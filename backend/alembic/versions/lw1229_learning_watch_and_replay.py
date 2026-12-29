"""Learning: watches on applied fixes, and the replay library

Revision ID: lw1229_learning_watch_and_replay
Revises: ll1229_learning_lessons
Create Date: 2026-12-29
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "lw1229_learning_watch_and_replay"
down_revision = "ll1229_learning_lessons"
branch_labels = None
depends_on = None


def _json(default: str):
    return dict(nullable=False, server_default=sa.text(f"'{default}'"))


def upgrade() -> None:
    op.create_table(
        "learning_watches",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", UUID(as_uuid=True)),
        sa.Column("app", sa.String(64)),
        sa.Column("commit", sa.String(64), nullable=False),
        sa.Column("previous_commit", sa.String(64)),
        sa.Column("signatures", sa.JSON(), **_json("[]")),
        sa.Column("files", sa.JSON(), **_json("[]")),
        sa.Column("exception_ids", sa.JSON(), **_json("[]")),
        sa.Column("proof", sa.JSON(), **_json("{}")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("until_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sessions_needed", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("sessions_seen", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="watching"),
        sa.Column("reason", sa.Text()),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_learning_watches_status", "learning_watches", ["status"])
    op.create_index("ix_learning_watches_project", "learning_watches", ["project_id"])

    op.create_table(
        "learning_replay_cases",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("signature", sa.String(64)),
        sa.Column("project_id", UUID(as_uuid=True)),
        sa.Column("org_id", UUID(as_uuid=True)),
        sa.Column("app", sa.String(64)),
        sa.Column("component", sa.String(32)),
        sa.Column("node", sa.String(120)),
        sa.Column("inputs", sa.JSON(), **_json("{}")),
        sa.Column("inputs_key", sa.String(200)),
        sa.Column("expected", sa.JSON(), **_json("{}")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_run", sa.DateTime(timezone=True)),
        sa.Column("passed", sa.Boolean()),
        sa.Column("result", sa.JSON(), **_json("{}")),
    )
    op.create_index("ix_learning_replay_signature", "learning_replay_cases", ["signature"])


def downgrade() -> None:
    op.drop_table("learning_replay_cases")
    op.drop_table("learning_watches")
