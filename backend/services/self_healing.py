"""Self-healing orchestrator — invokes Smith on a captured runtime
exception, applies the direct edits he makes, updates the exception's
status, and persists the whole turn as a system-authored assistant
message so the user sees the outcome in chat on the next load.

Not to be confused with :mod:`services.self_heal`, which regenerates
deterministically-derivable missing artifacts at gen-time. This module
is the RUNTIME-ERROR loop that ladders on Smith + the file tools we
just added.

The design ladders on top of the tools built earlier in this session:

* :func:`services.smith4.platform.smith_result` — Smith v4's loop, with the
  crash as the ask and the build's seams as its writes.
* :func:`services.post_generate_fixes.apply_post_generate_fixes` —
  runs the guard suite over Smith's writes before commit.
* :func:`services.fix_applier._commit` — one commit per heal so the
  user can revert easily.

Rate limits:

ONE HEAL AT A TIME PER APPLICATION, OF EVERYTHING OPEN. Every new error used
to start its own Smith turn at once — five at a time, three tries each, blind
to each other and to the checks already fixing the same app. A checks run on
Refund And Chargeback broke 25 processes and the heals that followed cost $92
of Opus in an hour (pah7lhfz, 2026-10-21). Now:

* A heal waits while a build, a check or a Smith turn is working on the app;
  that work owns its own faults, and the errors it shook loose are still open
  when it ends.
* One heal turn takes every open error of the app (up to ``_MAX_BATCH``), so
  errors with one cause are fixed once. An error arriving while it runs is
  taken by its next round.
* At most ``_MAX_HEAL_TURNS_PER_HOUR`` heal turns an hour per app, and
  ``_MAX_ATTEMPTS_PER_EXCEPTION`` tries per error before it is
  ``unresolvable``.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from database import async_session
from models.project import Conversation, MessageRole, MessageType, Project
from models.runtime_exception import (
    RuntimeException,
    RuntimeExceptionStatus,
)


logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Limits (in-process; one backend process serves an app's heals)
# --------------------------------------------------------------------------- #

_MAX_ATTEMPTS_PER_EXCEPTION = 3
#: Errors one heal turn takes; the rest wait for its next round.
_MAX_BATCH = 8
#: Rounds one heal runs before it lets go: errors that arrive while a round
#: works are taken by the next.
_ROUNDS = 3
_MAX_HEAL_TURNS_PER_HOUR = 6
#: How often a waiting heal looks whether the app is still busy, and how long
#: it waits before leaving the errors open for the next one.
_BUSY_POLL_S = 30.0
_BUSY_GIVE_UP_S = 3 * 3600.0

_healing: set[uuid.UUID] = set()
_heal_turns: dict[uuid.UUID, list[float]] = defaultdict(list)


def _turns_left(project_id: uuid.UUID) -> int:
    import time
    now = time.time()
    recent = [t for t in _heal_turns[project_id] if now - t < 3600]
    _heal_turns[project_id] = recent
    return _MAX_HEAL_TURNS_PER_HOUR - len(recent)


# --------------------------------------------------------------------------- #
# Public entrypoint
# --------------------------------------------------------------------------- #

async def invoke_smith_on_exception(
    project_id: uuid.UUID, exc_id: uuid.UUID,
) -> dict:
    """Heal the application this new error belongs to.

    Never raises — a failure inside the heal loop is caught and surfaced as
    ``{"status": "error", "reason": …}`` so the caller (a FastAPI
    BackgroundTasks callable) can't crash the request. A heal of the same
    app already running takes this error in its next round."""
    if project_id in _healing:
        return {"status": "queued", "reason": "a heal of this application is running and takes it next"}
    _healing.add(project_id)
    try:
        return await _heal_application(project_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[self-heal] heal crashed project=%s exc=%s", project_id, exc_id)
        return {"status": "error", "reason": str(exc)[:400]}
    finally:
        _healing.discard(project_id)


async def _heal_application(project_id: uuid.UUID) -> dict:
    out: dict = {"status": "skipped", "reason": "nothing open"}
    from services.learning import events as _learning
    if _learning.paused():
        # Learning is paused on this host (`learning.events.PAUSED`): no heal writes to any app; errors stay open.
        return {"status": "deferred", "reason": "learning is paused; the app's errors stay open"}
    for _ in range(_ROUNDS):
        output_dir = await _output_dir_of(project_id)
        if not output_dir:
            return {"status": "skipped", "reason": "project missing or no output_dir"}
        kept = _learning.kept_by_hand(output_dir)
        if kept:
            # Before Smith is asked: no turn of the heal writes into an app kept by hand. Its errors stay open, saying why.
            await _say_kept_by_hand(project_id, kept)
            return {"status": "deferred", "reason": f"{kept}; the app's errors stay open"}
        if not await _wait_until_idle(output_dir):
            return {"status": "deferred", "reason": "the application stayed busy; its errors stay open"}
        if _turns_left(project_id) <= 0:
            return {"status": "rate_limited", "reason": f"{_MAX_HEAL_TURNS_PER_HOUR} heal turns in the last hour"}
        # A HEAL IS APPLIED ONLY ONCE PROVEN ON A COPY (`learning.proof`). With no room for that copy, Smith is not
        # asked: a fix that could not be proven would be put back, and the turn spent for nothing.
        from services.learning import proof as _proof
        no_room = await asyncio.to_thread(_proof.no_room, output_dir)
        if no_room:
            return {"status": "deferred", "reason": f"{no_room}; the app's errors stay open"}
        batch = await _claim_open_errors(project_id)
        if not batch:
            break
        import time
        _heal_turns[project_id].append(time.time())
        # ONE WRITER PER APP: the heal holds the app while it fixes, proves and applies.
        from services.learning import applock
        try:
            async with applock.hold(output_dir, "self-heal"):
                out = await _heal_batch(project_id, output_dir, batch)
        except applock.Busy as exc:
            for b in batch:
                await _mark_exception(b["id"], status=RuntimeExceptionStatus.open, summary=str(exc)[:2000])
            return {"status": "deferred", "reason": str(exc)}
    return out


async def _say_kept_by_hand(project_id: uuid.UUID, kept: str) -> None:
    """The app's open errors keep their status and say why no heal takes them."""
    said = f"Not repaired: {kept}. Fix it by hand."
    async with async_session() as db:
        rows = (await db.execute(select(RuntimeException).where(
            RuntimeException.project_id == project_id,
            RuntimeException.status == RuntimeExceptionStatus.open,
        ))).scalars().all()
        for row in rows:
            row.resolution_summary = said
        await db.commit()


