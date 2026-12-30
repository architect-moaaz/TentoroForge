"""Who may open an app: how each app is decided, the requests to open one, and
the organisation's own ID for a person. Joins the studio merge head with the
learning head.

Revision ID: ra1229_app_access
Revises: mg1228_smithv5_merge, lx1229_learning_scopes
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ra1229_app_access"
down_revision = ("mg1228_smithv5_merge", "lx1229_learning_scopes")
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "app_access_settings",
        sa.Column("project_id", _UUID, sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("mode", sa.String(20), nullable=False, server_default="auto"),
        sa.Column("allow_outsiders", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("updated_by", _UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "app_access_requests",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("org_id", _UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", _UUID, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255)),
        sa.Column("user_id", _UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("source", sa.String(10), nullable=False, server_default="forge"),
        sa.Column("email_proved", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("note", sa.Text()),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("decided_by", _UUID, sa.ForeignKey("platform_users.id", ondelete="SET NULL")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_note", sa.Text()),
        sa.Column("asked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("project_id", "email", name="uq_app_access_request"),
    )
    op.create_index("ix_app_access_request_org_status", "app_access_requests", ["org_id", "status"])
    op.create_index("ix_app_access_request_email", "app_access_requests", ["email"])
    op.add_column("org_people", sa.Column("employee_id", sa.String(64)))
    op.create_unique_constraint("uq_person_employee_id", "org_people", ["org_id", "employee_id"])


def downgrade() -> None:
    op.drop_constraint("uq_person_employee_id", "org_people", type_="unique")
    op.drop_column("org_people", "employee_id")
    op.drop_table("app_access_requests")
    op.drop_table("app_access_settings")
