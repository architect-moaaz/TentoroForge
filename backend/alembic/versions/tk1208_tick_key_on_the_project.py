"""the platform keeps each app's clock key

An app's CRON_SECRET, sealed under FORGE_INTEGRATIONS_SECRET, on its project
row (`services.deploy.tick_key`). It lived only in the app's `.env.local`,
where a sync or a hand upload lost it and Test's tick was refused.

Revision ID: tk1208_tick_key_on_the_project
Revises: az1202_azure_hosting
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa


revision = "tk1208_tick_key_on_the_project"
down_revision = "az1202_azure_hosting"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("tick_key_sealed", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "tick_key_sealed")
