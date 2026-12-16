"""A key the platform issued for one app's data APIs (alembic ak1216_app_api_keys).

The key itself is shown once, when it is made, and kept nowhere: the app's own
database holds its digest (`_forge_api_keys`, `services/deploy/app_keys.py`).
This row is the platform's record of it — which app, which environment, which
role, who made it, and whether it is revoked — so the list can be shown and a
key turned off without reading the app's database.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class AppApiKey(Base):
    __tablename__ = "app_api_keys"

    #: The same id as the app's own `_forge_api_keys` row.
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"),
                                                  index=True)
    #: "test" or "production": the database the key was written into.
    environment: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(80), default="")
    role: Mapped[str] = mapped_column(String(255))
    last4: Mapped[str] = mapped_column(String(8))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
