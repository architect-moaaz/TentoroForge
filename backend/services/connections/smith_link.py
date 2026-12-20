"""Smith's "connect it to X", through Connections: the app is pointed at one of its organisation's connections
(for Test and for Live), and one is made when there is none, instead of key names being written anywhere.

Keys never pass through here or through the chat: a connection made here has no keys, and the reply says where
they go (Settings → Connections, the connect flow) — a key typed in chat is refused before this is reached
(`connect_service.run`, `secrets_scrub.carries_secret`).
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from services.connections import connectors as C

logger = logging.getLogger(__name__)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 1}


def connectors_named(said: str, org_id: Any = None) -> list[C.Connector]:
    """The connectors the person's words name: by id or name first, else by what they are for."""
    words = _words(said)
    pool = C.available_to(org_id) if org_id is not None else list(C.CONNECTORS.values())
    by_name = [c for c in pool if _words(c.name.removesuffix(" sign-in")) <= words or c.id.replace("_", " ") in said.lower()]
    if by_name:
        return by_name
    return [c for c in pool if words & set(c.tags)]


def _run(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def link_async(db: Any, project: Any, said: str, doc: dict, *, only: tuple[str, ...] = ()) -> dict[str, Any]:
    """{lines, options, chose: [{need, connection}], made: [label]}. Changes only AppConnection rows, and makes
    a keyless connection when the organisation has none for the system named."""
    from services.connections import store
    named = [c for c in (C.get(i) for i in only) if c] if only else connectors_named(said, project.org_id)
    out: dict[str, Any] = {"lines": [], "options": [], "chose": [], "made": [], "connectors": [c.id for c in named]}
    if not named:
        return out
    needs = C.needs_of(doc)
    for c in named:
        if c.serves == C.SYSTEM and not any(n["need"] == f"{C.SYSTEM}:{c.id}" for n in needs):
            # A business system is ready before the first step that uses it is drawn.
            needs.append({"need": f"{C.SYSTEM}:{c.id}", "kind": C.SYSTEM, "label": c.name})
    chosen = {r.need: r for r in await store.app_rows(db, project.id)}
    connections = await store.list_for_org(db, project.org_id)
    for need in needs:
        fits = [c for c in named if c.serves == need["kind"] and (need["kind"] != C.SYSTEM or need["need"].endswith(":" + c.id))]
        if not fits:
            continue
        row = chosen.get(need["need"])
        if row is not None and (row.test_connection_id or row.live_connection_id):
            current = next((x for x in connections if x.id in (row.live_connection_id, row.test_connection_id)), None)
            if current is not None and current.connector in {c.id for c in fits}:
                out["lines"].append(f"{need['label']} already uses {current.label}.")
                continue
        mine = [x for x in connections if x.connector in {c.id for c in fits}]
        if len(mine) > 1:
            out["options"] += [f"Use {x.label} for {need['label'].lower()}" for x in mine]
            out["lines"].append(f"There are {len(mine)} connections that can serve {need['label'].lower()}: "
                                f"{', '.join(x.label for x in mine)}. Which one? (Or choose in App settings → Connections.)")
            continue
        if mine:
            conn = mine[0]
        else:
            conn = await store.create(db, project.org_id, fits[0].id, label=fits[0].name)
            connections.append(conn)
            out["made"].append(conn.label)
        await store.choose(db, project, need["need"], test=str(conn.id), live=str(conn.id))
        out["chose"].append({"need": need["need"], "connection": conn.label})
        ready = store.has_keys(conn, "test") or store.has_keys(conn, "live") or bool(conn.source)
        out["lines"].append(f"{need['label']} uses {conn.label} for Test and Live"
                            + ("." if ready else f" — it has no keys yet: open {conn.label} in Settings → Connections "
                                                 f"and {'sign in' if fits[0].oauth else 'add its keys'} there, then press Test."))
    await db.flush()
    return out


def link(output_dir: str, said: str, *, only: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """`link_async` from Smith's synchronous turn: the project found by its folder. None when it cannot run
    (no database here, no project for the folder) — the caller then says what it did without it."""
    async def go() -> dict[str, Any] | None:
        from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
        from sqlalchemy.pool import NullPool

        from config import DATABASE_URL
        from services.blueprint.service import BlueprintService
        from services.connections.address import _project_for
        engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                project = await _project_for(db, output_dir)
                if project is None:
                    return None
                doc = BlueprintService.load(output_dir=str(output_dir)).doc
                out = await link_async(db, project, said, doc, only=only)
                await db.commit()
                if out["chose"] and project.output_dir:
                    try:
                        from services.env_writer import write_env_local_from_platform
                        await write_env_local_from_platform(project.output_dir, project.org_id, db)
                    except Exception:  # noqa: BLE001 — the preview catches up at its next sync
                        logger.warning("[connections] preview env not rewritten after Smith chose", exc_info=True)
                return out
        finally:
            await engine.dispose()
    try:
        return _run(go())
    except Exception:  # noqa: BLE001 — Connections could not be reached: the caller says what it did
        logger.warning("[connections] Smith could not choose a connection for %s", output_dir, exc_info=True)
        return None


__all__ = ["connectors_named", "link", "link_async"]
