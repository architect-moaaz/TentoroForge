"""Data Studio alerts: a schedule that watches a number, its rule, whether it is firing, and a snooze

Plan: docs/plans/2026-12-22-data-studio-bi.md, part 3.

Revision ID: ds1222_studio_alerts
Revises: cn1220_custom_connectors
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "ds1222_studio_alerts"
down_revision = "cn1220_custom_connectors"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("studio_schedules", sa.Column("rule", postgresql.JSONB, nullable=True))
    op.add_column("studio_schedules", sa.Column("state", sa.String(16), nullable=True))
    op.add_column("studio_schedules", sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("studio_schedules", sa.Column("stopped_why", sa.Text, nullable=True))


def downgrade() -> None:
    for c in ("stopped_why", "snoozed_until", "state", "rule"):
        op.drop_column("studio_schedules", c)
