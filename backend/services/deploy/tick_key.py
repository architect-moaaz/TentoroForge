"""THE CLOCK'S KEY, KEPT BY THE PLATFORM.

An app's `/api/cron/tick` answers only a caller that carries its CRON_SECRET.
On Test the platform is that caller (`services.deploy.test_clock`), and a Test
publish sends the same key to Vercel. The key used to live only in the app's
`.env.local` on the host: a sync that rewrote the file, or a hand upload over
it, lost it, the next publish minted another, and every tick after was refused
(DITANS, 2026-11-30 and 2026-12-07).

Now the platform keeps each app's key itself, sealed on the project row
(`projects.tick_key_sealed`, AES-GCM under FORGE_INTEGRATIONS_SECRET). A Test
publish sends that key and writes it back into the app's `.env.local` when the
file has lost or changed it; the clock calls with it. An app the platform holds
no key for yet keeps the one its file has — adopted at its next Test publish,
or by the clock the first time the app accepts it — so nothing live changes
key. Where the key cannot be sealed (no master secret, no project row) the file
stays the keeper, as before.
"""
from __future__ import annotations

import logging
import secrets
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: The HKDF purpose the key is sealed under — its own, apart from integrations'.
_PURPOSE = "app-tick-key"
_LINE = "CRON_SECRET="


def mint() -> str:
    return secrets.token_urlsafe(24)


def seal(key: str) -> str:
    """The key sealed for the project row: `<iv>.<ciphertext>`. Raises
    `CryptoError` when the platform has no master secret."""
    from services.platform_integrations_crypto import encrypt
    ct, iv = encrypt(_PURPOSE, key)
    return f"{iv}.{ct}"


def unseal(sealed: str | None) -> str:
    """The key a project row holds; "" when it holds none or cannot be read."""
    if not sealed:
        return ""
    from services.platform_integrations_crypto import CryptoError, decrypt
    iv, _, ct = sealed.partition(".")
    try:
        return decrypt(_PURPOSE, ct, iv)
    except CryptoError:
        logger.warning("[tick-key] a stored clock key could not be read; the app's own is used")
        return ""


def in_app(app_dir: str | Path) -> str:
    """The key the app's own files hold (the one it runs with locally)."""
    from services.blueprint.assembly import existing_secrets
    return existing_secrets(app_dir).get("CRON_SECRET", "")


def write_to_app(app_dir: str | Path, key: str) -> bool:
    """Put `key` in the app's `.env.local`: over the line the app reads (the
    first), or, when it has none, above the platform's managed block, which a
    sync rewrites. False when the file cannot be written."""
    from services.env_writer import _MANAGED_MARKER
    f = Path(app_dir) / ".env.local"
    try:
        text = f.read_text("utf-8") if f.exists() else ""
        lines = text.splitlines(keepends=True)
        line = f"{_LINE}{key}\n"
        at = next((i for i, ln in enumerate(lines) if ln.strip().startswith(_LINE)), None)
        if at is not None:
            if lines[at].strip() == line.strip():
                return True
            lines[at] = line
            text = "".join(lines)
        elif _MANAGED_MARKER in text:
            head, _, tail = text.partition(_MANAGED_MARKER)
            text = head + ("" if not head or head.endswith("\n") else "\n") + line + _MANAGED_MARKER + tail
        else:
            text = text + ("" if not text or text.endswith("\n") else "\n") + line
        f.write_text(text, "utf-8")
        return True
    except OSError:
        logger.warning("[tick-key] could not write the clock key into %s", f, exc_info=True)
        return False


async def _project(db: Any, project_id: Any):
    from models.project import Project
    try:
        return await db.get(Project, project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id)))
    except Exception:  # noqa: BLE001 — no row to keep it on: the file keeps it
        return None


async def _store(db: Any, project: Any, key: str) -> bool:
    from services.platform_integrations_crypto import CryptoError
    try:
        project.tick_key_sealed = seal(key)
        await db.commit()
        return True
    except CryptoError:
        logger.warning("[tick-key] FORGE_INTEGRATIONS_SECRET is not set; the clock key stays in the app's files only")
    except Exception:  # noqa: BLE001 — never fails a publish
        await db.rollback()
        logger.warning("[tick-key] could not store the clock key", exc_info=True)
    return False


async def for_test(db: Any, project_id: Any, app_dir: str | Path) -> str:
    """The key a Test publish sends: the platform's when it has one (written
    back into the app's files if they lost or changed it), else the app's own,
    else a new one — stored either way, so the next publish and the clock
    agree. "" only when the key can be neither stored nor written."""
    local = in_app(app_dir)
    project = await _project(db, project_id)
    stored = unseal(getattr(project, "tick_key_sealed", None)) if project is not None else ""
    if stored:
        if local != stored:
            write_to_app(app_dir, stored)
        return stored
    key = local or mint()
    kept = project is not None and await _store(db, project, key)
    if not local and not write_to_app(app_dir, key) and not kept:
        return ""
    return key


async def adopt(project_id: Any, key: str) -> bool:
    """Store a key the app has just been seen to accept, when the platform
    holds none yet. Never replaces a stored key."""
    if not key:
        return False
    from database import async_session
    async with async_session() as db:
        project = await _project(db, project_id)
        if project is None or getattr(project, "tick_key_sealed", None):
            return False
        return await _store(db, project, key)


__all__ = ["adopt", "for_test", "in_app", "mint", "seal", "unseal", "write_to_app"]
