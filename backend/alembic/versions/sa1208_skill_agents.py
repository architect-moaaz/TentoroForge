"""which agents read an organisation's own skill

`org_skills.agents`: the build agents that read the skill, chosen when it was
imported (`services.skill_classify`) and checked against `services.skill_router.AGENTS`.
NULL = decided by the router from the skill's category and words, as a library skill is.

Revision ID: sa1208_skill_agents
Revises: sk1204_skills
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "sa1208_skill_agents"
down_revision = "sk1204_skills"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("org_skills", sa.Column("agents", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("org_skills", "agents")