async def _output_dir_of(project_id: uuid.UUID) -> str | None:
    async with async_session() as db:
        project = await db.get(Project, project_id)
        return project.output_dir if project is not None and project.output_dir else None


async def _org_of(project_id: uuid.UUID) -> str:
    async with async_session() as db:
        project = await db.get(Project, project_id)
        return str(project.org_id or "") if project is not None else ""


async def _wait_until_idle(output_dir: str) -> bool:
    """True once no build, check or Smith turn is working on the app."""
    from services.run_registry import work_in_flight
    waited = 0.0
    while work_in_flight(output_dir):
        if waited >= _BUSY_GIVE_UP_S:
            return False
        await asyncio.sleep(_BUSY_POLL_S)
        waited += _BUSY_POLL_S
    return True


async def _claim_open_errors(project_id: uuid.UUID) -> list[dict]:
    """The app's open errors this heal takes, most frequent first, each
    counted as tried; one tried out is marked `unresolvable` instead."""
    async with async_session() as db:
        rows = (await db.execute(
            select(RuntimeException).where(
                RuntimeException.project_id == project_id,
                RuntimeException.status == RuntimeExceptionStatus.open,
            ).order_by(RuntimeException.occurrence_count.desc(), RuntimeException.last_seen_at.desc())
        )).scalars().all()
        batch: list[dict] = []
        for row in rows:
            if (row.heal_attempts or 0) >= _MAX_ATTEMPTS_PER_EXCEPTION:
                row.status = RuntimeExceptionStatus.unresolvable
                row.resolution_summary = (
                    f"Gave up after {row.heal_attempts} attempts — Smith could "
                    "not reproduce or repair this crash. Ask a human."
                )
                continue
            if len(batch) >= _MAX_BATCH:
                continue
            row.status = RuntimeExceptionStatus.in_progress
            row.heal_attempts = (row.heal_attempts or 0) + 1
            batch.append(row)
        await db.commit()
        for row in batch:
            await db.refresh(row)
        return [_snapshot(row) for row in batch]


# --------------------------------------------------------------------------- #
# The heal turn
# --------------------------------------------------------------------------- #

