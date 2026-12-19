"""An organisation's connections to other systems, and which one each application uses.

A **connection** is one link from one organisation to one system (a mail server, Google sign-in, Mews), made
once in Connections and picked from inside any application. It holds two sets of keys, encrypted at rest
(`services.platform_integrations_crypto`, a subkey per row and side): **test** for previews and the test version,
**live** for production — or one set the owner says serves both (`shared`). The shape is the payment gateways'
(`models.payment_gateway`), which already worked this way for money.

A connection brought over from the keys an organisation set before Connections (`source`) reads them where they
are, until someone sets its keys here: nothing is copied, so nothing can drift.

An **app connection** says which connection serves one thing an application needs (`need`: "email", or
"sign_in:<entry>"), separately for Test and for Live. Once chosen, it is the only one of its kind the application
is given: an app pointed at a Resend connection is not also handed the organisation's mail server.

Plan: docs/plans/2026-12-19-connections.md.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class Connection(Base):
    __tablename__ = "connections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    #: Which system (`services.connections.connectors.CONNECTORS`).
    connector: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    #: One set of keys for both sides (kept as the live set).
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Each side's keys: one JSON object of the connector's fields, encrypted. Null = not set here.
    test_ct: Mapped[str | None] = mapped_column(Text, nullable=True)
    test_iv: Mapped[str | None] = mapped_column(Text, nullable=True)
    live_ct: Mapped[str | None] = mapped_column(Text, nullable=True)
    live_iv: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The NAMES of the fields each side holds ({"test": [...], "live": [...]}), kept beside the sealed set so
    #: "is it connected?" is answered without opening a key (`services.platform_secrets`). Never a value.
    fields_set: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    #: Where the keys of a connection brought over from before Connections are read, until its own are set:
    #: {"kind": "organisation"} or {"kind": "app", "scope": "signin:<short_id>", "entry": "<sso entry>"}.
    source: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    #: What each side's test found: {ok, said, fix, checkedAt}. Never a secret.
    checks: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    #: What has to be set at the provider (callbacks, webhooks, DNS records), with the address each was set for
    #: and when it was last checked.
    setup: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    #: Removed. Kept so an application that chose it can say which it was and that it is gone.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppConnection(Base):
    __tablename__ = "app_connections"
    __table_args__ = (UniqueConstraint("project_id", "need", name="uq_app_connections_project_need"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    #: What the application needs it for (`services.connections.needs`): "email", "sign_in:<entry>", "maps", "mews".
    need: Mapped[str] = mapped_column(String(128), nullable=False)
    test_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connections.id", ondelete="SET NULL"), nullable=True)
    live_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connections.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
