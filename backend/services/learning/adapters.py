"""Every signal Forge already writes, turned into a learning event.

Forge keeps its own accounts: the run ledger for builds and jobs, the incident
ledger and `runtime_exceptions` for running apps, the conversations for Smith,
the usage ledger for model calls, the Blueprint's versions for commits. None of
them change. Each gets one call here at the point it is written, so the stream
has the same story the accounts do, scrubbed and in one shape.

Every function is best-effort and returns nothing: `events.record` never raises,
and neither does anything here.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from services.learning import components, events, signatures

logger = logging.getLogger(__name__)

#: Job-ledger suffixes (run_ledger.ledger_kind): a ledger with none is a build.
_JOB_SUFFIXES = ("-smith-turn", "-publish", "-smith-fix", "-self-heal", "-drafts", "-check")


def _job_kind(run_id: str) -> str:
    for suffix in _JOB_SUFFIXES:
        if run_id.endswith(suffix):
            return suffix[1:]
    return "build"


def signature(*parts: Any) -> str:
    """A short, stable fingerprint of free text (`signatures.for_text`)."""
    return signatures.for_text(*parts)


# ── the run ledger ─────────────────────────────────────────────────────────


def from_run_event(output_dir: str | Path, run_id: str, obj: dict[str, Any]) -> None:
    """One line of a run or job ledger (`RunLedger._write`)."""
    try:
        _from_run_event(output_dir, run_id, obj)
    except Exception:  # noqa: BLE001
        logger.debug("[learning] run event not adapted", exc_info=True)


def _from_run_event(output_dir: str | Path, run_id: str, obj: dict[str, Any]) -> None:
    event = obj.get("event") or ""
    job = _job_kind(run_id)
    node = obj.get("node")
    component = components.of_node(node)
    base = {"run": run_id, "job": job}
    ms = obj.get("elapsedMs")

    if event == "run:start":
        if job == "build":
            events.pin_release(output_dir, run_id)
        events.record("build.run", output_dir=output_dir, outcome="open", ms=ms,
                      payload={**base, "phase": obj.get("phase") or ""})
    elif event == "node:done":
        events.record("build.node", output_dir=output_dir, node=node, component=component, outcome="ok",
                      ms=ms, payload={**base, "artifacts": obj.get("artifacts", 0)})
    elif event in ("observer:repair", "observer:unrepaired"):
        # One event per finding: a repair sent back for three reasons is three things to learn from.
        kind = "build.repair" if event == "observer:repair" else "build.unrepaired"
        reason = obj.get("reason") or ""
        found = signatures.findings(reason) or [("", reason)]
        for tag, text in found[:20]:
            how = f"{kind.split('.', 1)[1]}:{tag}" if tag else kind.split(".", 1)[1]
            events.record(kind, output_dir=output_dir, node=node, component=component,
                          outcome="repaired" if kind == "build.repair" else "failed", ms=ms,
                          signature=signatures.for_finding(node, tag, text) if tag
                          else signatures.for_build(node, how, text),
                          payload={**base, "subject": obj.get("subject"), "round": obj.get("round"),
                                   "of": obj.get("of"), "check": tag or None,
                                   "shape": signatures.shape_of(text),
                                   "reason": text, "findings": len(found)})
    elif event == "observer:verdict" and not obj.get("ok"):
        # The verdict says only pass or fail; the repair that follows carries what was found.
        critic = str(obj.get("critic") or "")
        events.record("review.finding", output_dir=output_dir, node=node, component=component,
                      outcome="corrected", ms=ms,
                      signature=signatures.for_build(node, "finding", critic) if len(critic) > 24 else None,
                      payload={**base, "subject": obj.get("subject"), "findings": obj.get("findings"),
                               "critic": critic})
    elif event == "page:look":
        events.record("page.look", output_dir=output_dir, node=node, component="design",
                      outcome="ok" if not obj.get("broken") else "failed", ms=ms,
                      payload={**base, "route": obj.get("route"), "attempt": obj.get("attempt"),
                               "score": obj.get("score"), "verdict": obj.get("verdict"),
                               "issues": obj.get("issues") or []})
    elif event in ("node:failed", "node:blocked", "node:stalled"):
        reason = obj.get("reason") or ""
        events.record("build.failed", output_dir=output_dir, node=node, component=component,
                      outcome="failed", ms=ms, signature=signatures.for_build(node, event, reason),
                      payload={**base, "how": event.split(":", 1)[1], "reason": reason,
                               "subject": obj.get("subject")})
    elif event in ("run:end", "run:crashed"):
        _stamp_later(output_dir, run_id, job)
        failed = list(obj.get("failed") or [])
        outcome = "failed" if event == "run:crashed" or failed else "ok"
        events.record("build.run", output_dir=output_dir, outcome=outcome, ms=ms,
                      signature=signatures.for_build("run", "crashed", obj.get("error")) if event == "run:crashed" else None,
                      payload={**base, "end": event, "completed": len(obj.get("completed") or []),
                               "failed": failed[:40], "blocked": list(obj.get("blocked") or [])[:40],
                               "error": obj.get("error")})


def _stamp_later(output_dir: str | Path, run_id: str, job: str) -> None:
    """Provenance for the run's files, off the thread that is ending the run."""
    import threading

    def work() -> None:
        try:
            from services.blueprint.run_ledger import read
            from services.learning import provenance

            provenance.stamp_run(output_dir, run_id, read(output_dir, run_id), job=job,
                                 release=events.pinned_release(output_dir))
        except Exception:  # noqa: BLE001
            logger.debug("[learning] provenance not stamped", exc_info=True)

    if _SYNC_STAMP:
        work()
    else:
        threading.Thread(target=work, daemon=True, name="learning-provenance").start()


