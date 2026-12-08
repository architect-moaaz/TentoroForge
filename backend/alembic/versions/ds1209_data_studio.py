"""Data Studio keeps its own records (docs/plans/2026-12-09-data-studio.md §12)

Reports, boards, folders, terms, datasets, sources and feeds are one kind of
row (`studio_items`, a kind and a JSON body, every save versioned); who may
open each is `studio_shares`; anyone-with-the-link is `studio_links`; feeds
and refreshes leave `studio_runs`, what a run changed in an app
`studio_batches` (for Undo), rows it could not take `studio_set_aside`;
scheduled exports are `studio_schedules`; every view, export, share, link
open and write is `studio_events`.

Revision ID: ds1209_data_studio
Revises: sa1208_skill_agents
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg


revision = "ds1209_data_studio"
down_revision = "sa1208_skill_agents"
branch_labels = None
depends_on = None


def _id() -> sa.Column:
    return sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _at(name: str = "created_at") -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "studio_items", _id(),
        sa.Column("org_id", pg.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("folder_id", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("trusted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("body", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("sealed", sa.Text, nullable=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _at(), _at("updated_at"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("studio_items_org_kind_idx", "studio_items", ["org_id", "kind"])
    op.create_table(
        "studio_item_versions", _id(),
        sa.Column("item_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("body", pg.JSONB, nullable=False),
        sa.Column("saved_by", pg.UUID(as_uuid=True), nullable=True),
        _at("saved_at"),
    )
    op.create_index("studio_item_versions_item_idx", "studio_item_versions", ["item_id", "version"])
    op.create_table(
        "studio_shares", _id(),
        sa.Column("item_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("principal_kind", sa.String(16), nullable=False),   # user | member_role | role | team
        sa.Column("principal_id", sa.String(64), nullable=False),
        sa.Column("level", sa.String(8), nullable=False),             # editor | viewer
        _at(),
    )
    op.create_index("studio_shares_item_idx", "studio_shares", ["item_id"])
    op.create_table(
        "studio_links", _id(),
        sa.Column("item_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("cut", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("cut_label", sa.String(255), nullable=False, server_default="All of it"),
        sa.Column("mode", sa.String(8), nullable=False, server_default="view"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("email_domain", sa.String(255), nullable=True),
        sa.Column("allow_export", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("opens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_by", pg.UUID(as_uuid=True), nullable=False),
        _at(),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "studio_runs", _id(),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),      # feed | refresh | export
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("side", sa.String(16), nullable=True),       # test | production | store
        sa.Column("dry_run", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("rows_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_new", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_changed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_removed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_set_aside", sa.Integer, nullable=False, server_default="0"),
        sa.Column("message", sa.Text, nullable=True),
        sa.Column("detail", pg.JSONB, nullable=True),
        sa.Column("started_by", pg.UUID(as_uuid=True), nullable=True),
        _at("started_at"),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("studio_runs_item_idx", "studio_runs", ["item_id", "started_at"])
    op.create_table(
        "studio_batches", _id(),
        sa.Column("run_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app", sa.String(32), nullable=False),
        sa.Column("record", sa.String(128), nullable=False),
        sa.Column("row_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(8), nullable=False),     # created | changed | removed
        sa.Column("before", pg.JSONB, nullable=True),
        sa.Column("after", pg.JSONB, nullable=True),
    )
    op.create_index("studio_batches_run_idx", "studio_batches", ["run_id"])
    op.create_table(
        "studio_set_aside", _id(),
        sa.Column("run_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("row", pg.JSONB, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "studio_schedules", _id(),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", pg.UUID(as_uuid=True), sa.ForeignKey("studio_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("what", sa.String(16), nullable=False, server_default="export"),   # export | feed | refresh
        sa.Column("every", pg.JSONB, nullable=False),          # {"kind": "daily|weekly|monthly|hourly", "hour": 9, "weekday": 0, "day": 1}
        sa.Column("format", sa.String(8), nullable=True),
        sa.Column("deliver", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_result", sa.Text, nullable=True),
        sa.Column("failures", sa.Integer, nullable=False, server_default="0"),
        _at(),
    )
    op.create_index("studio_schedules_due_idx", "studio_schedules", ["enabled", "next_at"])
    op.create_table(
        "studio_events", _id(),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("actor", sa.String(255), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("detail", pg.JSONB, nullable=True),
        _at("at"),
    )
    op.create_index("studio_events_org_at_idx", "studio_events", ["org_id", "at"])


def downgrade() -> None:
    for t in ("studio_events", "studio_schedules", "studio_set_aside", "studio_batches", "studio_runs",
              "studio_links", "studio_shares", "studio_item_versions", "studio_items"):
        op.drop_table(t)
