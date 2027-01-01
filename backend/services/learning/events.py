"""The learning stream: every signal, written once, scrubbed, never in the way.

Writers are everywhere — build threads, Smith turns, request handlers, the usage
ledger — and most of them have no database session. So `record()` appends one
JSON line to a spool file under the learning folder and returns at once; it never
raises and never blocks on the database. `flush()` moves spooled lines into
`learning_events`, filling in the project, organisation and the organisation's
choice to contribute, and runs every minute from `watch_forever()` (and before
every read of the Learning screens, so they are never a minute behind).

Large evidence (stack traces, transcripts, diffs) goes to the evidence store and
the event keeps its key: a local folder, or an S3 bucket when
``FORGE_LEARNING_EVIDENCE_BUCKET`` names one.

Retention (plan §5.1): event rows keep their detail for 90 days, then become
monthly counts; evidence is kept 13 months, longer while a replay case of a lesson
in force points at it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from services.learning.scrub import scrub, scrub_text

logger = logging.getLogger(__name__)

DETAIL_DAYS = 90
EVIDENCE_DAYS = 396  # 13 months
INLINE_EVIDENCE = 1000  # characters kept in the row; more goes to the store

_lock = threading.Lock()


# ── where things live ──────────────────────────────────────────────────────


def home() -> Path:
    """The learning folder: the spool, the evidence store, the current release."""
    default = Path(__file__).resolve().parents[2] / "data" / "learning"
    return Path(os.environ.get("FORGE_LEARNING_DIR", str(default)))


def _spool_dir() -> Path:
    return home() / "spool"


def _published() -> dict[str, Any]:
    try:
        return json.loads((home() / "current-release.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def current_release() -> int:
    """The newest knowledge release, as last published by the release builder (it may still be staged)."""
    try:
        return int(_published()["id"])
    except (KeyError, TypeError, ValueError):
        return 1


def set_current_release(release_id: int, *, rollout: str = "all", orgs: Iterable[str] = (),
                        stable: int | None = None, share: float = 0.0) -> None:
    """Published by `releases`: the newest release, its stage, and the stable release everyone else keeps."""
    path = home() / "current-release.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"id": int(release_id), "rollout": rollout, "orgs": [str(o) for o in orgs],
                               "stable": int(stable if stable is not None else release_id), "share": share}),
                   encoding="utf-8")
    os.replace(tmp, path)


def _bucket_of(key: Any) -> float:
    import hashlib

    return int(hashlib.sha256(str(key or "").encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def in_stage(published: dict[str, Any], org_id: Any = None, project_id: Any = None) -> bool:
    """Whether an app gets the staged release: its organisation is in the stage, or it falls in the stage's share."""
    rollout = published.get("rollout") or "all"
    if rollout == "all":
        return True
    if rollout not in ("canary", "orgs"):
        return False
    if org_id and str(org_id) in set(published.get("orgs") or []):
        return True
    share = float(published.get("share") or 0)
    key = project_id if rollout == "canary" else org_id
    return bool(key) and _bucket_of(key) < share


def release_for(org_id: Any = None, project_id: Any = None) -> int:
    """The release an app gets now: the newest while its stage includes the app, else the stable one."""
    published = _published()
    if not published:
        return 1
    return int(published["id"]) if in_stage(published, org_id, project_id) else \
        int(published.get("stable") or published["id"])


