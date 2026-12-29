"""After a proven fix goes live, it is watched before it is trusted (plan §10, step 6).

The window is 24 hours or 200 sessions, whichever comes later. Inside it, the
same error again, or a new error in a file the fix touched, reverts the fix on
its own (its patch backwards, `guard.revert`), reopens the errors and tells the owner.
At the end of it the fix is kept, and becomes strong evidence: a fix other apps
can take (`fixes.similar`).

Sessions are counted from `app.session` events. An app that has never sent one
is watched for the 24 hours alone, and the watch says so.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from services.learning import events

logger = logging.getLogger(__name__)

HOURS = 24
SESSIONS = 200


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def start(db, *, project_id: Any, output_dir: str | Path, commit: str, previous_commit: str | None,
                signatures: list[str], files: list[str], exception_ids: list[str], proof: dict[str, Any],
                now: datetime | None = None) -> Any:
    from models.learning import LearningWatch

    now = now or datetime.now(timezone.utc)
    w = LearningWatch(project_id=project_id, app=Path(output_dir).name, commit=commit, previous_commit=previous_commit,
                      signatures=sorted(set(s for s in signatures if s)), files=sorted(set(files)),
                      exception_ids=[str(e) for e in exception_ids], proof=proof, started_at=now,
                      until_at=now + timedelta(hours=HOURS), sessions_needed=SESSIONS, status="watching")
    db.add(w)
    await db.flush()
    events.record("heal.applied", output_dir=output_dir, project_id=project_id, outcome="ok",
                  payload={"commit": commit, "files": w.files, "signatures": w.signatures, "watch": str(w.id)})
    return w


def revert(output_dir: str | Path, commit: str) -> tuple[bool, str]:
    """The fix taken back out as its own patch backwards (`guard.revert`): an edit made since that nobody
    committed stays, and where the two share lines nothing is changed and the owner is told."""
    from services.learning import guard

    return guard.revert(output_dir, commit)


def _touches(source_file: str | None, files: list[str]) -> bool:
    if not source_file:
        return False
    src = str(source_file).lstrip("./")
    return any(src.endswith(f) or f.endswith(src) for f in files)


async def _sessions(db, app: str | None, since: datetime) -> tuple[int, bool]:
    from sqlalchemy import func, select

    from models.learning import LearningEvent

    if not app:
        return 0, False
    ever = (await db.execute(select(func.count()).select_from(LearningEvent).where(
        LearningEvent.kind == "app.session", LearningEvent.app == app))).scalar() or 0
    if not ever:
        return 0, False
    seen = (await db.execute(select(func.count()).select_from(LearningEvent).where(
        LearningEvent.kind == "app.session", LearningEvent.app == app, LearningEvent.at >= since))).scalar() or 0
    return int(seen), True


async def _tell(project_id: Any, text: str, metadata: dict[str, Any]) -> None:
    from database import async_session
    from models.project import Conversation, MessageRole, MessageType

    try:
        async with async_session() as db:
            db.add(Conversation(project_id=project_id, role=MessageRole.assistant, content=text,
                                message_type=MessageType.chat, metadata_=metadata))
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("[learning] could not tell the owner about a watched fix", exc_info=True)


async def check(db, *, now: datetime | None = None,
                reverter: Callable[[str | Path, str], tuple[bool, str]] = revert,
                tell: Callable[..., Any] = _tell) -> dict[str, int]:
    """Every watched fix: revert, keep, or keep watching."""
    from sqlalchemy import select

    from models.learning import LearningWatch
    from models.project import Project
    from models.runtime_exception import RuntimeException, RuntimeExceptionStatus
    from services.learning.signatures import for_runtime_error

    now = _aware(now) if now else datetime.now(timezone.utc)
    out = {"reverted": 0, "kept": 0, "watching": 0, "held": 0}
    watching = (await db.execute(select(LearningWatch).where(LearningWatch.status == "watching"))).scalars().all()
    for w in watching:
        project = await db.get(Project, w.project_id) if w.project_id else None
        output_dir = getattr(project, "output_dir", None)
        started = _aware(w.started_at)
        rows = (await db.execute(select(RuntimeException).where(RuntimeException.project_id == w.project_id))).scalars().all()
        # Every error the app reported after the fix went live, the healed ones included.
        fresh = [r for r in rows if r.last_seen_at and _aware(r.last_seen_at) > started]
        again = [r for r in fresh if for_runtime_error(getattr(r.kind, "value", r.kind), r.message, r.stack)
                 in set(w.signatures)]
        near = [r for r in fresh if _touches(r.source_file, w.files)]
        if (again or near) and output_dir:
            why = ("the same error came back" if again else "a new error appeared in a file it changed")
            kept = events.kept_by_hand(output_dir)
            if kept:
                # Taking the fix back out is a write too: it is left in, and the owner is told.
                w.status, w.ended_at = "held", now
                w.reason = f"{why}, but {kept}: the fix is left in, to take out by hand"
                for exc_id in w.exception_ids:
                    row = next((r for r in rows if str(r.id) == exc_id), None)
                    if row is not None:
                        row.status = RuntimeExceptionStatus.open
                        row.resolution_summary = f"The fix should come out: {w.reason}."
                events.record("heal.held", output_dir=output_dir, project_id=w.project_id, outcome="held",
                              payload={"commit": w.commit, "why": why, "signatures": w.signatures, "watch": str(w.id)})
                await tell(w.project_id,
                           f"My fix ({w.commit[:8]}) should come out: {why} after it went live. But {kept}, so I "
                           f"left it in. Take it out by hand.",
                           {"self_heal_watch": True, "status": w.status, "commit": w.commit, "reason": w.reason})
                out["held"] += 1
                continue
            ok, said = reverter(output_dir, w.commit)
            w.status, w.ended_at = ("reverted" if ok else "revert_failed"), now
            w.reason = why if ok else f"{why}, and the revert did not apply: {said}"
            for exc_id in w.exception_ids:
                row = next((r for r in rows if str(r.id) == exc_id), None)
                if row is not None and ok:
                    row.status = RuntimeExceptionStatus.open
                    row.resolution_summary = f"The fix was reverted: {why}."
            events.record("heal.reverted", output_dir=output_dir, project_id=w.project_id,
                          outcome="reverted" if ok else "failed",
                          payload={"commit": w.commit, "why": why, "signatures": w.signatures, "watch": str(w.id)})
            await tell(w.project_id,
                       (f"I undid my fix ({w.commit[:8]}): {why} after it went live. The error is open again."
                        if ok else f"My fix ({w.commit[:8]}) needs undoing: {why}, but the undo did not apply "
                                   f"cleanly. Ask me to undo it, or look at it with me."),
                       {"self_heal_watch": True, "status": w.status, "commit": w.commit, "reason": w.reason})
            out["reverted"] += 1
            continue
        seen, counted = await _sessions(db, w.app, started)
        w.sessions_seen = seen
        if now >= _aware(w.until_at) and (not counted or seen >= w.sessions_needed):
            w.status, w.ended_at = "kept", now
            w.reason = (f"no sign of trouble in {HOURS} hours and {seen} sessions" if counted else
                        f"no sign of trouble in {HOURS} hours (this app does not report sessions yet)")
            events.record("heal.kept", output_dir=output_dir, project_id=w.project_id, outcome="ok",
                          signature=(w.signatures or [None])[0],
                          payload={"commit": w.commit, "files": w.files, "signatures": w.signatures,
                                   "watch": str(w.id), "sessions": seen if counted else None})
            out["kept"] += 1
        else:
            out["watching"] += 1
    await db.flush()
    return out


async def undo(db, project_id: Any, commit: str, *, by: str,
               reverter: Callable[[str | Path, str], tuple[bool, str]] = revert) -> dict[str, Any]:
    """The owner's one-click undo of a fix Smith applied."""
    from sqlalchemy import select

    from models.learning import LearningWatch
    from models.project import Project

    project = await db.get(Project, project_id)
    if project is None or not project.output_dir:
        return {"ok": False, "why": "no such app"}
    kept = events.kept_by_hand(project.output_dir)
    if kept:
        return {"ok": False, "why": f"{kept}: take the fix out by hand"}
    ok, said = reverter(project.output_dir, commit)
    if not ok:
        return {"ok": False, "why": said or "the undo did not apply"}
    for w in (await db.execute(select(LearningWatch).where(LearningWatch.project_id == project_id,
                                                           LearningWatch.commit == commit))).scalars():
        w.status, w.ended_at, w.reason = "undone", datetime.now(timezone.utc), "undone by the owner"
    events.record("heal.undone", output_dir=project.output_dir, project_id=project_id, outcome="reverted",
                  payload={"commit": commit, "by": "owner"})
    await db.flush()
    return {"ok": True}


def out(w: Any) -> dict[str, Any]:
    return {
        "id": str(w.id), "project_id": str(w.project_id) if w.project_id else None, "app": w.app,
        "commit": w.commit, "previous_commit": w.previous_commit, "signatures": w.signatures, "files": w.files,
        "proof": w.proof or {}, "started_at": w.started_at.isoformat() if w.started_at else None,
        "until_at": w.until_at.isoformat() if w.until_at else None, "sessions_needed": w.sessions_needed,
        "sessions_seen": w.sessions_seen, "status": w.status, "reason": w.reason,
        "ended_at": w.ended_at.isoformat() if w.ended_at else None,
    }