#: Tests stamp on the calling thread so they can read the result at once.
_SYNC_STAMP = False


# ── running apps ───────────────────────────────────────────────────────────


def from_runtime_exception(row: Any, *, output_dir: str | Path | None = None, new: bool = True) -> None:
    """A `runtime_exceptions` row was created or seen again."""
    try:
        kind = getattr(getattr(row, "kind", None), "value", getattr(row, "kind", None))
        source = getattr(row, "source_file", None)
        message = getattr(row, "message", "") or ""
        wrote = None
        if output_dir and source:
            from services.learning import provenance

            wrote = provenance.of_file(output_dir, source)
        events.record(
            "runtime.error", output_dir=output_dir, project_id=getattr(row, "project_id", None),
            component=(wrote or {}).get("component") or (components.of_file(source) if source
                                                         else components.of_node(str(kind))),
            outcome="open", node=(wrote or {}).get("node") or getattr(row, "page_route", None) or source,
            release_id=(wrote or {}).get("release"),
            signature=signatures.for_runtime_error(kind, message, getattr(row, "stack", None)),
            payload={"exception": str(getattr(row, "id", "")), "dedup": getattr(row, "dedup_key", None),
                     "kind": kind, "message": message,
                     "source_file": source, "new": new, "route": getattr(row, "page_route", None),
                     "written_by": wrote,
                     "occurrences": getattr(row, "occurrence_count", 1)},
            evidence={"stack": getattr(row, "stack", None)} if getattr(row, "stack", None) else None,
        )
    except Exception:  # noqa: BLE001
        logger.debug("[learning] runtime exception not adapted", exc_info=True)


def from_incident(output_dir: str | Path, incident: dict[str, Any]) -> None:
    """A line of the incident ledger: the platform's own faults inside an app."""
    try:
        kind = incident.get("kind") or incident.get("type") or "incident"
        where = incident.get("where") or kind
        message = str(incident.get("message") or incident.get("error") or "")
        events.record(
            "runtime.silent" if incident.get("silent") else
            "runtime.slow" if kind == "slow" else "runtime.error", output_dir=output_dir,
            component=components.of_node(str(where)), outcome=str(incident.get("status") or "open")[:16],
            node=incident.get("route") or incident.get("workflow"),
            signature=signatures.for_runtime_error(where, message, incident.get("stack")),
            payload={"kind": where, "message": message, "route": incident.get("route"),
                     "workflow": incident.get("workflow"), "step": incident.get("step"),
                     "occurrences": incident.get("occurrences")},
            evidence={"stack": incident.get("stack")} if incident.get("stack") else None,
        )
    except Exception:  # noqa: BLE001
        logger.debug("[learning] incident not adapted", exc_info=True)