def pinned_release(output_dir: str | Path | None) -> int | None:
    """The release an app's latest build pinned (`.forge/knowledge/release.json`)."""
    if not output_dir:
        return None
    try:
        doc = json.loads((Path(output_dir) / ".forge" / "knowledge" / "release.json").read_text(encoding="utf-8"))
        return int(doc["id"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pin_release(output_dir: str | Path, run_id: str = "", release_id: int | None = None) -> int:
    """A build starts: it pins the current release (or the one given) into the app."""
    if release_id is None:
        try:
            ctx = json.loads((Path(output_dir) / ".forge" / "knowledge" / "context.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ctx = {}
        release_id = release_for(ctx.get("org_id"), ctx.get("project_id"))
    rid = int(release_id)
    try:
        path = Path(output_dir) / ".forge" / "knowledge" / "release.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"id": rid, "run": run_id, "at": _iso(_now())}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("[learning] could not pin release for %s", output_dir, exc_info=True)
    return rid


# ── evidence ───────────────────────────────────────────────────────────────


def _bucket() -> str:
    return os.environ.get("FORGE_LEARNING_EVIDENCE_BUCKET", "").strip()


def put_evidence(body: Any, *, at: datetime | None = None) -> str | None:
    """Store large evidence (already scrubbed); returns its key."""
    at = at or _now()
    key = f"{at:%Y-%m}/{uuid.uuid4().hex}.json"
    data = json.dumps(body, ensure_ascii=False, default=str)
    bucket = _bucket()
    try:
        if bucket:
            import boto3  # noqa: PLC0415 — only when a bucket is named

            boto3.client("s3").put_object(Bucket=bucket, Key=f"learning/{key}", Body=data.encode("utf-8"),
                                          ContentType="application/json")
        else:
            path = home() / "evidence" / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        return key
    except Exception:  # noqa: BLE001 — evidence lost is a smaller loss than an event lost
        logger.warning("[learning] could not store evidence", exc_info=True)
        return None


def get_evidence(key: str) -> Any:
    bucket = _bucket()
    try:
        if bucket:
            import boto3  # noqa: PLC0415

            body = boto3.client("s3").get_object(Bucket=bucket, Key=f"learning/{key}")["Body"].read()
            return json.loads(body)
        return json.loads((home() / "evidence" / key).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


# ── writing ────────────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat()


def app_key(output_dir: str | Path | None) -> str | None:
    return Path(output_dir).name if output_dir else None


def record(
    kind: str,
    *,
    output_dir: str | Path | None = None,
    app: str | None = None,
    project_id: Any = None,
    org_id: Any = None,
    person_id: Any = None,
    component: str | None = None,
    node: str | None = None,
    outcome: str | None = None,
    model: str | None = None,
    cost_usd: float | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    ms: int | None = None,
    signature: str | None = None,
    payload: dict[str, Any] | None = None,
    evidence: Any = None,
    release_id: int | None = None,
    at: datetime | None = None,
) -> str | None:
    """Spool one event. Scrubbed here; never raises; returns the event id (or None)."""
    try:
        at = at or _now()
        event_id = uuid.uuid4().hex
        evidence_key = None
        if evidence is not None:
            clean = scrub(evidence, limit=50_000) if not isinstance(evidence, str) else scrub_text(evidence, limit=200_000)
            if len(clean if isinstance(clean, str) else json.dumps(clean, default=str)) <= INLINE_EVIDENCE:
                payload = {**(payload or {}), "evidence": clean}
            else:
                evidence_key = put_evidence(clean, at=at)
        line = {
            "id": event_id,
            "at": _iso(at),
            "kind": kind,
            "app": app or app_key(output_dir),
            "project_id": str(project_id) if project_id else None,
            "org_id": str(org_id) if org_id else None,
            "person_id": str(person_id) if person_id else None,
            "component": component,
            "node": (node or None) and str(node)[:120],
            "release_id": release_id if release_id is not None else pinned_release(output_dir),
            "model": model,
            "outcome": outcome,
            "cost_usd": cost_usd,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "ms": ms,
            "signature": signature,
            "payload": scrub(payload or {}),
            "evidence_key": evidence_key,
        }
        text = json.dumps(line, ensure_ascii=False, default=str)
        spool = _spool_dir()
        with _lock:
            spool.mkdir(parents=True, exist_ok=True)
            # One file per process: two workers never interleave inside a line.
            with (spool / f"events-{at:%Y%m%d}-{os.getpid()}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        for listener in list(_listeners):
            try:
                listener(line)
            except Exception:  # noqa: BLE001
                pass
        return event_id
    except Exception:  # noqa: BLE001 — the stream never breaks the work it describes
        logger.debug("[learning] event not recorded", exc_info=True)
        return None


#: In-process listeners (tests; later the live Reviewer feed).
_listeners: list[Callable[[dict[str, Any]], None]] = []


def spooled() -> list[dict[str, Any]]:
    """What is waiting in the spool (tests and the overview's "not flushed yet")."""
    out: list[dict[str, Any]] = []
    for path in sorted(_spool_dir().glob("events-*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


# ── flushing ───────────────────────────────────────────────────────────────


def _uuid(value: Any) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _ensure_partitions(db, months: set[str]) -> None:
    """On Postgres, a partition per month (and the next), before rows land in the default one."""
    if db.bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    for month in sorted(months):
        y, m = (int(x) for x in month.split("-"))
        for yy, mm in ((y, m), (y + (m // 12), m % 12 + 1)):
            start = date(yy, mm, 1)
            end = date(yy + (mm // 12), mm % 12 + 1, 1)
            name = f"learning_events_y{yy}m{mm:02d}"
            try:
                async with db.begin_nested():
                    await db.execute(text(
                        f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF learning_events "
                        f"FOR VALUES FROM ('{start}') TO ('{end}')"))
            except Exception:  # noqa: BLE001 — rows for that month already sit in the default partition
                logger.debug("[learning] partition %s not created", name, exc_info=True)


async def flush(db) -> int:
    """Move spooled events into `learning_events`. Returns how many were written."""
    from sqlalchemy import select

    from models.learning import LearningEvent
    from models.org import Organization
    from models.project import Project

    spool = _spool_dir()
    if not spool.is_dir():
        return 0
    claimed: list[Path] = []
    with _lock:
        for path in sorted(spool.glob("events-*.jsonl")):
            target = path.with_suffix(f".{uuid.uuid4().hex[:6]}.flushing")
            try:
                os.replace(path, target)
                claimed.append(target)
            except OSError:
                continue
    if claimed:
        # A writer that opened the file just before it was claimed finishes its line first.
        await asyncio.sleep(0.05)
    lines: list[dict[str, Any]] = []
    for path in claimed:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                continue
    if not lines:
        for path in claimed:
            path.unlink(missing_ok=True)
        return 0
    try:
        projects = (await db.execute(select(Project.id, Project.org_id, Project.short_id, Project.output_dir))).all()
        by_key: dict[str, tuple[uuid.UUID, uuid.UUID | None]] = {}
        by_id: dict[uuid.UUID, uuid.UUID | None] = {}
        for pid, oid, short_id, output_dir in projects:
            by_id[pid] = oid
            if output_dir:
                by_key[Path(output_dir).name] = (pid, oid)
            if short_id:
                by_key.setdefault(short_id, (pid, oid))
        orgs = (await db.execute(select(Organization.id, Organization.settings))).all()
        contributes = {
            oid: bool(((settings or {}).get("learning") or {}).get("contributes", True))
            for oid, settings in orgs
        }
        months = set()
        rows = []
        for line in lines:
            pid = _uuid(line.get("project_id"))
            oid = _uuid(line.get("org_id"))
            if pid is None and line.get("app") in by_key:
                pid, found_org = by_key[line["app"]]
                oid = oid or found_org
            if pid is not None and oid is None:
                oid = by_id.get(pid)
            at = datetime.fromisoformat(line["at"])
            months.add(f"{at:%Y-%m}")
            rows.append(LearningEvent(
                id=_uuid(line.get("id")) or uuid.uuid4(), at=at, kind=line["kind"], app=line.get("app"),
                org_id=oid, project_id=pid, person_id=_uuid(line.get("person_id")), component=line.get("component"), node=line.get("node"),
                release_id=line.get("release_id"), model=line.get("model"), outcome=line.get("outcome"),
                cost_usd=line.get("cost_usd"), tokens_in=line.get("tokens_in"), tokens_out=line.get("tokens_out"),
                ms=line.get("ms"), signature=line.get("signature"), payload=line.get("payload") or {},
                evidence_key=line.get("evidence_key"),
                contributes=contributes.get(oid, True) if oid else True,
            ))
        await _ensure_partitions(db, months)
        db.add_all(rows)
        await db.commit()
    except Exception:
        await db.rollback()
        # Put the lines back for the next flush.
        with _lock:
            spool.mkdir(parents=True, exist_ok=True)
            with (spool / f"events-{_now():%Y%m%d}-{os.getpid()}.jsonl").open("a", encoding="utf-8") as fh:
                for line in lines:
                    fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        for path in claimed:
            path.unlink(missing_ok=True)
        raise
    for path in claimed:
        path.unlink(missing_ok=True)
    return len(rows)


async def flush_quietly(db) -> int:
    try:
        return await flush(db)
    except Exception:  # noqa: BLE001
        logger.warning("[learning] flush failed; lines kept for the next one", exc_info=True)
        return 0


# ── retention ──────────────────────────────────────────────────────────────


async def age_out(db, *, now: datetime | None = None, keep_evidence: Callable[[], set[str]] | None = None) -> dict[str, int]:
    """Plan §5.1: rows older than 90 days become monthly counts; evidence older than
    13 months is deleted unless something still proving a lesson points at it."""
    from sqlalchemy import delete, select

    from models.learning import LearningEvent, LearningEventCount

    now = now or _now()
    cutoff = now - timedelta(days=DETAIL_DAYS)
    old = (await db.execute(
        select(LearningEvent.at, LearningEvent.kind, LearningEvent.component, LearningEvent.signature,
               LearningEvent.outcome, LearningEvent.org_id, LearningEvent.cost_usd)
        .where(LearningEvent.at < cutoff)
    )).all()
    buckets: dict[tuple, list[float]] = {}
    for at, kind, component, signature, outcome, org_id, cost in old:
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        key = (f"{at:%Y-%m}", kind, component, signature, outcome, org_id)
        buckets.setdefault(key, []).append(float(cost or 0))
    for (month, kind, component, signature, outcome, org_id), costs in buckets.items():
        db.add(LearningEventCount(month=month, kind=kind, component=component, signature=signature,
                                  outcome=outcome, org_id=org_id, events=len(costs), cost_usd=sum(costs) or None))
    await db.execute(delete(LearningEvent).where(LearningEvent.at < cutoff))
    await db.commit()

    removed = 0
    if not _bucket():
        keep = keep_evidence() if keep_evidence else set()
        limit = now - timedelta(days=EVIDENCE_DAYS)
        root = home() / "evidence"
        if root.is_dir():
            for month_dir in root.iterdir():
                try:
                    month_start = datetime.strptime(month_dir.name, "%Y-%m").replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                if month_start >= limit:
                    continue
                for path in month_dir.glob("*.json"):
                    if f"{month_dir.name}/{path.name}" in keep:
                        continue
                    path.unlink(missing_ok=True)
                    removed += 1
    return {"rolled_up": len(old), "evidence_removed": removed}


async def erase_org(db, org_id: Any) -> int:
    """An organisation leaves or asks for erasure: its events and their evidence go now."""
    from sqlalchemy import delete, select

    from models.learning import LearningEvent

    oid = _uuid(org_id)
    keys = [k for (k,) in (await db.execute(
        select(LearningEvent.evidence_key).where(LearningEvent.org_id == oid, LearningEvent.evidence_key.isnot(None))
    )).all()]
    result = await db.execute(delete(LearningEvent).where(LearningEvent.org_id == oid))
    await db.commit()
    if not _bucket():
        for key in keys:
            (home() / "evidence" / key).unlink(missing_ok=True)
    return int(result.rowcount or 0)


async def _step(db, name: str, fn: Callable[[], Any]) -> None:
    """One scheduled step: committed on its own, so one that fails never skips the rest.
    Not run while the loop is paused."""
    if paused():
        logger.info("[learning] paused: %s not run", name)
        return
    try:
        await fn()
        await db.commit()
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.warning("[learning] %s failed", name, exc_info=True)
        await db.rollback()


#: On the volume: when each scheduled step last ran, so a restart does not run them again.
SCHEDULE = "schedule.json"
#: Its presence pauses the loop before its next step, with no restart: `touch <learning dir>/paused`.
#: Heals and learned fixes do not write to any app while it is there.
PAUSED = "paused"
def paused() -> bool:
    return (home() / PAUSED).exists()


#: An app kept by hand holds this file; what it says is the reason. It is a fact about the app, kept with it.
#: Forge's learning never writes into such an app: no heal, no learned fix, no undo of a fix (by the watch or by
#: the owner's one click), no file of its own. The app's errors stay open, with this as the reason, and
#: learning still reads it.
KEPT_BY_HAND = Path(".forge") / "kept-by-hand"
def kept_by_hand(output_dir: str | Path | None) -> str | None:
    """Why Forge does not write into this app, or None when it may."""
    if not output_dir:
        return None
    try:
        said = (Path(output_dir) / KEPT_BY_HAND).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        # There but unreadable (a folder, no permission, not text): the safe side is to leave the app alone.
        said = ""
    said = " ".join(said.split())[:200]
    return "the app is kept by hand, so Forge does not write into it" + (f" ({said})" if said else "")


#: Single files kept by hand, beside the whole-app marker above: a file a person changed in the app's own
#: repository (`services.git_repos.imports`) and Forge brought in. Writing the app out again (`sync_app.sync`, its
#: `catch_up`, a publish's refresh of the platform's files) leaves each as the person made it. Paths are relative to
#: the app's folder (the repository's root), as git names them: {"files": {"app/src/x.tsx": {...}}}.
KEPT_BY_HAND_FILES = Path(".forge") / "kept-by-hand-files.json"


def kept_by_hand_files(output_dir: str | Path | None) -> dict[str, dict]:
    """The files kept by hand in this app, each with where it came from; {} when none."""
    if not output_dir:
        return {}
    try:
        doc = json.loads((Path(output_dir) / KEPT_BY_HAND_FILES).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("[kept-by-hand] %s could not be read", Path(output_dir) / KEPT_BY_HAND_FILES)
        return {}
    files = doc.get("files") if isinstance(doc, dict) else None
    return {str(k): (v if isinstance(v, dict) else {}) for k, v in (files or {}).items() if isinstance(k, str)}


def keep_files_by_hand(output_dir: str | Path, files: dict[str, dict]) -> dict[str, dict]:
    """Add files to the list (each path → what it says about them); the whole list after."""
    path = Path(output_dir) / KEPT_BY_HAND_FILES
    kept = kept_by_hand_files(output_dir)
    kept.update({str(k).lstrip("/"): dict(v) for k, v in files.items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"files": dict(sorted(kept.items()))}, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return kept


def _project_root_of(folder: str | Path) -> Path | None:
    """The app's folder that holds the list, from it or from its `app/` directory."""
    here = Path(folder)
    for candidate in (here, here.parent):
        if (candidate / KEPT_BY_HAND_FILES).is_file():
            return candidate
    return None


class files_kept_by_hand:
    """Around anything that writes the app out: each file kept by hand is as the person left it afterwards (put
    back if it was written over, taken away again if the person had deleted it). `folder` is the app's folder or
    its `app/` directory. `.restored` lists what had to be put back, relative to the app's folder."""

    def __init__(self, folder: str | Path):
        self.root = _project_root_of(folder)
        self.held: dict[str, bytes | None] = {}
        self.restored: list[str] = []

    def __enter__(self) -> "files_kept_by_hand":
        if self.root is None:
            return self
        for rel in kept_by_hand_files(self.root):
            f = self.root / rel
            try:
                self.held[rel] = f.read_bytes() if f.is_file() else None
            except OSError:
                continue
        return self

    def __exit__(self, *exc) -> None:
        for rel, was in self.held.items():
            f = self.root / rel
            try:
                now = f.read_bytes() if f.is_file() else None
                if now == was:
                    continue
                if was is None:
                    f.unlink(missing_ok=True)
                else:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(was)
                self.restored.append(rel)
            except OSError:
                logger.warning("[kept-by-hand] %s could not be put back", f, exc_info=True)
        if self.restored:
            logger.info("[kept-by-hand] %s: %d file(s) kept as the person made them: %s",
                        self.root, len(self.restored), ", ".join(self.restored[:8]))


def _schedule() -> dict[str, str]:
    try:
        return json.loads((home() / SCHEDULE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ran(step: str, when: str) -> None:
    doc = _schedule()
    doc[step] = when
    path = home() / SCHEDULE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    os.replace(tmp, path)


async def watch_forever(interval_s: float = 60.0) -> None:
    """Flush every minute; check fixes being watched every five.
    Every hour: sort changes, recount patterns, relearn taste, move a staged release on.
    Once a day: age out, turn the day's candidate patterns into lessons, replay, look for
    silent faults, apply learned fixes, read Forge's own history.
    Once a week: recheck scopes, rebuild reference patterns, retire, check the reviewer
    for drift, and conclude experiments.

    One worker runs this loop (`services.leader.run_when_leading`). When each
    step last ran is kept on the volume (`SCHEDULE`), so a restart or a cutover
    does not run the day's or the week's steps again. `PAUSED` is read before
    every step, so even a long daily pass stops at the next one."""
    from database import async_session

    started = False
    last_watched = 0.0
    while True:
        try:
            async with async_session() as db:
                await flush_quietly(db)
                if not started:
                    from services.learning import guard, proof

                    # What a stopped backend left: heals put back or finished, copies removed.
                    await asyncio.to_thread(guard.recover)
                    await asyncio.to_thread(proof.sweep_copies)
                    started = True
                if paused():
                    raise _Skip
                from services.learning import (experiments, fixes, forge_dev, heal, iterations, overlays,
                                               patterns, pipeline, reference, replay, retire, reviewer, rollout,
                                               scopes, silent, watch)

                if time.monotonic() - last_watched >= 300:
                    await _step(db, "watch", lambda: watch.check(db))
                    last_watched = time.monotonic()
                ran = _schedule()
                today = _now().date().isoformat()
                hour = _now().replace(minute=0, second=0, microsecond=0).isoformat()
                week = "%d-W%02d" % _now().date().isocalendar()[:2]
                if ran.get("hourly") != hour:
                    _ran("hourly", hour)

                    async def hourly() -> None:
                        await iterations.label_pending(db)
                        await flush_quietly(db)
                        await patterns.rebuild(db)
                        await overlays.rebuild(db)

                    await _step(db, "hourly counts", hourly)
                    await _step(db, "rollout", lambda: rollout.advance(db))
                if ran.get("daily") != today:
                    # Marked before it runs: a step that stops the worker is not run again on the next start.
                    _ran("daily", today)

                    async def aged() -> None:
                        kept = await pipeline.evidence_kept(db)
                        await age_out(db, keep_evidence=lambda: kept)

                    async def forge_history() -> None:
                        forge_dev.read()

                    await _step(db, "age out", aged)
                    await _step(db, "forge history", forge_history)
                    await _step(db, "propose", lambda: pipeline.propose(db))
                    await _step(db, "replay", lambda: replay.run_in_force(db))
                    await _step(db, "draft heals", lambda: fixes.draft_heals(db))
                    await _step(db, "silent faults", lambda: silent.nightly(db))
                    await _step(db, "learned heals", lambda: heal.apply_learned_everywhere(db))
                    from services.learning import code_merge

                    await _step(db, "code merges", lambda: code_merge.consider_open(db))
                if ran.get("weekly") != week:
                    _ran("weekly", week)
                    await _step(db, "scopes", lambda: scopes.recheck(db))
                    await _step(db, "reference patterns", lambda: reference.rebuild(db))
                    await _step(db, "retire", lambda: retire.weekly(db))
                    await _step(db, "reviewer drift", lambda: reviewer.drift_check(db))
                    await _step(db, "experiments", lambda: experiments.conclude(db))
        except asyncio.CancelledError:
            raise
        except _Skip:
            pass
        except Exception:  # noqa: BLE001
            logger.warning("[learning] watch pass failed", exc_info=True)
        await asyncio.sleep(interval_s)


class _Skip(Exception):
    """The loop is paused."""
