"""Who may open an app: how it is decided for each app, and who asked.

The departments, groups, roles and people an admin chose are rows of
`app_access_policies` (`models.rules.AppAccessPolicy`). These two tables say
how an app is decided at all, and keep every request to open one. The rules
themselves are in `services.app_access`.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

MODES = ("auto", "everyone", "restricted")


class AppAccessSetting(Base):
    """How one app is decided. An app with no row is `auto`."""

    __tablename__ = "app_access_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    #: auto: the departments the app's own name and purpose point to.
    #: everyone: the whole organisation. restricted: only who was chosen.
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="auto", server_default="auto")
    #: People outside the organisation (customers) may sign in to the live app.
    allow_outsiders: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AppAccessRequest(Base):
    """One person's standing with one app: asked, let in, turned down or taken
    out again. One row per person and app (asking again reopens it), so two
    clicks at once cannot make two; the audit trail keeps every step."""

    __tablename__ = "app_access_requests"
    __table_args__ = (
        UniqueConstraint("project_id", "email", name="uq_app_access_request"),
        Index("ix_app_access_request_org_status", "org_id", "status"),
        Index("ix_app_access_request_email", "email"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    #: Lower-case. The person is known by it in Forge, in People and in the app.
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255))
    #: The Forge login that asked; empty when they asked inside the live app.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    #: forge | app | admin (an admin let them in without being asked)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="forge")
    #: The address was proved (a Forge login, or a code entered in the app).
    email_proved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    note: Mapped[str | None] = mapped_column(Text)
    #: pending | approved | rejected | revoked
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", server_default="pending")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
