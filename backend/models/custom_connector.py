"""A connector made from a system's API documentation ("Add any other system"), kept for the organisation that made
it — or, once a platform super admin shares it, offered to every organisation (the shared catalogue).

`data` is the connector in the one connector format (`services.connections.connectors.from_dict`), origin "custom".
It never holds a key: keys belong to the connections made with it (`models.connection.Connection`).
Plan: docs/plans/2026-12-19-connections.md (phase 3).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class CustomConnector(Base):
    __tablename__ = "custom_connectors"
    __table_args__ = (UniqueConstraint("org_id", "connector_id", name="uq_custom_connectors_org_connector"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    #: The connector's id in the catalogue (`custom-<slug>`), what a connection's `connector` names.
    connector_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Offered to every organisation (set by a platform super admin).
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: draft: proposed, not reviewed; ready: saved by the analyst and offered to connect.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    docs_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