def from_self_heal(output_dir: str | Path | None, *, exception_id: Any, outcome: str,
                   edited_paths: list[str] | None = None, attempt: int | None = None,
                   why: str = "", project_id: Any = None) -> None:
    """Self-healing finished one attempt on a runtime error."""
    paths = list(edited_paths or [])
    events.record(
        "runtime.heal", output_dir=output_dir, project_id=project_id,
        component=components.of_file(paths[0]) if paths else None, outcome=outcome,
        payload={"exception": str(exception_id or ""), "attempt": attempt, "edited": paths[:40], "why": why},
    )


# ── Smith and the person ───────────────────────────────────────────────────


def from_smith_reply(output_dir: str | Path | None, *, project_id: Any, asked: str, meta: dict[str, Any] | None,
                     reply: str = "", person_id: Any = None) -> str | None:
    """Smith answered a person's message after the build. The person's words are
    kept (scrubbed) so the sorter can read what they wanted."""
    try:
        from services.learning.iteration_kinds import is_control, sort_iteration

        if is_control(asked):
            return None
        md = meta or {}
        paths = list(md.get("edited_paths") or [])
        status = str(md.get("status") or ("resolved" if paths or md.get("commit") else ""))
        outcome = {"resolved": "accepted", "asked": "asked", "needs_user": "asked", "failed": "failed",
                   "progress": "open", "in_progress": "open"}.get(status, "open")
        return events.record(
            "smith.turn", output_dir=output_dir, project_id=project_id, person_id=person_id,
            component=components.of_file(paths[0]) if paths else None, outcome=outcome,
            payload={"asked": asked, "kind": sort_iteration(asked), "status": status,
                     "intent": md.get("intent"), "edited": paths[:40],
                     "commit": md.get("commit") or md.get("commit_hash"), "reply": reply[:400]},
        )
    except Exception:  # noqa: BLE001
        logger.debug("[learning] smith reply not adapted", exc_info=True)
        return None


def from_complaint(output_dir: str | Path | None, *, project_id: Any, words: str) -> None:
    """The person's next message says the last change did not work."""
    events.record("smith.correction", output_dir=output_dir, project_id=project_id, outcome="corrected",
                  payload={"words": words})


def from_gate_answer(output_dir: str | Path | None, *, project_id: Any, question: str, answer: str,
                     section: str = "") -> None:
    """A person answered a requirements question at a gate."""
    events.record("gate.answer", output_dir=output_dir, project_id=project_id, component="requirements",
                  outcome="ok", payload={"question": question, "answer": answer, "section": section})


# ── the Blueprint and the model ────────────────────────────────────────────


def from_blueprint_commit(output_dir: str | Path, *, version: int, entry: dict[str, Any]) -> None:
    """A Blueprint version was written. The diff's sections say which components changed."""
    try:
        diff = entry.get("blueprintDiff") or []
        if isinstance(diff, dict):
            sections = sorted(diff.keys())[:30]
        else:
            sections = sorted({str(op.get("path") or "").split("/")[1] for op in diff
                               if isinstance(op, dict) and str(op.get("path") or "").count("/") >= 1} - {""})[:30]
        request = str(entry.get("userRequest") or "")
        events.record(
            "blueprint.commit", output_dir=output_dir, node=request.split(":", 1)[0] if ":" in request else None,
            component=components.of_node(sections[0]) if sections else components.of_node(request),
            outcome="ok",
            payload={"version": version, "sections": sections, "ops": len(diff),
                     "by": "task" if "TASK-" in request else "person",
                     "interpretation": str(entry.get("smithInterpretation") or "")[:400]},
        )
    except Exception:  # noqa: BLE001
        logger.debug("[learning] blueprint commit not adapted", exc_info=True)


def from_usage_row(row: dict[str, Any]) -> None:
    """One model call from the usage ledger (`build_usage.record`)."""
    try:
        agent = str(row.get("agent") or "")
        events.record(
            "model.call", app=str(row.get("project") or "") or None, node=agent,
            component=components.of_node(agent), model=row.get("model"), outcome="ok",
            cost_usd=row.get("est_cost_usd") or row.get("sdk_cost_usd"),
            tokens_in=row.get("input_tokens"), tokens_out=row.get("output_tokens"), ms=row.get("duration_ms"),
            payload={"kind": row.get("kind"), "phase": row.get("phase"),
                     "cache_read": row.get("cache_read_tokens"), "cache_write": row.get("cache_write_tokens")},
        )
    except Exception:  # noqa: BLE001
        logger.debug("[learning] usage row not adapted", exc_info=True)
