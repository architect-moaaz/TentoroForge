"""A heal's fix, proven on a copy and then applied at once, then watched (plan §10).

`self_healing` asks Smith for the fix as before. What changes is what happens to
it:

* Before Smith is asked, a fix for the same error proven in another app
  (`fixes.similar`) is tried: if it applies here and passes the same proof, it
  is applied without asking Smith anything.
* Smith's edits are taken off the live app as a patch the moment its turn
  ends, so nothing unproven stays live. The patch is measured against a copy
  of the app made just before the turn (`guard`), never against its last
  commit, and the files are put back byte for byte: work nobody committed stays.
* The patch is proven on a copy (`proof.prove`): reproduce first, then the fix.
* Proven, it goes live at once: applied, committed, and watched (`watch`). The
  commit carries only the fix's own lines (`guard.commit_patch`), and nothing is
  written if a file it touches changed after it was proven.
  Not proven, it is not applied, the errors stay open, and the owner is told why.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from services.learning import fixes, guard, proof, statements, watch

logger = logging.getLogger(__name__)

#: Swapped in tests; the default copies the app and runs it.
RUNNER_FACTORY: Callable[[str | Path], proof.Runner] = proof.CopyRunner


@dataclass
class Outcome:
    applied: bool = False
    commit: str | None = None
    files: list[str] = field(default_factory=list)
    proof: dict[str, Any] = field(default_factory=dict)
    why: str = ""
    from_app: str | None = None
    watch_id: str | None = None


def signature_of(exc: dict[str, Any]) -> str:
    from services.learning.signatures import for_runtime_error

    return for_runtime_error(exc.get("kind") or "", exc.get("message") or exc.get("error_message") or "",
                             exc.get("stack"))


def _prove(output_dir: str, batch: list[dict[str, Any]], patch: str, *, preventive: bool = False) -> proof.Proof:
    action = next((a for a in (proof.action_of(e) for e in batch) if a), None)
    held = statements.read(output_dir)
    items = held.get("statements") or statements.refresh(output_dir)
    return proof.prove(output_dir, action, patch, statements=items, last_results=held.get("results") or {},
                       runner_factory=RUNNER_FACTORY, preventive=preventive)


def _commit(output_dir: str, patch: str, message: str) -> tuple[str | None, str]:
    commit, said = guard.commit_patch(output_dir, patch, message)
    return commit, ("" if commit else f"the proven fix was not applied: {said}")


async def _apply(db, project_id: Any, output_dir: str, batch: list[dict[str, Any]], patch: str,
                 proven: proof.Proof, *, why: str, before: str | None, touched: dict[str, str | None],
                 from_app: str | None = None, signatures: list[str] | None = None) -> Outcome:
    """`touched`: the patch's files as they were when the proof began; any change since, and nothing is written."""
    from services.run_registry import work_in_flight

    from services.learning import events

    out = Outcome(files=proof.files_of(patch), proof=proven.as_dict(), from_app=from_app)
    kept = events.kept_by_hand(output_dir)
    if kept:
        # The one place a fix is written: every route to it (a heal, a fix from another app, a learned fix) stops here.
        out.why = f"{kept}; the error stays open"
        return out
    if (work_in_flight(output_dir, ignore_lock=True) or proof.head(output_dir) != before
            or guard.fingerprint(output_dir, touched) != touched):
        out.why = "the app changed while the fix was being proven, so it was not applied; the error stays open"
        return out
    label = ("a fix proven in another app" if from_app else f"{len(batch)} error(s)") if batch else \
        "a fix proven in other apps, before the error happens here"
    commit, said = _commit(output_dir, patch, f"smith(self-heal {label}, proven on a copy): {', '.join(out.files[:3])}")
    if not commit or commit == before:
        out.why = said or "the fix was proven but could not be committed"
        return out
    sigs = signatures or [signature_of(e) for e in batch]
    for sig in set(sigs):
        fixes.keep(output_dir, sig, patch, project_id=project_id, why=why, files=out.files, commit=commit)
    w = await watch.start(db, project_id=project_id, output_dir=output_dir, commit=commit, previous_commit=before,
                          signatures=sigs, files=out.files, exception_ids=[str(e["id"]) for e in batch],
                          proof=out.proof)
    out.applied, out.commit, out.watch_id, out.why = True, commit, str(w.id), proven.why
    return out


