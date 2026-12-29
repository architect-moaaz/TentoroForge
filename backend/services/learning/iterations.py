"""Each change a person asks for after the build, sorted: misread, unsaid, taste,
or changed mind.

Three hands sort, cheapest first:

1. **rules** over the person's words (`iteration_kinds`), with a confidence;
2. a **small model**, for what the rules are unsure of, run in the background
   job and never in the chat's own path;
3. **the person**, asked once with one tap ("It was a fix" / "It's a new idea")
   when the rules are unsure and the turn changed the app. At most one question
   per app per day; the answer is final.

Each sort is written as an `iteration` event pointing at the Smith turn it sorts.
Only misread and unsaid count toward iterations to yes; taste goes to the person
and organisation overlays; changed mind goes nowhere.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from services.learning import events
from services.learning.iteration_kinds import (
    _BROKEN, _MISREAD, _NEW_SCOPE, _TASTE, _UNSAID, is_control, sort_iteration,
)

logger = logging.getLogger(__name__)

SORT_MODEL = os.environ.get("FORGE_LEARNING_SORT_MODEL", "claude-haiku-4-5-20251001")
#: Below this, the rules hand the sort on (to the model, or the person).
SURE = 0.75
ASK_EVERY = timedelta(days=1)

ASK_TEXT = "One quick question so I learn: was that a fix to something I built, or a new idea?"
ANSWER_FIX = "It was a fix"
ANSWER_NEW = "It's a new idea"
THANKS = "Thanks, noted."

KINDS = ("misread", "unsaid", "taste", "changed_mind")


@dataclass(frozen=True)
class Sorted:
    kind: str
    confidence: float
    by: str  # "rules" | "model" | "person"


def by_rules(words: str) -> Sorted:
    """The rules' sort, and how sure they are. Two kinds matching at once is unsure."""
    text = (words or "").strip()
    if not text:
        return Sorted("unsorted", 0.0, "rules")
    hits = {
        "misread": bool(_MISREAD.search(text) or _BROKEN.search(text)),
        "unsaid": bool(_UNSAID.search(text)),
        "taste": bool(_TASTE.search(text)),
        "changed_mind": bool(_NEW_SCOPE.search(text)),
    }
    kind = sort_iteration(text)
    matched = sum(hits.values())
    if kind == "unsorted" or matched == 0:
        return Sorted("unsorted", 0.0, "rules")
    base = {"misread": 0.9, "unsaid": 0.8, "taste": 0.85, "changed_mind": 0.75}[kind]
    if matched > 1:
        base -= 0.25
    return Sorted(kind, round(base, 2), "rules")


_PROMPT = (
    "A person is changing an application that was built for them. After the first build they wrote:\n"
    "\"{words}\"\n\n"
    "Which one of these is it?\n"
    "misread: the application does something other than what they asked for, or does not work.\n"
    "unsaid: they expected something they never asked for, and it is missing.\n"
    "taste: a matter of look, layout or wording, not of what the application does.\n"
    "changed_mind: a new idea or new scope, beyond what they first wanted.\n\n"
    "Reply with JSON only: {{\"kind\": \"misread|unsaid|taste|changed_mind\", \"sure\": true|false}}"
)


def by_model(words: str) -> Sorted | None:
    """The small model's sort, or None when it cannot be had."""
    text = " ".join(str(words or "").split())[:1500]
    if not text:
        return None
    try:
        from services.llm_client import complete

        raw = complete(model=SORT_MODEL, max_tokens=40, content=_PROMPT.format(words=text))
    except Exception:  # noqa: BLE001 — not knowing is left unsorted
        logger.info("[learning] the sort model could not run", exc_info=True)
        return None
    m = re.search(r"\{.*\}", str(raw or ""), re.S)
    try:
        doc = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    kind = str(doc.get("kind") or "")
    if kind not in KINDS:
        return None
    return Sorted(kind, 0.85 if doc.get("sure") else 0.55, "model")


def sort(words: str, *, use_model: bool = True) -> Sorted:
    """Rules first; the model when the rules are unsure. Agreement raises confidence."""
    ruled = by_rules(words)
    if ruled.confidence >= SURE or not use_model:
        return ruled
    modelled = by_model(words)
    if modelled is None:
        return ruled
    if modelled.kind == ruled.kind:
        return Sorted(ruled.kind, max(ruled.confidence, modelled.confidence) + 0.05, "model")
    return modelled if modelled.confidence > ruled.confidence else ruled


def from_answer(answer: str, words: str) -> Sorted:
    """The person said fix or new idea. A fix is a misread unless the words say
    they expected something never asked for."""
    if answer == ANSWER_NEW:
        return Sorted("changed_mind", 1.0, "person")
    ruled = by_rules(words)
    return Sorted("unsaid" if ruled.kind == "unsaid" else "misread", 1.0, "person")


# ── asking the person once ─────────────────────────────────────────────────


def _asks_path(output_dir: str | Path) -> Path:
    return Path(output_dir) / ".forge" / "learning-asks.json"


