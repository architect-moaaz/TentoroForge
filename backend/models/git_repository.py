"""An organisation's own Git host, and the repository each of its apps lives in.

A **git connection** is how Forge reaches the organisation's GitHub account: a GitHub App installed on it (the
platform's App, whose id and private key are the platform's settings; only the installation is the organisation's),
or a fine-grained personal access token pasted by an admin. A token is sealed at rest
(`services.platform_integrations_crypto`, a subkey of its own) and is never returned, logged or written into an
app's folder. It is kept here, not with the keys of `platform_integrations` or `connections`, because those are
written into the apps' environments; a key to the organisation's source code must never reach an app.

An **app git link** says which repository one app's code is pushed to: its default branch, the branch Forge pushes
(`forge`), how far each side has got (the last sha pushed, the last sha of the default branch brought in), the pull
request Forge keeps open, and what went wrong last. A push or import never fails the work that caused it; it is
written down here and shown in App settings → Code & Git.

Plan: services/git_repos/__init__.py.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

#: The ways an organisation connects GitHub.
KIND_APP, KIND_TOKEN = "app", "token"


class GitConnection(Base):
    __tablename__ = "git_connections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: One per organisation and host.
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="github")
    #: "app" (an installation of the platform's GitHub App) or "token".
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The GitHub account new repositories are made in (an organisation's login or a person's).
    account: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: "Organization" or "User", as GitHub says: where a new repository is made depends on it.
    account_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    #: The App's installation on that account. Not a secret: without the platform's private key it opens nothing.
    installation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: The personal access token, sealed. Null for an App installation.
    token_ct: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_iv: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Its last four characters, so an admin can tell which token is kept without seeing it.
    token_hint: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AppGitLink(Base):
    __tablename__ = "app_git_links"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: One repository per app.
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="github")
    #: "owner/name".
    repo: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Where a person opens it.
    html_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_branch: Mapped[str] = mapped_column(String(100), nullable=False, default="main")
    forge_branch: Mapped[str] = mapped_column(String(100), nullable=False, default="forge")
    last_pushed_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The tip of the default branch the last import read up to: commits after it are the next import's.
    last_imported_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pr_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The last push or import that failed, in words (never a token), and when. Cleared by the next one that works.
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Files both sides changed, left as Forge had them until someone chooses:
    #: [{"path", "commit", "subject", "author"}].
    conflicts: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
