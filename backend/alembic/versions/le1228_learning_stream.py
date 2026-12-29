"""Learning: the event stream, monthly counts, and knowledge releases

Revision ID: le1228_learning_stream
Revises: ts1223_two_step_sign_in
Create Date: 2026-12-28
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "le1228_learning_stream"
down_revision = "ts1223_two_step_sign_in"
branch_labels = None
depends_on = None


def _event_columns():
    return [
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("app", sa.String(64)),
        sa.Column("org_id", UUID(as_uuid=True)),
        sa.Column("project_id", UUID(as_uuid=True)),
        sa.Column("person_id", UUID(as_uuid=True)),
        sa.Column("component", sa.String(32)),
        sa.Column("node", sa.String(120)),
        sa.Column("release_id", sa.Integer()),
        sa.Column("model", sa.String(64)),
        sa.Column("outcome", sa.String(16)),
        sa.Column("cost_usd", sa.Numeric(12, 6)),
        sa.Column("tokens_in", sa.Integer()),
        sa.Column("tokens_out", sa.Integer()),
        sa.Column("ms", sa.Integer()),
        sa.Column("signature", sa.String(64)),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("evidence_key", sa.String(200)),
        sa.Column("contributes", sa.Boolean(), nullable=False, server_default=sa.true()),
    ]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Partitioned by month: old detail is dropped a partition at a time. The
        # primary key has to carry the partition key.
        op.execute("""
            CREATE TABLE learning_events (
                id uuid NOT NULL,
                at timestamptz NOT NULL DEFAULT now(),
                kind varchar(40) NOT NULL,
                app varchar(64),
                org_id uuid,
                project_id uuid,
                person_id uuid,
                component varchar(32),
                node varchar(120),
                release_id integer,
                model varchar(64),
                outcome varchar(16),
                cost_usd numeric(12, 6),
                tokens_in integer,
                tokens_out integer,
                ms integer,
                signature varchar(64),
                payload json NOT NULL DEFAULT '{}',
                evidence_key varchar(200),
                contributes boolean NOT NULL DEFAULT true,
                PRIMARY KEY (id, at)
            ) PARTITION BY RANGE (at)
        """)
        op.execute("CREATE TABLE learning_events_default PARTITION OF learning_events DEFAULT")
    else:
        op.create_table("learning_events", *_event_columns(), sa.PrimaryKeyConstraint("id"))
    op.create_index("ix_learning_events_at", "learning_events", ["at"])
    op.create_index("ix_learning_events_kind_at", "learning_events", ["kind", "at"])
    op.create_index("ix_learning_events_project_at", "learning_events", ["project_id", "at"])
    op.create_index("ix_learning_events_signature", "learning_events", ["signature"])

    op.create_table(
        "learning_event_counts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("component", sa.String(32)),
        sa.Column("signature", sa.String(64)),
        sa.Column("outcome", sa.String(16)),
        sa.Column("org_id", UUID(as_uuid=True)),
        sa.Column("events", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(14, 6)),
    )
    op.create_index("ix_learning_event_counts_month", "learning_event_counts", ["month", "kind"])

    op.create_table(
        "learning_releases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("forge_commit", sa.String(64)),
        sa.Column("entries", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("rollout", sa.String(16), nullable=False, server_default="all"),
        sa.Column("rollout_orgs", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("measures_at_release", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("stopped_reason", sa.Text()),
        sa.Column("note", sa.Text()),
    )
    op.execute("INSERT INTO learning_releases (id, entries, rollout, note) "
               "VALUES (1, '[]', 'all', 'The first release: no lessons yet.')")


def downgrade() -> None:
    op.drop_table("learning_releases")
    op.drop_index("ix_learning_event_counts_month", table_name="learning_event_counts")
    op.drop_table("learning_event_counts")
    op.drop_table("learning_events")