def _asks(output_dir: str | Path) -> dict[str, Any]:
    try:
        doc = json.loads(_asks_path(output_dir).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_asks(output_dir: str | Path, doc: dict[str, Any]) -> None:
    path = _asks_path(output_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def should_ask(output_dir: str | Path | None, words: str, status: str, *, now: datetime | None = None) -> bool:
    """Ask when the turn changed the app, the rules are unsure, and this app was
    not asked in the last day."""
    if not output_dir or status != "resolved" or is_control(words):
        return False
    if by_rules(words).confidence >= SURE:
        return False
    now = now or datetime.now(timezone.utc)
    last = _asks(output_dir).get("last_at")
    if last:
        try:
            if now - datetime.fromisoformat(last) < ASK_EVERY:
                return False
        except ValueError:
            pass
    return True


def asked(output_dir: str | Path, *, turn_event: str | None, words: str, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    _save_asks(output_dir, {"last_at": now.isoformat(), "pending": {"turn": turn_event, "words": words[:1500]}})


def answer_in(message: str, history: list[tuple[str, str]]) -> str | None:
    """The person's tap, recognised only right after the question was asked."""
    said = (message or "").strip()
    if said not in (ANSWER_FIX, ANSWER_NEW):
        return None
    last_assistant = next((text for role, text in reversed(history or []) if role == "assistant"), "")
    return said if (last_assistant or "").strip() == ASK_TEXT else None


def take_answer(output_dir: str | Path, answer: str, *, project_id: Any = None) -> Sorted | None:
    """Record the person's answer against the turn it was asked about."""
    doc = _asks(output_dir)
    pending = doc.get("pending") or {}
    if not pending:
        return None
    sorted_ = from_answer(answer, str(pending.get("words") or ""))
    record(output_dir, project_id=project_id, turn_event=pending.get("turn"), sorted_=sorted_,
           words=str(pending.get("words") or ""))
    doc["pending"] = None
    _save_asks(output_dir, doc)
    return sorted_


def _need(kind: str, words: str) -> dict[str, Any]:
    """An unsaid ask names a need; the same need across apps is one pattern on the requirement ladder."""
    if kind != "unsaid":
        return {}
    from services.learning import needs

    need = needs.of(words)
    return {"need": need.key, "signature": needs.signature(need.key), "component": need.component} if need else {}


def record(output_dir: str | Path | None, *, project_id: Any = None, turn_event: str | None,
           sorted_: Sorted, component: str | None = None, words: str = "") -> None:
    need = _need(sorted_.kind, words)
    events.record("iteration", output_dir=output_dir, project_id=project_id,
                  component=need.get("component") or component, signature=need.get("signature"),
                  outcome="ok", payload={"turn": turn_event, "kind": sorted_.kind,
                                         "confidence": sorted_.confidence, "by": sorted_.by,
                                         "counted": sorted_.kind in ("misread", "unsaid"),
                                         **({"need": need["need"]} if need else {})})


def _norm(event_id: Any) -> str:
    """Event ids are spooled as hex and stored as uuids: one spelling for both."""
    import uuid

    try:
        return str(uuid.UUID(str(event_id)))
    except ValueError:
        return str(event_id)


# ── the background sort ────────────────────────────────────────────────────


async def label_pending(db, *, now: datetime | None = None, wait: timedelta = timedelta(hours=24),
                        limit: int = 200, use_model: bool = True) -> int:
    """Smith turns with no `iteration` yet are sorted: at once when the rules are
    sure; by the model once the person has had `wait` to answer the question."""
    from sqlalchemy import select

    from models.learning import LearningEvent

    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=30)
    sorted_turns = {
        _norm((p or {}).get("turn")) for (p,) in (await db.execute(
            select(LearningEvent.payload).where(LearningEvent.kind == "iteration", LearningEvent.at >= since)
        )).all()
    }
    turns = (await db.execute(
        select(LearningEvent).where(LearningEvent.kind == "smith.turn", LearningEvent.at >= since)
        .order_by(LearningEvent.at).limit(limit * 5)
    )).scalars().all()
    done = 0
    for turn in turns:
        if _norm(turn.id) in sorted_turns or done >= limit:
            continue
        words = str((turn.payload or {}).get("asked") or "")
        if not words or is_control(words):
            continue
        ruled = by_rules(words)
        at = turn.at if turn.at.tzinfo else turn.at.replace(tzinfo=timezone.utc)
        if ruled.confidence < SURE and now - at < wait:
            continue  # the person may still answer
        result = sort(words, use_model=use_model)
        need = _need(result.kind, words)
        events.record("iteration", app=turn.app, project_id=turn.project_id, org_id=turn.org_id,
                      person_id=turn.person_id, component=need.get("component") or turn.component, outcome="ok",
                      release_id=turn.release_id, signature=need.get("signature"),
                      payload={"turn": str(turn.id), "kind": result.kind, "confidence": result.confidence,
                               "by": result.by, "counted": result.kind in ("misread", "unsaid"),
                               **({"need": need["need"]} if need else {})})
        done += 1
    return done