async def _heal_batch(project_id: uuid.UUID, output_dir: str, batch: list[dict]) -> dict:
    snapshot, others = batch[0], batch[1:]
    exc_ids = [b["id"] for b in batch]
    proj_id = project_id
    prompt = _synthesize_batch_prompt(batch)
    logger.info("[self-heal] invoking Smith project=%s errors=%d attempt=%d",
                proj_id, len(batch), snapshot["heal_attempts"])

    # SH-1: publish an in-progress message BEFORE Smith runs so the user sees
    # "🔧 fixing…" the moment the heal starts, not 30-90s later when Smith
    # commits. On completion the SAME conv row is UPDATED (not appended) so
    # the chat panel replaces the progress card with the final result card.
    in_progress_conv_id = await _persist_self_heal_progress(proj_id, snapshot, others)

    # A FIX PROVEN IN ANOTHER APP FOR THE SAME ERROR comes first: tried on a copy,
    # applied if it passes, and Smith is not asked (`learning.heal.try_similar`).
    from services.learning import heal as _heal
    try:
        async with async_session() as db:
            borrowed = await _heal.try_similar(db, proj_id, output_dir, batch, org_id=await _org_of(proj_id) or None)
            await db.commit()
    except Exception:  # noqa: BLE001 — Smith is asked as before
        logger.warning("[self-heal] could not try a fix from another app", exc_info=True)
        borrowed = None
    if borrowed is not None and borrowed.applied:
        return await _finish_heal(proj_id, output_dir, batch, in_progress_conv_id, borrowed,
                                  {"answer": "The same error was fixed in another app; that fix was proven here "
                                             "on a copy and applied.", "edited_paths": borrowed.files})

    # WHAT THE HEAL WRITES IS RECORDED AS IT WRITES IT (`learning.guard`): only
    # those files are ever put back, removed or committed, so a file nobody has
    # committed, or one someone else changes meanwhile, is never lost to a heal.
    # What a stopped heal left is put back first, by its record.
    from services.learning import guard as _guard
    try:
        _guard.recover(output_dir)
        kept = await asyncio.to_thread(_guard.Guard.take, output_dir)
    except Exception as exc:  # noqa: BLE001 — Smith is not asked without a way back
        logger.exception("[self-heal] could not keep a copy of the app before the heal")
        for exc_id in exc_ids:
            await _mark_exception(exc_id, status=RuntimeExceptionStatus.open,
                                  summary=f"Not healed: the app could not be copied first ({exc!r}).")
        return {"status": "error", "reason": f"no copy of the app before the heal: {exc}"[:400]}
    try:
        return await _heal_turn(proj_id, output_dir, batch, exc_ids, prompt, snapshot, in_progress_conv_id, kept)
    finally:
        try:
            _heal.put_back(kept)  # nothing once the proof has put the turn's changes back
            kept.close()
        except Exception:  # noqa: BLE001 — kept for `recover` on the next start
            logger.exception("[self-heal] could not put the app back; its copy is kept for the next start")
            kept.close(keep=True)


async def _heal_turn(proj_id: uuid.UUID, output_dir: str, batch: list[dict], exc_ids: list, prompt: str,
                     snapshot: dict, in_progress_conv_id: Any, kept: Any) -> dict:
    from services.learning import heal as _heal
    from services.smith4.platform import smith_result as _smith_turn
    try:
        # The crash is the ask. The loop reads the page or workflow the
        # incident names itself (`grep`, `read_page_code`) and writes through
        # the build's seams; nothing is pre-loaded for it. It is not asked to
        # commit — the commit below stages exactly what it touched.
        anchor_block = _load_anchor_files(snapshot, output_dir)
        prompt_with_anchors = f"{prompt}\n\n{anchor_block}" if anchor_block else prompt
        # THE HEAL IS THE APPLICATION'S ORGANISATION'S TO PAY FOR, stamped on
        # every call it makes; nobody asked for it in person.
        from services.build_usage import acting
        with acting(org=await _org_of(proj_id)):
            from services.blueprint.run_ledger import with_ledger
            with kept.recording("smith"):  # what the turn writes is recorded as it writes it
                smith_result = await asyncio.to_thread(
                    with_ledger, output_dir, "heal", _smith_turn, str(proj_id), output_dir, prompt_with_anchors,
                    commit=False, unattended=True,
                )
    except Exception as exc:  # noqa: BLE001
        logger.exception("[self-heal] Smith crashed")
        for exc_id in exc_ids:
            await _mark_exception(
                exc_id, status=RuntimeExceptionStatus.open,
                summary=f"Smith crashed during heal: {exc!r}",
            )
        return {"status": "error", "reason": str(exc)[:400]}

    answer = smith_result.get("answer")
    diagnosis = smith_result.get("diagnosis")

    # PROVEN ON A COPY, THEN APPLIED AT ONCE (`learning.heal`). Smith's edits
    # come off the live app as a patch; the patch must make the failing action
    # fail-then-pass on a copy, compile, and break no statement that held; then
    # it is committed (only what the heal touched, register SX-3) and watched.
    outcome = _heal.Outcome(why="no fix produced")
    if not smith_result.get("question"):
        try:
            if kept.written("smith"):
                from services.post_generate_fixes import apply_post_generate_fixes
                with kept.recording("pass"):  # only what the pass writes itself is the heal's
                    apply_post_generate_fixes(output_dir)
            async with async_session() as db:
                outcome = await _heal.prove_and_apply(
                    db, proj_id, output_dir, batch, kept,
                    why=str(answer or (diagnosis or {}).get("explanation") or ""))
                await db.commit()
            logger.info("[self-heal] proof=%s applied=%s commit=%s", outcome.proof.get("passed"),
                        outcome.applied, outcome.commit)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[self-heal] proof or apply failed")
            outcome = _heal.Outcome(why=f"the proof could not run: {exc}")
    else:
        # Smith asked instead of finishing: what it changed is unproven, so it does not stay live.
        _heal.put_back(kept)
    return await _finish_heal(proj_id, output_dir, batch, in_progress_conv_id, outcome, smith_result)