async def try_similar(db, project_id: Any, output_dir: str, batch: list[dict[str, Any]], *,
                      org_id: Any = None) -> Outcome | None:
    """A fix proven in another app for the same error, tried here before Smith is asked."""
    from services.learning import events

    if events.paused() or events.kept_by_hand(output_dir):
        # Even its checks (applying the fix "check only") write into the app's history.
        return None
    before = proof.head(output_dir)
    for sig in dict.fromkeys(signature_of(e) for e in batch):
        for fix in await fixes.similar(db, sig, exclude_project=project_id, org_id=org_id):
            ok, _said = proof.apply_patch(output_dir, fix["patch"], check_only=True)
            if not ok or not guard.can_commit(output_dir, fix["patch"])[0]:
                continue
            touched = guard.fingerprint(output_dir, proof.files_of(fix["patch"]))
            proven = _prove(output_dir, batch, fix["patch"])
            if proven.passed:
                return await _apply(db, project_id, output_dir, batch, fix["patch"], proven,
                                    why=fix["why"] or "the fix that worked in another app", before=before,
                                    touched=touched, from_app=fix["app"])
    return None


async def prove_and_apply(db, project_id: Any, output_dir: str, batch: list[dict[str, Any]],
                          kept: guard.Guard, *, why: str) -> Outcome:
    """Smith's edits: off the live app, proven on a copy, then applied and watched.

    `kept` recorded what the heal wrote. Those files are put back as they were
    before its first write, then the fix (what Smith's turn wrote) is proven.
    If anything else in the app changed while the heal ran, nothing is applied:
    those files are left as they are, and so is any of the heal's own files that
    someone changed after it wrote it.
    """
    before = proof.head(output_dir)
    mine = kept.changed()
    smiths = [r for r in kept.written("smith") if r in mine]
    big = kept.unrestorable(mine)
    try:
        patch = "" if (big or not smiths) else kept.patch(smiths)
    except guard.GuardError as exc:
        patch, big = "", [str(exc)]
    left = kept.restore([r for r in mine if r not in big]) if mine else []
    kept.settle()
    held = kept.others + kept.later + left
    if kept.unrecorded:
        return Outcome(files=smiths, why="a write of the heal's could not be recorded, so nothing was applied: what "
                                         "it recorded was put back, and anything else left as it is")
    if held:
        return Outcome(files=smiths, why="the app changed while the heal ran, so nothing was applied: " + "; ".join(
            f"{r} was {kept.left_why.get(r, 'left as it is')}" for r in held[:3]))
    if big:
        return Outcome(files=smiths, why=f"the fix changed a file too big to be taken back, so it was not proven "
                                         f"and is left as Smith made it: {', '.join(big[:3])}")
    if not patch:
        return Outcome(why="no fix produced")
    ok, said = guard.can_commit(output_dir, patch)
    if not ok:
        return Outcome(files=proof.files_of(patch), why=said)
    touched = guard.fingerprint(output_dir, proof.files_of(patch))
    proven = _prove(output_dir, batch, patch)
    if not proven.passed:
        return Outcome(files=proof.files_of(patch), proof=proven.as_dict(), why=proven.why)
    return await _apply(db, project_id, output_dir, batch, patch, proven, why=why, before=before, touched=touched)


def put_back(kept: guard.Guard) -> list[str]:
    """Smith's turn ended without a fix to prove (it asked, or it failed): what the heal wrote is put back,
    and nothing else. Returns the files left, with the reasons in `kept.left_why`."""
    if kept.settled:
        return []
    mine = kept.changed()
    left = kept.restore(mine) if mine else []
    kept.settle()
    return left + kept.others + kept.later


APPLIED = ".forge/learning/heals-applied.json"


