"""Replay what the app folders already hold into the learning stream, and show the patterns.

Reads each app's run ledgers (`.forge/runs/*.jsonl`) and incident ledger
(`.forge/incidents.jsonl`) and passes every line through the same adapters a
live build uses. Nothing is written into an app folder: release pinning and
provenance stamping are left out.

By default everything lands in an in-memory database and the script prints the
top patterns, so their titles can be judged without touching any real table:

    python3.11 scripts/learning_backfill.py --output-root ../output --top 20

`--to-db` writes the events into the configured database instead (only after the
learning migrations have run there).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _lines(path: Path):
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                yield json.loads(raw)
            except ValueError:
                continue
    except OSError:
        return


def replay(output_root: Path) -> dict[str, int]:
    """Every ledger line through the adapters, with no writes into the app folders."""
    from datetime import datetime

    from services.learning import adapters, events

    events.pin_release = lambda *a, **k: 1          # noqa: E731 — no writes into app folders
    adapters._stamp_later = lambda *a, **k: None    # noqa: E731
    counts = {"apps": 0, "run_lines": 0, "incidents": 0}

    real_record = events.record

    def record_at(kind, *, at=None, **kw):
        return real_record(kind, at=at or _at.get("value"), **kw)

    _at: dict[str, object] = {}
    events.record = record_at  # type: ignore[assignment]
    adapters.events.record = record_at  # type: ignore[attr-defined]

    for app in sorted(p for p in output_root.iterdir() if p.is_dir()):
        runs = app / ".forge" / "runs"
        incidents = app / ".forge" / "incidents.jsonl"
        if not runs.is_dir() and not incidents.is_file():
            continue
        counts["apps"] += 1
        for ledger in sorted(runs.glob("*.jsonl")) if runs.is_dir() else []:
            for obj in _lines(ledger):
                at = obj.get("at")
                try:
                    _at["value"] = datetime.fromisoformat(str(at).replace("Z", "+00:00")) if at else None
                except ValueError:
                    _at["value"] = None
                adapters.from_run_event(app, ledger.stem, obj)
                counts["run_lines"] += 1
        for obj in _lines(incidents):
            at = obj.get("at")
            try:
                _at["value"] = datetime.fromisoformat(str(at).replace("Z", "+00:00")) if at else None
            except ValueError:
                _at["value"] = None
            adapters.from_incident(app, obj)
            counts["incidents"] += 1
    return counts


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-root", required=True, help="the folder that holds the app folders")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--to-db", action="store_true", help="write into the configured database")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("FORGE_LEARNING_DIR", tempfile.mkdtemp(prefix="learning-backfill-"))
    if not args.to_db:
        os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"

    counts = replay(Path(args.output_root))

    from sqlalchemy import select

    import models  # noqa: F401 — every table on the metadata
    from database import Base, async_session, engine
    from models.learning import LearningPattern
    from services.learning import events, patterns

    if not args.to_db:
        # Only what the replay needs; the rest of Forge's tables use Postgres types.
        from models.learning import KnowledgeRelease, LearningEvent, LearningEventCount
        from models.org import Organization
        from models.project import Project
        from sqlalchemy.ext.compiler import compiles
        from sqlalchemy.dialects.postgresql import JSONB

        @compiles(JSONB, "sqlite")
        def _jsonb(type_, compiler, **kw):  # noqa: ARG001
            return "JSON"

        tables = [m.__table__ for m in (LearningEvent, LearningEventCount, KnowledgeRelease, LearningPattern,
                                         Organization, Project)]
        for table in tables:
            for col in table.columns:
                if col.server_default is not None and "::" in str(getattr(col.server_default, "arg", "")):
                    col.server_default = None
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    async with async_session() as db:
        flushed = await events.flush(db)
        result = await patterns.rebuild(db)
        top = (await db.execute(
            select(LearningPattern).order_by(LearningPattern.apps.desc(), LearningPattern.events.desc())
            .limit(args.top))).scalars().all()
    rows = [{"title": p.title, "kind": p.kind, "component": p.component, "apps": p.apps, "events": p.events,
             "status": p.status} for p in top]
    if args.json:
        print(json.dumps({"replayed": counts, "events": flushed, **result, "top": rows}, indent=2))
        return
    print(f"Replayed {counts['apps']} apps: {counts['run_lines']} ledger lines, {counts['incidents']} incidents; "
          f"{flushed} events; {result['patterns']} patterns, {result['candidates']} candidates.\n")
    print("| # | Pattern | Kind | Component | Apps | Events | Status |")
    print("|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        title = r["title"].replace("|", "\\|")
        print(f"| {i} | {title} | {r['kind']} | {r['component'] or ''} | {r['apps']} | {r['events']} | {r['status']} |")


if __name__ == "__main__":
    asyncio.run(main())