async def _finish_heal(proj_id: uuid.UUID, output_dir: str, batch: list[dict], in_progress_conv_id: Any,
                       outcome: Any, smith_result: dict) -> dict:
    """Tell the owner, mark the errors, and record what was learned."""
    from services.learning import heal as _heal

    snapshot, others = batch[0], batch[1:]
    exc_ids = [b["id"] for b in batch]
    answer = smith_result.get("answer")
    diagnosis = smith_result.get("diagnosis")
    resolution_commit = outcome.commit
    edited_paths = outcome.files if outcome.applied else (smith_result.get("edited_paths") or [])
    told = dict(smith_result)
    if outcome.proof:
        told["proof"] = {k: outcome.proof.get(k) for k in ("passed", "why", "reproduced", "fixed", "compiles") if k in outcome.proof}
    if outcome.applied:
        from services.learning.watch import HOURS, SESSIONS
        told["watch"] = {"id": outcome.watch_id, "hours": HOURS, "sessions": SESSIONS, "status": "watching",
                         "from_another_app": bool(outcome.from_app), "undo": True}
    if edited_paths and not smith_result.get("question"):
        told["answer"] = (str(answer or (diagnosis or {}).get("explanation") or "").strip() + "\n\n"
                          + _heal.said(outcome)).strip()
        told["untried"] = False
        if not outcome.applied:
            told["edited_paths"] = []
    chat_message = _format_chat_message(snapshot, told, resolution_commit, others=others)
    conv_id = await _persist_self_heal_message(
        proj_id, chat_message, snapshot, edited_paths if outcome.applied else [], resolution_commit,
        smith_result=told,
        existing_conv_id=in_progress_conv_id,
        others=others,
    )

    # Resolved only when the fix was proven on a copy and is live; a fix that
    # was not proven was not applied, and its errors stay open.
    resolved = bool(outcome.applied)
    from services.learning.adapters import from_self_heal
    for exc_id in exc_ids:
        from_self_heal(output_dir, exception_id=exc_id, project_id=proj_id,
                       outcome="accepted" if resolved else ("asked" if smith_result.get("question") else "failed"),
                       edited_paths=edited_paths, attempt=snapshot.get("heal_attempts"),
                       why=str(outcome.why or answer or (diagnosis or {}).get("explanation") or "")[:400])
    for exc_id in exc_ids:
        if resolved:
            await _mark_exception(
                exc_id,
                status=RuntimeExceptionStatus.resolved,
                summary=(told.get("answer") or "Smith applied a fix.")[:2000],
                commit=resolution_commit,
                conversation_id=conv_id,
            )
        else:
            await _mark_exception(
                exc_id,
                status=RuntimeExceptionStatus.open,
                summary=(
                    (smith_result.get("question") or told.get("answer")
                     or (diagnosis or {}).get("explanation") or outcome.why or "no fix produced")
                )[:2000],
                conversation_id=conv_id,
            )
    if resolved:
        return {"status": "resolved", "commit": resolution_commit,
                "attempts": snapshot["heal_attempts"], "files": edited_paths, "errors": len(batch)}
    return {"status": "attempted", "attempts": snapshot["heal_attempts"],
            "reason": outcome.why or "no edits landed", "errors": len(batch)}


# --------------------------------------------------------------------------- #
# Prompt synthesis
# --------------------------------------------------------------------------- #