def _applied(output_dir: str | Path) -> dict[str, Any]:
    import json

    try:
        return json.loads((Path(output_dir) / APPLIED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note_applied(output_dir: str | Path, signature: str, said_: str) -> None:
    import json
    from datetime import datetime, timezone

    seen = _applied(output_dir)
    seen[signature] = {"at": datetime.now(timezone.utc).isoformat(), "said": said_[:300]}
    path = Path(output_dir) / APPLIED
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(seen, indent=1), encoding="utf-8")


async def apply_learned(db, project_id: Any, output_dir: str, *, tell: Any = None) -> list[Outcome]:
    """Fixes kept in other apps, brought to this one before it hits the error.

    Only what `fixes.draft_heals` made: changes to files every app has the same,
    kept after the watch in two or more apps. Each one must apply cleanly here,
    compile, and break nothing that worked, on a copy first; then it is applied
    and watched like any other heal. Each is tried once per app.
    """
    from services.learning import events

    done: list[Outcome] = []
    if events.kept_by_hand(output_dir):
        # Not tried, and not noted in the app either.
        return done
    seen = _applied(output_dir)
    for h in fixes.heals(with_patch=True):
        sig, patch = h.get("signature"), h.get("patch") or ""
        if not sig or not patch or sig in seen:
            continue
        ok, said_ = proof.apply_patch(output_dir, patch, check_only=True)
        if not ok:
            # Already in this app, or this app's files differ: nothing to bring.
            _note_applied(output_dir, sig, f"not tried: {said_}")
            continue
        ok, said_ = guard.can_commit(output_dir, patch)
        if not ok:
            _note_applied(output_dir, sig, f"not tried: {said_}")
            continue
        before = proof.head(output_dir)
        touched = guard.fingerprint(output_dir, proof.files_of(patch))
        proven = _prove(output_dir, [], patch, preventive=True)
        if not proven.passed:
            _note_applied(output_dir, sig, f"not applied: {proven.why}")
            done.append(Outcome(files=proof.files_of(patch), proof=proven.as_dict(), why=proven.why))
            continue
        out = await _apply(db, project_id, output_dir, [], patch, proven, why=h.get("why") or "",
                           before=before, touched=touched, from_app="other apps", signatures=[sig])
        _note_applied(output_dir, sig, "applied" if out.applied else f"not applied: {out.why}")
        if out.applied:
            text = (f"I brought in a fix before this app hit the error it prevents. {h.get('why') or ''}".strip()
                    + f" It was kept in {h.get('apps') or 2} other apps, and on a copy of this one it "
                    f"{proven.why}. It is live now and watched for {watch.HOURS} hours; undo it here if you want it out.")
            await (tell or watch._tell)(project_id, text, {
                "self_heal": True, "status": "resolved", "commit": out.commit, "edited_paths": out.files,
                "summary": text, "error_message": "", "proof": {"passed": True, "why": proven.why},
                "watch": {"id": out.watch_id, "hours": watch.HOURS, "sessions": watch.SESSIONS, "status": "watching",
                          "from_another_app": True, "undo": True}})
        done.append(out)
    return done


async def apply_learned_everywhere(db, *, now: Any = None) -> dict[str, int]:
    """The nightly pass: each recent app, when nothing else is writing it."""
    from services.learning import applock
    from services.learning.silent import recent_apps
    from services.run_registry import work_in_flight

    from services.flag_profile import is_on
    from services.learning import events

    total = {"apps": 0, "applied": 0}
    # No route writes a fix into an app while self-heal is off, or while learning is paused.
    if not is_on("FORGE_SELF_HEAL") or events.paused() or not fixes.heals():
        return total
    for project_id, output_dir in await recent_apps(db, now=now):
        if work_in_flight(output_dir) or events.kept_by_hand(output_dir):
            continue
        try:
            async with applock.hold(output_dir, "learned heal", wait_s=0):
                outs = await apply_learned(db, project_id, output_dir)
        except applock.Busy:
            continue
        except Exception:  # noqa: BLE001
            logger.warning("[learning] learned heals failed for %s", output_dir, exc_info=True)
            continue
        total["apps"] += 1
        total["applied"] += sum(1 for o in outs if o.applied)
    return total


def said(outcome: Outcome) -> str:
    """For the owner, under Smith's own account."""
    if outcome.applied:
        # Never which app: it may be another organisation's.
        where = " It is the fix that worked for the same error in another app." if outcome.from_app else ""
        return (f"Proven on a copy first: {outcome.why}.{where} It is live now and watched for "
                f"{watch.HOURS} hours; if the error comes back it is undone on its own.")
    return f"Not applied: {outcome.why}."
