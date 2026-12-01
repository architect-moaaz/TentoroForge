"""The agent's sign-off rate: three counters on the insights rollups and tool tables (2026-11-27)

Revision ID: sm1127_agent_sign_off_counters
Revises: mx1113_insights_and_gateways

A change an app's agent wants to make waits for the person's Go ahead or Cancel (the app's agents/confirm.ts). Each tool call now
says which of the three it was: the agent asked, or the person agreed, or declined. These columns add them up per minute, hour and
day, for the agent (rollup tables) and for each tool (tool tables). They start at 0: turns recorded before this have no sign-off
marks, so a range that reaches back past the upgrade simply counts fewer changes.

Names are written out here rather than imported from models.agent_insights, so a later change to the model cannot change what this
migration did.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "sm1127_agent_sign_off_counters"
down_revision: Union[str, Sequence[str], None] = "mx1113_insights_and_gateways"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GRAINS = ("minute", "hour", "day")
COLUMNS = ("changes_asked", "changes_agreed", "changes_declined")
TABLES = tuple(f"agent_insight_{kind}_{grain}" for kind in ("rollup", "tools") for grain in GRAINS)


def upgrade() -> None:
    for table in TABLES:
        for column in COLUMNS:
            op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    for table in TABLES:
        for column in COLUMNS:
            op.drop_column(table, column)