def _load_anchor_files(exc: dict, output_dir: str) -> str:
    """Pre-load the files Smith would otherwise have to hunt for.

    Runtime errors carry structured locators (``workflow_id``,
    ``node_id``, ``page_route``) — resolve those to actual file
    contents and inline a summary + the top ~120 lines of each so Smith
    can act on turn 1 instead of asking the user "which screen?" — that
    generic response is exactly what killed the prior heal attempt.

    Silent on any failure — a missing file just shortens the anchor
    block, never crashes the heal loop."""
    import json as _json
    import os

    out_lines: list[str] = ["── ANCHOR FILES (pre-loaded for you) ──"]
    loaded_any = False

    # Workflow anchor — for kind=workflow, load the definition JSON.
    # Two locator paths, tried in order:
    #   1. `workflow_id` on the payload → filename match.
    #   2. `node_id` only (common when the runtime ctx didn't carry a
    #      workflow id) → scan every workflow JSON for a node with that
    #      id and preload the first match. Without this, Smith gets no
    #      anchor for the "No values to set" class and burns his cap
    #      enumerating workflows manually.
    wf_id = exc.get("workflow_id")
    node_id = exc.get("node_id")
    wf_dir = os.path.join(output_dir, "workflows")
    wf_path = None
    if wf_id and os.path.isdir(wf_dir):
        wanted = str(wf_id).lower()
        for fn in os.listdir(wf_dir):
            if fn.lower().endswith(".json") and wanted in fn.lower().replace("_", "").replace("-", ""):
                wf_path = os.path.join(wf_dir, fn)
                break
        if not wf_path:
            candidate = os.path.join(wf_dir, f"{wf_id}.json")
            if os.path.exists(candidate):
                wf_path = candidate
    if wf_path is None and node_id and os.path.isdir(wf_dir):
        # Search every workflow file for a node with the given id.
        wanted_node = str(node_id)
        for fn in sorted(os.listdir(wf_dir)):
            if not fn.lower().endswith(".json"):
                continue
            fp = os.path.join(wf_dir, fn)
            try:
                data = _json.loads(open(fp, "r", encoding="utf-8").read())
            except Exception:  # noqa: BLE001
                continue
            nodes = data.get("nodes") or data.get("steps") or []
            if not isinstance(nodes, list):
                continue
            for n in nodes:
                if isinstance(n, dict) and (n.get("id") == wanted_node
                                             or (n.get("data") or {}).get("id") == wanted_node):
                    wf_path = fp
                    break
            if wf_path:
                break
    if wf_path and os.path.exists(wf_path):
        try:
            text = open(wf_path, "r", encoding="utf-8").read()
            if len(text) > 8000:
                text = text[:8000] + "\n… [truncated]"
            hint = f" (matched via node_id={node_id!r})" if not wf_id and node_id else ""
            out_lines.extend([
                "", f"### workflow: {os.path.relpath(wf_path, output_dir)}{hint}", "```json", text, "```",
            ])
            loaded_any = True
        except Exception:  # noqa: BLE001
            pass

    # Page anchor — for a page-route locator, load the page schema.
    route = exc.get("page_route")
    if route:
        # Strip dynamic-segment values so a route like /appointments/abc-123
        # resolves to the schemas that live under /appointments (list) or
        # /appointments/[id] (detail).
        cleaned = str(route).strip("/").split("?")[0]
        schemas_dir = os.path.join(output_dir, "src", "schemas")
        tried: list[str] = []
        for candidate in (cleaned, cleaned + "/[id]", cleaned.rsplit("/", 1)[0]):
            if not candidate:
                continue
            p = os.path.join(schemas_dir, f"{candidate}.json")
            tried.append(p)
            if os.path.exists(p):
                try:
                    text = open(p, "r", encoding="utf-8").read()
                    if len(text) > 6000:
                        text = text[:6000] + "\n… [truncated]"
                    out_lines.extend([
                        "", f"### page schema: {os.path.relpath(p, output_dir)}", "```json", text, "```",
                    ])
                    loaded_any = True
                    break
                except Exception:  # noqa: BLE001
                    pass

    # Registry summary — always useful (entity names + relations shape).
    reg_path = os.path.join(output_dir, "registry.json")
    if os.path.exists(reg_path):
        try:
            reg = _json.loads(open(reg_path, "r", encoding="utf-8").read())
            ents = reg.get("entities") or {}
            ent_names = sorted(ents.keys()) if isinstance(ents, dict) else []
            wfs = reg.get("workflows") or {}
            wf_names = sorted(wfs.keys()) if isinstance(wfs, dict) else []
            out_lines.extend([
                "", "### registry summary",
                f"entities ({len(ent_names)}): {', '.join(ent_names[:20])}",
                f"workflows ({len(wf_names)}): {', '.join(wf_names[:15])}",
            ])
            loaded_any = True
        except Exception:  # noqa: BLE001
            pass

    if not loaded_any:
        # No locators in the payload — but Smith still has enumeration
        # tools. Explicitly hand him the recipe so he doesn't fall back
        # to `ask_user`. Runtime crashes are the ONE class where "ask
        # the user which screen" is never the right move — the crash IS
        # the ground truth and the app files are enumerable.
        return _no_anchor_directive(exc)
    out_lines.extend([
        "",
        "── END ANCHOR FILES ──",
        "",
        "The files above are already loaded — read them FIRST, don't hunt. "
        "Use `read_workflow` / `read_page` for the full content, `edit_file` "
        "to patch, and `verify_promise` to confirm. This is a RUNTIME CRASH — "
        "the file to fix is one of the anchors above. Do NOT call `ask_user`; "
        "if you truly can't localize, enumerate with `list_workflows` / "
        "`list_pages` and grep the message text.",
    ])
    return "\n".join(out_lines)


