"""Fixes that worked, kept so the next app with the same error takes one (plan §10, steps 3 and 8).

A fix proven on a copy is kept as a patch in the app that proved it
(`.forge/learning/fixes/<signature>.patch`), with a `heal.proven` event. Once
its watch ends without trouble, a `heal.kept` event makes it strong evidence.

`similar(db, signature)` finds them for another app with the same error. If a
kept patch applies cleanly there, the heal tries it on a copy first, before
asking Smith anything; it is proven the same way as a fix Smith writes.

A fix kept in two or more apps that touches only files the platform generated
the same way in every app is drafted as a generated heal
(`data/learning/heals/<signature>.json`), for apps that have the error coming.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from services.learning import events

FIXES = Path(".forge") / "learning" / "fixes"
_SIG = re.compile(r"^[0-9a-f]{8,64}$")


def keep(output_dir: str | Path, signature: str, patch: str, *, project_id: Any, why: str, files: list[str],
         commit: str | None) -> Path | None:
    if not signature or not _SIG.match(signature) or not patch.strip():
        return None
    path = Path(output_dir) / FIXES / f"{signature}.patch"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(patch, encoding="utf-8")
    events.record("heal.proven", output_dir=output_dir, project_id=project_id, outcome="ok", signature=signature,
                  payload={"files": files[:40], "why": why[:400], "commit": commit,
                           "patch": str(FIXES / f"{signature}.patch")})
    return path


async def similar(db, signature: str, *, exclude_project: Any = None, org_id: Any = None,
                  limit: int = 3) -> list[dict[str, Any]]:
    """Fixes for the same error proven in other apps: kept ones first, then the newest.

    From the same organisation, any fix. From another, only one its organisation lets
    help others (`contributes`) that touches only files the platform writes the same way
    in every app: an organisation's own code never travels."""
    from sqlalchemy import select

    from models.learning import LearningEvent
    from models.project import Project

    if not signature:
        return []
    # A fix proven a moment ago in another app may still be in the spool.
    await events.flush_quietly(db)
    rows = (await db.execute(
        select(LearningEvent).where(LearningEvent.kind.in_(("heal.proven", "heal.kept")),
                                    LearningEvent.signature == signature)
        .order_by(LearningEvent.at.desc()).limit(50)
    )).scalars().all()
    kept = {(r.project_id, (r.payload or {}).get("commit")) for r in rows if r.kind == "heal.kept"}
    found: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for r in sorted((r for r in rows if r.kind == "heal.proven"),
                    key=lambda r: ((r.project_id, (r.payload or {}).get("commit")) not in kept, -r.at.timestamp())):
        if r.project_id == exclude_project or r.project_id in seen or r.project_id is None:
            continue
        project = await db.get(Project, r.project_id)
        if project is None or not project.output_dir:
            continue
        if org_id is not None and str(project.org_id) != str(org_id):
            files = (r.payload or {}).get("files") or []
            if r.contributes is False or not files or not all(_same_everywhere(x) for x in files):
                continue
        path = Path(project.output_dir) / FIXES / f"{signature}.patch"
        if not path.is_file():
            continue
        seen.add(r.project_id)
        found.append({"app": Path(project.output_dir).name, "project_id": str(r.project_id),
                      "kept": (r.project_id, (r.payload or {}).get("commit")) in kept,
                      "files": (r.payload or {}).get("files") or [], "why": (r.payload or {}).get("why") or "",
                      "patch": path.read_text(encoding="utf-8")})
        if len(found) >= limit:
            break
    return found


def prompt_block(fixes: list[dict[str, Any]]) -> str:
    """What Smith reads when another app's fix did not apply here as it was."""
    if not fixes:
        return ""
    parts = ["## The same error was fixed in another app\n\nThese fixes were proven there. The files may differ "
             "here; take what fits, and check it against this app's own code."]
    for f in fixes[:2]:
        parts.append(f"Why: {f['why']}\n\n```diff\n{f['patch'][:4000]}\n```")
    return "\n\n".join(parts)


# ── generated heals ────────────────────────────────────────────────────────


def heals_dir() -> Path:
    return events.home() / "heals"


def _same_everywhere(rel: str) -> bool:
    """Files the platform writes the same way in every app: its runtime and library, not a page."""
    return bool(re.match(r"^app/src/(lib|engine|runtime|components/ui|server)/", rel)) and "/pages/" not in rel


async def draft_heals(db, *, min_apps: int = 2) -> list[str]:
    """A generated heal for each fix kept in enough apps that touches only platform-written files."""
    from collections import defaultdict

    from sqlalchemy import select

    from models.learning import LearningEvent

    rows = (await db.execute(select(LearningEvent).where(LearningEvent.kind == "heal.kept"))).scalars().all()
    by_sig: dict[str, set] = defaultdict(set)
    for r in rows:
        if r.signature and r.contributes is not False:
            by_sig[r.signature].add(r.project_id)
    drafted = []
    for sig, apps in by_sig.items():
        if len(apps) < min_apps or (heals_dir() / f"{sig}.json").exists():
            continue
        fixes = await similar(db, sig, limit=1)
        if not fixes or not fixes[0]["kept"] or not all(_same_everywhere(f) for f in fixes[0]["files"]):
            continue
        heals_dir().mkdir(parents=True, exist_ok=True)
        (heals_dir() / f"{sig}.json").write_text(json.dumps({
            "signature": sig, "apps": len(apps), "files": fixes[0]["files"], "why": fixes[0]["why"],
            "patch": fixes[0]["patch"]}, indent=1), encoding="utf-8")
        drafted.append(sig)
    return drafted


def heals(*, with_patch: bool = False) -> list[dict[str, Any]]:
    keys = ("signature", "apps", "files", "why") + (("patch",) if with_patch else ())
    out = []
    for path in sorted(heals_dir().glob("*.json")) if heals_dir().exists() else []:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({k: doc.get(k) for k in keys})
    return out
