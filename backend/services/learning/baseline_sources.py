"""Read what the measures need: projects, conversations and runtime errors from
the database, build runs and Blueprint commits from each app's folder, and the
model-call rows from the usage ledger.

Kept apart from `measures` so the rules there stay pure.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.project import Conversation, Project
from models.runtime_exception import RuntimeException
from services.learning.measures import (
    App,
    Message,
    RuntimeError_,
    blueprint_commits,
    build_runs,
    parse_at,
)


def _value(enum_or_str) -> str:
    return getattr(enum_or_str, "value", enum_or_str) or ""


async def load_apps(db: AsyncSession, *, since: datetime) -> list[App]:
    """Every project with a folder on disk, with what it said and did since `since`."""
    projects = (await db.execute(select(Project.id, Project.short_id, Project.output_dir))).all()
    apps: dict[object, App] = {}
    for pid, short_id, output_dir in projects:
        key = Path(output_dir).name if output_dir else (short_id or str(pid))
        app = App(key=key)
        if output_dir and Path(output_dir).is_dir():
            app.runs = build_runs(output_dir)
            app.commits = blueprint_commits(output_dir)
        apps[pid] = app

    rows = (await db.execute(
        select(Conversation.project_id, Conversation.role, Conversation.content,
               Conversation.message_type, Conversation.metadata_, Conversation.created_at)
        .where(Conversation.created_at >= since.replace(tzinfo=None))
    )).all()
    for pid, role, content, mtype, meta, created in rows:
        app = apps.get(pid)
        at = parse_at(created)
        if app is None or at is None:
            continue
        app.messages.append(Message(at=at, role=_value(role), content=content or "",
                                    meta=meta if isinstance(meta, dict) else {}, kind=_value(mtype) or "chat"))

    errs = (await db.execute(
        select(RuntimeException.project_id, RuntimeException.first_seen_at,
               RuntimeException.last_seen_at, RuntimeException.occurrence_count)
    )).all()
    for pid, first, last, count in errs:
        app = apps.get(pid)
        if app is not None:
            app.errors.append(RuntimeError_(first_seen=parse_at(first), last_seen=parse_at(last),
                                            occurrences=int(count or 1)))
    return list(apps.values())


def load_usage() -> list[dict]:
    """The model-call rows (`services.build_usage`)."""
    from services.build_usage import read_ledger

    try:
        return list(read_ledger())
    except Exception:  # noqa: BLE001 — an unreadable ledger is no spend, reported as such
        return []