def _no_anchor_directive(exc: dict) -> str:
    """The fallback prompt when the exception payload had no locators
    (workflow_id / page_route / node_id all null). Hands Smith an
    explicit enumeration recipe so he can find the culprit himself
    instead of asking the user "which screen?" — the user did not
    trigger this loop, the crash did, and the answer is in the files."""
    msg = str(exc.get("message") or "").strip().replace('"', '\\"')[:200]
    kind = str(exc.get("kind") or "unhandled")
    lines = [
        "── ANCHOR FILES — no direct locators available ──",
        "",
        (
            "The exception payload didn't carry a workflow_id, node_id, "
            "or page_route. That is a REPORTER limitation, not a signal "
            "that the crash is unfixable. The failing artifact IS in the "
            "generated app on disk — you just have to find it."
        ),
        "",
        "STRICT PROCEDURE — do NOT call `ask_user` before finishing this:",
        "",
    ]
    if kind == "workflow":
        lines.extend([
            "  1. Call `list_workflows` to enumerate every workflow.",
            "  2. For each workflow returned, call `read_workflow(workflow_id)` "
            "     and scan the JSON for the failure signature (below).",
            "  3. The failure signature for this crash class is: `db_update` / "
            "     `db_insert` / `db_delete` steps whose `config.where.<field>` "
            "     or `config.values.<field>` binding resolves to empty at "
            "     runtime — usually `{{input.id}}` when the trigger step's "
            "     `config.inputs` doesn't declare an `id` input, or when no "
            "     page.action.input_map supplies it.",
            "  4. Once you find the culprit, `edit_file` to add the missing "
            "     trigger input (or replace the binding with a supplied one), "
            "     then `verify_promise` and `answer` with the workflow name "
            "     and what you changed.",
        ])
    else:
        lines.extend([
            "  1. Call `list_pages` to enumerate every page.",
            "  2. For each page returned, call `read_page(path)` and scan for "
            "     the failure signature in the crash message.",
            "  3. If the crash mentions a route, grep the returned pages for a "
            "     matching route pattern (e.g. `/assessment-days/[id]` when the "
            "     URL is `/assessmentDays/<uuid>` — the app uses kebab-case "
            "     routes so a camelCase URL will 404).",
            "  4. `edit_file` the offending route or nav_flow entry, then "
            "     `verify_promise` and `answer`.",
        ])
    lines.extend([
        "",
        f'The exact error is:  "{msg}"',
        "",
        "Grep for keywords from that message in the workflow / page JSON. "
        "The registry summary above tells you which entities exist so you "
        "can narrow the search. Every artifact you need is enumerable via "
        "a tool — enumerate first, edit second, ask NEVER on this class.",
        "",
        "── END ANCHOR FILES ──",
    ])
    return "\n".join(lines)


def _synthesize_smith_prompt(exc: dict) -> str:
    """Turn the exception row into a plain-language ask Smith can act on.

    Highlights the LOCATOR fields Smith needs to find the file — the
    workflow id + node id for workflow crashes, the page route for page
    crashes, the request url for API crashes. The literal error message
    is included verbatim so Smith can pattern-match on it (this is how
    he'd find e.g. the ``22P02 invalid uuid syntax for ""`` and know to
    inspect ``_buildWhere``)."""
    return "\n".join(["A runtime error just happened in the generated app. Fix it.", "",
                      *_error_facts(exc), *_HEAL_RULES])


def _synthesize_batch_prompt(excs: list[dict]) -> str:
    """One ask for every open error the heal takes. Errors that share a cause
    — one engine fault behind three processes — are fixed once."""
    if len(excs) == 1:
        return _synthesize_smith_prompt(excs[0])
    lines = [f"The generated app hit {len(excs)} different runtime errors. Fix them in this one turn.",
             "Several may share one cause: read them all first, look for what they have in common,",
             "and fix the cause once rather than each symptom."]
    for i, exc in enumerate(excs, 1):
        lines += ["", f"── Error {i} of {len(excs)} ──", *_error_facts(exc, stack_max=1500)]
    lines += _HEAL_RULES
    return "\n".join(lines)


_HEAL_RULES = [
    "",
    "This is a RUNTIME crash captured by the app itself — no user is",
    "asking you a question. Find the culprit and fix it.",
    "",
    "RULES for runtime-exception healing:",
    "  • Do NOT `ask_user` on this turn. The crash IS the ground truth;",
    "    there is nothing to clarify. Read instead: `grep` the message or",
    "    the frame's file, `read_page_code` the route, `read_section` the",
    "    workflow.",
    "  • Fix it through the seam that owns it: `write_page_code` for a",
    "    page's React, `write_section` for a workflow, rule or field,",
    "    `edit_workflow` / `add_field` where a verb fits. The compiler's",
    "    verdict comes back to you; a page that did not compile is a brief",
    "    to sharpen, not a reason to stop.",
    "  • End with `done` once the fix landed. `answer` only if nothing",
    "    needed changing, saying why.",
]


