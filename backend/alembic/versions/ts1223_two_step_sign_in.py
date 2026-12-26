"""Two-step sign-in for Forge itself: an authenticator code after the password, and recovery codes

Revision ID: ts1223_two_step_sign_in
Revises: ar1222_studio_access_requests
Create Date: 2026-12-23
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "ts1223_two_step_sign_in"
down_revision = "ar1222_studio_access_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("platform_users", sa.Column("two_step_secret", JSONB(), nullable=True))
    op.add_column("platform_users", sa.Column("two_step_on_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("platform_users", sa.Column("two_step_last_step", sa.BigInteger(), nullable=True))
    op.add_column("platform_users", sa.Column("two_step_recovery", JSONB(), nullable=True))


def downgrade() -> None:
    for c in ("two_step_recovery", "two_step_last_step", "two_step_on_at", "two_step_secret"):
        op.drop_column("platform_users", c)
