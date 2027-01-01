"""Skills an organisation has chosen, and skills it brought in itself.

A skill is written guidance (a `SKILL.md`, the same format Claude's skills use)
that Smith and the builders follow when they make or change an app. Two kinds
exist:

* the platform's LIBRARY — vendored from public repositories into
  `backend/skills/library/` and shipped with the platform. Nothing about a
  library skill is stored here except that an organisation switched it on.
* an organisation's OWN skills — imported from a public GitHub address by an
  admin. Their text lives in `org_skills`, because it is the organisation's.

`skill_uses` is the organisation-wide switch: a skill listed here is on in every
app of the organisation unless that app turned it off. A single app's own
choices live beside the app (`.forge/skills.json`), so they travel with it and
Smith can read and change them mid-turn without a database.

Spec: docs/SKILLS.md
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class OrgSkill(Base):
    """A skill an organisation imported from GitHub (its own, not the library's)."""
    __tablename__ = "org_skills"
    __table_args__ = (
        UniqueConstraint("org_id", "slug", name="uq_org_skills_org_slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        server_default=func.gen_random_uuid(), default=uuid.uuid4,
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="engineering", server_default="engineering")
    tags: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    #: The build agents that read it, chosen at import and checked against `skill_router.AGENTS`;
    #: NULL = the router decides from its category and words, as for a library skill.
    agents: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    license: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")
    source_ref: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False,
    )


class SkillUse(Base):
    """A skill switched on for every app in an organisation."""
    __tablename__ = "skill_uses"
    __table_args__ = (
        UniqueConstraint("org_id", "skill_ref", name="uq_skill_uses_org_ref"),
        Index("ix_skill_uses_org", "org_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        server_default=func.gen_random_uuid(), default=uuid.uuid4,
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    #: `library:<slug>` or `org:<slug>`.
    skill_ref: Mapped[str] = mapped_column(String(80), nullable=False)
    added_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )


class FeatureSkill(Base):
    """One VERSION of a feature skill in an organisation's library.

    A feature skill builds a whole feature into an app (an approval chain, a booking calendar with slots, a
    paywall): guidance the build agents read, a Blueprint fragment with parameters, optional code, and the
    statements that prove it once applied (`services.feature_skills`). A row is never changed after it is
    written: a new version is a new row, so an app that applied 1.0.0 can always say exactly what it took in,
    and a newer version never reaches it unasked.
    """
    __tablename__ = "feature_skills"
    __table_args__ = (
        UniqueConstraint("org_id", "slug", "version", name="uq_feature_skills_org_slug_version"),
        Index("ix_feature_skills_org_slug", "org_id", "slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        server_default=func.gen_random_uuid(), default=uuid.uuid4,
    )
    #: The organisation whose library holds it (its author's organisation).
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Semver, `MAJOR.MINOR.PATCH`.
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    #: One of `skill_library.CATEGORIES`: it decides, with `agents`, who reads the guidance.
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="product", server_default="product")
    #: The build agents that read the guidance; NULL = decided from what the fragment holds.
    agents: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    guidance: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    fragment: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    parameters: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    components: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    proofs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    #: What changed in this version, in the author's words.
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    #: The person who wrote this version, by name, as the library shows it.
    author: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