def _error_facts(exc: dict, *, stack_max: int = 4000) -> list[str]:
    """The error's own facts, the locators first, the message verbatim."""
    lines = [
        f"Kind:    {exc['kind']}",
        f"Message: {exc['message']}",
    ]
    if exc.get("source_file"):
        loc = exc["source_file"]
        if exc.get("source_line"):
            loc += f":{exc['source_line']}"
        lines.append(f"Where:   {loc}")
    if exc.get("workflow_id"):
        wf = exc["workflow_id"]
        if exc.get("node_id"):
            wf += f" (node: {exc['node_id']})"
        lines.append(f"Workflow: {wf}")
    if exc.get("page_route"):
        lines.append(f"Page:    {exc['page_route']}")
    if exc.get("request_url"):
        req = exc["request_url"]
        if exc.get("request_method"):
            req = f"{exc['request_method']} {req}"
        lines.append(f"Request: {req}")
    if exc.get("occurrence_count", 0) > 1:
        lines.append(f"Seen:    {exc['occurrence_count']} times")
    if exc.get("stack"):
        stack = str(exc["stack"])
        if len(stack) > stack_max:
            stack = stack[:stack_max] + "\n… [truncated]"
        lines.extend(["", "Stack:", stack])
    return lines


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _snapshot(row: RuntimeException) -> dict:
    """Copy the exception into a plain dict so we can drop the DB session."""
    return {
        "id": row.id, "project_id": row.project_id,
        "kind": row.kind.value if row.kind else None,
        "message": row.message, "stack": row.stack,
        "source_file": row.source_file, "source_line": row.source_line,
        "workflow_id": row.workflow_id, "node_id": row.node_id,
        "page_route": row.page_route,
        "request_url": row.request_url, "request_method": row.request_method,
        "occurrence_count": row.occurrence_count or 1,
        "heal_attempts": row.heal_attempts or 0,
    }


async def _mark_exception(
    exc_id: uuid.UUID, *,
    status: RuntimeExceptionStatus,
    summary: str | None = None,
    commit: str | None = None,
    conversation_id: uuid.UUID | None = None,
) -> None:
    async with async_session() as db:
        row = await db.get(RuntimeException, exc_id)
        if row is None:
            return
        row.status = status
        if status == RuntimeExceptionStatus.resolved:
            row.resolved_at = datetime.now(timezone.utc)
        if summary is not None:
            row.resolution_summary = summary
        if commit is not None:
            row.resolution_commit = commit
        if conversation_id is not None:
            row.smith_conversation_id = conversation_id
        await db.commit()


def _read_head_commit(output_dir: str) -> str | None:
    import subprocess
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=output_dir, text=True,
        ).strip()
        return out[:12] if out else None
    except Exception:  # noqa: BLE001
        return None


def _format_chat_message(
    exc: dict, smith_result: dict, commit: str | None, *, others: list[dict] | None = None,
) -> str:
    """The user-visible chat message this heal produces. Deliberately
    conversational — this is a system-authored assistant turn."""
    if others:
        exc = {**exc, "message": f"{exc['message']} (and {len(others)} more error(s))"}
    edited = smith_result.get("edited_paths") or []
    answer = smith_result.get("answer") or ""
    question = smith_result.get("question")

    if question:
        return (
            "🩹 **Self-heal — needs your input**\n\n"
            f"Detected a runtime error: `{exc['message'][:200]}`\n\n"
            f"Smith asks: {question}"
        )
    if edited and smith_result.get("untried"):
        files = "\n".join(f"  • `{p}`" for p in edited[:5])
        return (
            "🩹 **Self-heal — changed, not yet proven**\n\n"
            f"**Symptom:** `{exc['message'][:200]}`\n"
            f"**Files touched:**\n{files}\n\n"
            f"{answer}\n\n"
            "The error stays open until the app runs this again without it."
        )
    if edited:
        header = f"🩹 **Self-heal — resolved** (commit `{commit or 'HEAD'}`)"
        files = "\n".join(f"  • `{p}`" for p in edited[:5])
        if len(edited) > 5:
            files += f"\n  • …and {len(edited) - 5} more"
        summary = answer or (
            "Smith identified the offending file and applied a targeted "
            "edit. Verify pass returned kept:true."
        )
        return (
            f"{header}\n\n"
            f"**Symptom:** `{exc['message'][:200]}`\n"
            f"**Files touched:**\n{files}\n\n"
            f"{summary}\n\n"
            "_You can `git revert` this commit if the fix caused a "
            "regression._"
        )
    return (
        "🩹 **Self-heal — no fix produced**\n\n"
        f"Detected a runtime error: `{exc['message'][:200]}`\n\n"
        f"{answer or 'Smith could not localize the fix on this attempt. '}"
        "The exception is still open; if it happens again I'll try once "
        "more (up to 3 attempts total)."
    )


def _shared_self_heal_metadata(exc_snapshot: dict, others: list[dict] | None = None) -> dict:
    """Metadata every SelfHealCard render needs — error anchors + attempt info,
    and the other errors one heal took with it."""
    meta = {
        "intent": "SMITH_SELF_HEAL",
        "self_heal": True,
        "exception_id": str(exc_snapshot["id"]),
        "exception_kind": exc_snapshot.get("kind"),
        "error_message": (exc_snapshot.get("message") or "")[:400],
        "workflow_id": exc_snapshot.get("workflow_id"),
        "node_id": exc_snapshot.get("node_id"),
        "page_route": exc_snapshot.get("page_route"),
        "source_file": exc_snapshot.get("source_file"),
        "attempt": exc_snapshot.get("heal_attempts"),
        "max_attempts": _MAX_ATTEMPTS_PER_EXCEPTION,
    }
    if others:
        meta["others"] = [{"exception_id": str(o["id"]), "error_message": (o.get("message") or "")[:400],
                           "workflow_id": o.get("workflow_id"), "node_id": o.get("node_id"),
                           "page_route": o.get("page_route")} for o in others]
    return meta


