"""KEYS THE PLATFORM ISSUES FOR AN APP'S DATA APIS.

Every data API of an app — `/api/data`, `/api/read`, `/api/workflows` — answers
a signed-in person or a key made here, and nobody else (`lib/api-keys.ts` in the
app). A key is for one app and one environment (Test or Production) and acts as
one of the app's roles, so every rule that holds for that role holds for it.

The key is shown once, when it is made, and kept nowhere. Its SHA-256 digest is
written straight into that environment's own database (`_forge_api_keys`), which
is where the app checks it, so a revoke takes effect on the next call. The
platform keeps its own row (`AppApiKey`) to list keys and say who made them.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PREFIX = "fk_"
ENVIRONMENTS = ("test", "production")

_TABLE = """CREATE TABLE IF NOT EXISTS _forge_api_keys (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    label text NOT NULL DEFAULT '',
    role text NOT NULL,
    key_hash text NOT NULL CONSTRAINT _forge_api_keys_key_hash_unique UNIQUE,
    last4 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    revoked_at timestamptz)"""


class KeyRefused(Exception):
    """What the person is told, with the status the route answers."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def mint(environment: str) -> str:
    """A new key: `fk_test_…` or `fk_live_…`, 256 bits of randomness."""
    return f"{PREFIX}{'test' if environment == 'test' else 'live'}_{secrets.token_urlsafe(32)}"


def digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def app_roles(output_dir: str | None) -> list[str]:
    """The roles a key may act as: the app's own, from its definition."""
    if not output_dir:
        return []
    try:
        doc = json.loads((Path(output_dir) / ".forge" / "blueprint" / "current.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []
    names = []
    for r in doc.get("roles") or []:
        name = str((r or {}).get("name") or "").strip() if isinstance(r, dict) else ""
        if name and name not in names:
            names.append(name)
    return names


async def _neon_url(neon_project_id: str, environment: str) -> str:
    from services.deploy import environments as envs
    from services.deploy.neon_client import NeonClient
    database = envs.TEST_DATABASE if environment == "test" else "neondb"
    return await NeonClient().get_connection_uri(neon_project_id, database_name=database, pooled=False)


async def _connect(url: str) -> Any:
    import asyncpg
    return await asyncpg.connect(url, timeout=20)


#: Seams for the tests: where an environment's database is, and how to reach it.
neon_url: Callable[[str, str], Awaitable[str]] = _neon_url
connect: Callable[[str], Awaitable[Any]] = _connect


async def database_url(db: AsyncSession, project_id: uuid.UUID, environment: str) -> str:
    """The environment's own database, the way publishing reaches it: the Neon
    project of the side's latest deployment that has one."""
    from models.deployment import Deployment
    dep = (await db.execute(
        select(Deployment).where(Deployment.project_id == project_id, Deployment.environment == environment,
                                 Deployment.neon_project_id.isnot(None))
        .order_by(Deployment.created_at.desc()).limit(1))).scalar_one_or_none()
    if dep is None:
        side = "Test" if environment == "test" else "Production"
        raise KeyRefused(f"This app has not been published to {side} yet. Publish it there first; "
                         f"a key opens the {side} app's data.", 409)
    try:
        return await neon_url(dep.neon_project_id, environment)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[app-keys] %s %s: database address not read: %s", project_id, environment, exc)
        raise KeyRefused("The app's database could not be reached just now. Try again in a minute.", 503) from exc


def _shape(row: Any, last_used: dict[str, Any] | None = None) -> dict[str, Any]:
    used = (last_used or {}).get(str(row.id))
    return {"id": str(row.id), "environment": row.environment, "label": row.label, "role": row.role,
            "last4": row.last4, "createdAt": row.created_at.isoformat() if row.created_at else None,
            "lastUsedAt": used.isoformat() if isinstance(used, datetime) else used,
            "revokedAt": row.revoked_at.isoformat() if row.revoked_at else None}


async def create_key(db: AsyncSession, project: Any, *, environment: str, role: str, label: str = "",
                     by: uuid.UUID | None = None) -> tuple[str, dict[str, Any]]:
    """Make a key, write its digest into the environment's database, and keep
    the platform's row. Returns the key (shown once) and its row."""
    from models.app_api_key import AppApiKey
    if environment not in ENVIRONMENTS:
        raise KeyRefused("Choose Test or Production.")
    roles = app_roles(project.output_dir)
    if role not in roles:
        raise KeyRefused("Choose one of the app's roles for the key to act as.")
    label = (label or "").strip()[:80]
    url = await database_url(db, project.id, environment)
    key, key_id = mint(environment), uuid.uuid4()
    conn = await connect(url)
    try:
        await conn.execute(_TABLE)
        await conn.execute("INSERT INTO _forge_api_keys (id, label, role, key_hash, last4) VALUES ($1, $2, $3, $4, $5)",
                           key_id, label, role, digest(key), key[-4:])
    finally:
        await conn.close()
    row = AppApiKey(id=key_id, project_id=project.id, environment=environment, label=label, role=role,
                    last4=key[-4:], created_by=by)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return key, _shape(row)


async def revoke_key(db: AsyncSession, project: Any, key_id: uuid.UUID) -> dict[str, Any]:
    """Turn a key off in the environment's database first — the app stops
    answering it on the next call — then mark the platform's row."""
    from models.app_api_key import AppApiKey
    row = (await db.execute(select(AppApiKey).where(AppApiKey.id == key_id, AppApiKey.project_id == project.id))
           ).scalar_one_or_none()
    if row is None:
        raise KeyRefused("There is no such key for this app.", 404)
    if row.revoked_at is None:
        url = await database_url(db, project.id, row.environment)
        conn = await connect(url)
        try:
            await conn.execute(_TABLE)
            await conn.execute("UPDATE _forge_api_keys SET revoked_at = now() WHERE id = $1 AND revoked_at IS NULL",
                               row.id)
        finally:
            await conn.close()
        row.revoked_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(row)
    return _shape(row)


async def list_keys(db: AsyncSession, project: Any) -> list[dict[str, Any]]:
    """The app's keys, newest first, with when each was last used where the
    environment's database answers (it is left out, never guessed, where not)."""
    from models.app_api_key import AppApiKey
    rows = (await db.execute(select(AppApiKey).where(AppApiKey.project_id == project.id)
                             .order_by(AppApiKey.created_at.desc()))).scalars().all()
    last_used: dict[str, Any] = {}
    for environment in {r.environment for r in rows if r.revoked_at is None}:
        try:
            url = await database_url(db, project.id, environment)
            conn = await connect(url)
            try:
                await conn.execute(_TABLE)
                for rec in await conn.fetch("SELECT id, last_used_at FROM _forge_api_keys WHERE last_used_at IS NOT NULL"):
                    last_used[str(rec["id"])] = rec["last_used_at"]
            finally:
                await conn.close()
        except Exception as exc:  # noqa: BLE001 — the list stands without the last-used times
            logger.info("[app-keys] %s %s: last-used times not read: %s", project.id, environment, exc)
    return [_shape(r, last_used) for r in rows]


async def published_sides(db: AsyncSession, project_id: uuid.UUID) -> dict[str, bool]:
    """Which environments a key can be made for: those with a database."""
    from models.deployment import Deployment
    out = {}
    for environment in ENVIRONMENTS:
        dep = (await db.execute(
            select(Deployment.id).where(Deployment.project_id == project_id, Deployment.environment == environment,
                                        Deployment.neon_project_id.isnot(None)).limit(1))).first()
        out[environment] = dep is not None
    return out
