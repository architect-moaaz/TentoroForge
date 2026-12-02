"""an app can be hosted in its organisation's own Azure subscription

A deployment to Azure names what it made there (resource group, container
app, image, database server and database) in one `resources` column; a Vercel
deployment keeps its ids in the columns it always had.

Revision ID: az1202_azure_hosting
Revises: sm1127_agent_sign_off_counters
Create Date: 2026-12-02
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "az1202_azure_hosting"
down_revision = "sm1127_agent_sign_off_counters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("deployments", sa.Column("resources", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("deployments", "resources")