async def _persist_self_heal_progress(
    project_id: uuid.UUID, exc_snapshot: dict, others: list[dict] | None = None,
) -> uuid.UUID | None:
    """SH-1: insert the ``status="in_progress"`` heal message BEFORE Smith
    runs so the chat panel shows "🔧 fixing…" instantly. Returns the conv
    id so the completion path can UPDATE the same row."""
    metadata = _shared_self_heal_metadata(exc_snapshot, others)
    metadata["status"] = "in_progress"
    text = (
        f"🔧 Self-heal started — attempting to fix runtime error in "
        f"`{exc_snapshot.get('node_id') or exc_snapshot.get('source_file') or 'the app'}`"
        + (f" and {len(others)} more…" if others else "…")
    )
    try:
        async with async_session() as db:
            conv = Conversation(
                project_id=project_id,
                role=MessageRole.assistant,
                content=text,
                message_type=MessageType.chat,
                metadata_=metadata,
            )
            db.add(conv)
            await db.commit()
            await db.refresh(conv)
        await _publish_self_heal_event(
            str(project_id), str(conv.id), text, metadata,
            conv.created_at.isoformat() if conv.created_at else None,
        )
        return conv.id
    except Exception:  # noqa: BLE001
        logger.exception("[self-heal] progress-message persist failed (non-fatal)")
        return None


async def _publish_self_heal_event(
    project_id: str, conv_id: str, text: str,
    metadata: dict, created_at: str | None,
) -> None:
    """Push to project event bus so open chat panels update live. Failures
    are never blocking — the DB row is authoritative."""
    try:
        from services.project_event_bus import publish
        await publish(project_id, {
            "type": "self_heal_message",
            "conversation_id": conv_id,
            "role": "assistant",
            "content": text,
            "message_type": "chat",
            "metadata": metadata,
            "created_at": created_at,
        })
    except Exception:  # noqa: BLE001
        logger.exception("[self-heal] bus publish failed — chat DB row still authoritative")


def _terminal_metadata(exc_snapshot: dict, edited_paths: list[str], commit: str | None,
                       smith_result: dict | None, others: list[dict] | None = None) -> dict:
    """What the finished heal's card is drawn from: its status, what changed,
    and Smith's own account."""
    metadata = _shared_self_heal_metadata(exc_snapshot, others)
    metadata.update({
        "edited_paths": edited_paths,
        "commit": commit,
    })
    # Terminal status: resolved / untried / asked / failed. Frontend uses this to
    # pick the SelfHealCard variant (icon, color, action buttons).
    if smith_result and smith_result.get("question"):
        metadata["status"] = "asked"
        metadata["question"] = smith_result["question"]
    elif edited_paths and (smith_result or {}).get("untried"):
        metadata["status"] = "untried"
    elif edited_paths:
        metadata["status"] = "resolved"
    else:
        metadata["status"] = "failed"
    # SMITH'S OWN ACCOUNT, for the card to show under what broke and where.
    summary = (smith_result or {}).get("answer") or ((smith_result or {}).get("diagnosis") or {}).get("explanation")
    if summary:
        metadata["summary"] = str(summary)[:1500]
    # The proof on a copy, and the watch a live fix is under (`learning.heal`).
    for key in ("proof", "watch"):
        if (smith_result or {}).get(key):
            metadata[key] = smith_result[key]
    return metadata


async def _persist_self_heal_message(
    project_id: uuid.UUID,
    text: str,
    exc_snapshot: dict,
    edited_paths: list[str],
    commit: str | None,
    *,
    smith_result: dict | None = None,
    existing_conv_id: uuid.UUID | None = None,
    others: list[dict] | None = None,
) -> uuid.UUID | None:
    """Persist the terminal heal message.

    When ``existing_conv_id`` is provided (SH-1: the in-progress row from
    ``_persist_self_heal_progress``), UPDATE that row in place so the
    frontend replaces the progress card instead of rendering two rows.
    Otherwise INSERT a fresh row (backwards-compatible path)."""
    metadata = _terminal_metadata(exc_snapshot, edited_paths, commit, smith_result, others)

    async with async_session() as db:
        conv = None
        if existing_conv_id is not None:
            conv = await db.get(Conversation, existing_conv_id)
        if conv is None:
            conv = Conversation(
                project_id=project_id,
                role=MessageRole.assistant,
                content=text,
                message_type=MessageType.chat,
                metadata_=metadata,
            )
            db.add(conv)
        else:
            conv.content = text
            conv.metadata_ = metadata
        await db.commit()
        await db.refresh(conv)

    await _publish_self_heal_event(
        str(project_id), str(conv.id), text, metadata,
        conv.created_at.isoformat() if conv.created_at else None,
    )
    return conv.id
