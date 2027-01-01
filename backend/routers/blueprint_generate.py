"""Generation through the Living Blueprint (§115, §120).

The platform's existing ``/generate`` drives the chain this rebuild exists to
replace: 6,400 lines of router over 582 services, with a repair pass for every
way an LLM had been observed to get something wrong. Everything built against
the PRD — the Blueprint, the agent DAG, the projections, Smith — has until now
been reachable only from a CLI, which means the product surface and the engine
were two different systems.

This is the seam between them. It is a separate router rather than an edit to
the old one for two reasons: the legacy path keeps working untouched while the
new one is proven, and a caller can see from the URL which engine it is asking
for.

What runs here is §120's pipeline and nothing else::

    INPUT -> LIVING BLUEPRINT -> PLAN -> AGENT DAG -> DESIGN/DATA/LOGIC
          -> GENERATED APPLICATION -> DATABASE -> BUILD -> VERIFY -> PREVIEW

Progress is streamed per node because §111 asks for observable status, and
because a twenty-eight minute run that prints nothing is a run nobody can
review — which is exactly how a silently skipped node went unnoticed until the
endpoint count was diffed by hand.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
import hashlib
import json
import os
import logging
import re
import time
import uuid
from contextlib import nullcontext
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from database import get_db
from models.auth import PlatformUser
from auth import get_current_user
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

from services.project_paths import project_root
from services.project_service import get_project_with_auth
from services.platform_permissions import require_permission

logger = logging.getLogger(__name__)

# Lifted into services.smith.brief so the loop reads the same brief.
from services.smith import brief as _brief_mod
_brief_from = _brief_mod.brief_from
_brief_with_documents = _brief_mod.with_documents
_is_functionless_brief = _brief_mod.is_functionless
_has_design_references = _brief_mod.has_design_references
_design_language_offer = _brief_mod.design_language_offer
_advance_state_to_review = _brief_mod.advance_to_review

#: Runs that outlived the reader watching them.
#:
#: A generation writes to the Blueprint, not to the response — the stream is a
#: view of work whose result is durable either way. Cancelling it when the
#: reader leaves threw away everything the run had not yet reached: a session
#: expiring mid-build left an output directory with no Blueprint in it, forty
#: minutes of work gone, and no error anywhere because nothing had failed.
#:
#: A task with no strong reference can be collected mid-await, so they are held
#: here until they finish and discard themselves.
from services import build_slots, run_registry
from services.smith import design_language
from services.smith import figma_gate as ui_figma_gate
from services.smith import maps_key, ui_designer
from services.smith.clarify_brief import (
    company_palette_option as clarify_company_option)
from services.blueprint.run_progress import Progress

_DETACHED: set[asyncio.Task] = set()


def _detach(task: "asyncio.Task") -> None:
    _DETACHED.add(task)
    task.add_done_callback(_DETACHED.discard)

#: SMITH'S OWN THREADS. Every turn — a whole build included, for up to an hour
#: — ran on asyncio's DEFAULT pool, which holds a handful of threads on a small
#: host and is shared with everything that calls `asyncio.to_thread`. A few
#: builds in flight filled it, and a "Not now" that needs a millisecond waited
#: in its queue under "Thinking… 2m" while its ledger already said "working"
#: (forge-v3, 2026-10-09). Builds and page reviews take the long pool; every
#: other turn the short one, so an answer never queues behind a build.
_LONG_TURNS = ThreadPoolExecutor(
    max_workers=int(os.environ.get("FORGE_BUILD_THREADS", "16")), thread_name_prefix="smith-build")
_SHORT_TURNS = ThreadPoolExecutor(
    max_workers=int(os.environ.get("FORGE_TURN_THREADS", "32")), thread_name_prefix="smith-turn")

router = APIRouter(tags=["generation", "blueprint"])


# ---------------------------------------------------------------------------
# Lifecycle verbs, status, and pre-define guards for the live chat handler.
# The live /smith/chat path (this file) historically had NO verb parsing, so
# `status` fell into the define branch (DEFECT-STATUS-VERB), define fired as a
# side effect of ordinary replies (DEFECT-B-07), and a functionless brief was
# defined without pushback (DEFECT-C-06). These small deterministic helpers
# give the live path the verbs the Smith class already has, without swapping
# engines.
# ---------------------------------------------------------------------------

#: Words that are COMMANDS, not descriptions to reason about.
_LIFECYCLE_VERBS = frozenset({"status", "define", "approve", "build", "preview",
                              "export", "deploy", "help"})


#: A question about where things stand. A short question, in these words,
#: with no change asked in it — "fix the status badge" is a change.
_STATUS_ASK = re.compile(
    r"\b(status|progress|% ?complet\w*|percent\w*|how long (does|will|is|until)|is it (done|stuck|finished|still)"
    r"|still (working|running|going)|any update|where are we|how far|eta)\b", re.I)
#: A message that opens with a change verb is a change, whatever else it says.
_CHANGE_START = re.compile(r"^(please\s+|can you\s+|could you\s+)?(fix|change|add|remove|make|rename|build|create|delete|set|show|open|edit|update|rebuild)\b", re.I)


#: A message that means "go on with what stopped": the whole message, in
#: these words, nothing else asked in it.
_CARRY_ON = re.compile(
    r"^(please\s+)?(carry on|continue|resume|rerun|re-run|retry|try again|restart( and rebuild)?|rebuild"
    r"|build( (the )?(app|application|it))?( again)?|run (it )?again|start again|go on|keep going|pick it up"
    r"|finish (it|the build))$", re.I)


def _asks_to_carry_on(message: str) -> bool:
    word = " ".join((message or "").strip().lower().rstrip(".!?").split())
    return bool(word) and bool(_CARRY_ON.match(word))


def _lifecycle_verb(message: str) -> str | None:
    """The lifecycle verb a message IS, or None. Only an exact one-word command
    counts — 'define the roles for me' is a sentence, not the `define` verb —
    except `status`, which a person asks in a sentence: "what is the % completion
    now", "is it still working", "any update". Those were answered by the model
    from the last check while nothing ran (pcn4owv7, 2026-10-15); a status
    question is answered from the live run, by `_status_report`."""
    if not message:
        return None
    word = message.strip().lower().rstrip(".!?").strip()
    if word in _LIFECYCLE_VERBS:
        return word
    if len(word) <= 200 and _STATUS_ASK.search(word) and not _CHANGE_START.match(word):
        return "status"
    return None


#: Where the application is, said as a place rather than as a state name.
_WHERE_IT_IS = {
    "DISCOVERY": "Still working out what you want.",
    "CLARIFICATION": "Still working out what you want.",
    "DEFINITION": "I have written down what I understood; it is waiting for you to read.",
    "BLUEPRINT_REVIEW": "I have written down what I understood; it is waiting for you to read.",
    "IMPLEMENTATION": "Building it now.",
    "PREVIEW": "Built, and you can look at it.",
    "VERIFICATION": "Built, and being read back page by page.",
    "COMPLETE": "Built and checked.",
}


def _status_report(doc: dict, output_dir: Any = None) -> str:
    """A deterministic status line — never a define, never a guess. It opens
    with what is running RIGHT NOW as the ledgers on disk say it
    (`run_registry.live_state`), then what the application has, then what
    the last check found. Answers 'where are we' with what has been drafted
    and the next explicit step, and NOT with the state machine's own name."""
    from services.smith import decisions as _decisions
    live = ""
    if output_dir:
        try:
            live = run_registry.live_state(output_dir)
        except Exception:  # noqa: BLE001 — a status answer never fails on its opening line
            live = ""
    body = _status_body(doc, _decisions)
    checked = _check_summary(output_dir) if output_dir else ""
    return "\n\n".join(part for part in (live, body, checked) if part)


def _check_summary(output_dir: Any) -> str:
    """What the last check of the built application found, in numbers, and
    when it was — so "how far along" is answered with what was proven."""
    try:
        from services.blueprint.app_check import publish_note
        note = publish_note(str(output_dir))
    except Exception:  # noqa: BLE001
        return ""
    if not note.get("checked"):
        return ""
    pages, working = int(note.get("pages") or 0), int(note.get("working") or 0)
    failing = [f["route"] for f in note.get("failing") or []]
    flows = list(note.get("processes") or [])
    lines = [f"The last check of the built application: {working} of {pages} pages work"
             + (f"; still not right: {', '.join(failing[:6])}" if failing else "")
             + (f"; processes that do not run through: {', '.join(flows[:6])}" if flows else "") + "."]
    if note.get("stale"):
        lines.append("Pages were changed after that check; say “check the app again” for a current picture.")
    return "\n".join(lines)


def _status_body(doc: dict, _decisions: Any) -> str:
    state = (doc or {}).get("state", "DISCOVERY")
    reqs = len((doc or {}).get("requirements") or [])
    pages = len((doc or {}).get("pages") or [])
    total_dec = len((doc or {}).get("decisions") or [])
    try:
        by_user = len(_decisions.by_user(doc or {}))
    except Exception:  # noqa: BLE001
        by_user = 0
    if not reqs and not pages:
        return ("Nothing is written down yet.\n\nTell me what you want to "
                "build, in your own words, and I will write down what I "
                "understood before anything is built.")
    # A STATE MACHINE'S NAME IS NOT AN ANSWER. "BLUEPRINT_REVIEW" tells a
    # person nothing about what to do; where they are and what is next does.
    where = _WHERE_IT_IS.get(str(state), "")
    nxt = ("It is waiting for you: read what I wrote down, and press "
           "**Approve and build** — or tell me what to change first."
           if state in ("BLUEPRINT_REVIEW", "DEFINITION")
           else "Tell me what to change, or say `build` when you want it built.")
    lines = [where] if where else []
    lines += [
        f"- **{reqs}** thing(s) it has to do",
        f"- **{pages}** screen(s) described",
        f"- **{total_dec}** decision(s) recorded, {by_user} of them yours",
        "",
        nxt,
    ]
    return "\n".join(lines)


def _preview_report(doc: dict, output_dir) -> str:
    """Where to look at the application, or why there is nothing to look at.

    `preview`, `export` and `deploy` were in `_LIFECYCLE_VERBS` and only
    `status` had a branch, so they fell through to the architect: typing
    "preview" came back refusing a build on a stale approval, and "export"
    came back asking what kind of export. Deterministic, like the status
    report — these are commands, and none of them needs a model.
    """
    if not _is_built(output_dir):
        return ("Nothing to look at yet — this application has not been built.\n\n"
                "Open the **Definition ready to review** card above and press "
                "**Approve and build**. The screens appear in the panel on the "
                "left as they land.")
    routes = [str(p.get("route")) for p in (doc or {}).get("pages") or []
              if isinstance(p, dict) and p.get("status") != "DEPRECATED" and p.get("route")]
    lines = ["It is built. Pick a page in the Blueprint panel on the left and it "
             "opens in the preview beside this conversation."]
    if routes:
        lines.append("")
        lines += [f"- `{r}`" for r in sorted(set(routes))[:12]]
    return "\n".join(lines)


def _export_report(output_dir) -> str:
    """How to take the source away. Chat cannot hand over a file."""
    if not _is_built(output_dir):
        return ("There is nothing to export yet — this application has not been "
                "built, so there is no source to take away.")
    return ("I cannot hand you a file from this box. **Export** in the project "
            "menu gives you the whole source as a zip, with a Dockerfile and a "
            "compose file if you want them, or pushes it to a git repository.")


def _deploy_refusal() -> str:
    """Publishing, refused in the one place a person asks for it."""
    return ("Publishing is not something I do from a typed sentence. It puts the "
            "application on the internet under your account and needs "
            "credentials and a deliberate go-ahead, so it is done from the "
            "project's own deploy action by someone who can sign in to it.\n\n"
            "What I can do from here is change the application itself, or hand "
            "you the source to deploy wherever you like — say `export`.")


def _is_built(output_dir) -> bool:
    """Whether the application has actually been GENERATED, not just defined.

    A define writes only the Blueprint (.forge/blueprint/current.json); the
    build is what emits the Next app, and app_emitter writes its package.json.
    So that file existing is the honest 'built' signal. It matters because a
    change means two different things on the two sides of the build: before it,
    a request is an edit to the DEFINITION (redraft and re-show for review);
    after it, a change to the running app (compose / mutate). DEFECT-C-03/B-09
    is the pre-build case being routed as if the app already existed.
    """
    from services.smith.gates import is_built
    return is_built(output_dir)


#: A message that asks to ADD or CHANGE something in the definition — an
#: imperative, not a question. Leading verb is the strong signal; a few whole
#: phrases catch the polite forms. Interrogatives are excluded so a question
#: ("what does this app do?") is answered, not turned into a redraft.
_EDIT_LEAD_VERBS = (
    "add", "remove", "delete", "include", "change", "rename", "make", "put",
    "drop", "replace", "support", "allow", "enable", "require", "also",
    "introduce", "create", "build", "let", "give",
)
_EDIT_PHRASES = (
    "there should be", "there needs to be", "it should", "the app should",
    "we need", "i need", "i want", "i'd like", "i would like", "please add",
    "can you add", "could you add", "add a ", "add an ", "should also",
    "needs to have", "should have", "must have",
)
_QUESTION_LEADS = (
    "what", "why", "how", "where", "who", "when", "which", "is ", "are ",
    "does ", "do ", "can i", "could i", "should i", "explain", "trace",
    "show", "tell me", "has ", "have ",
)


def _definition_edit(message: str) -> bool:
    """True when a message asks to change the definition (an edit), not ask
    about it (a question). Conservative on both sides: a clear imperative is an
    edit; a clear interrogative is not; anything ambiguous is left to the model.

    DEFECT-C-03/B-09: 'Add a Clients module with a client list page' and 'Add an
    approval step' are edits to the definition, but pre-build they were routed
    to the composer, which has no app to change and deflected.
    """
    text = (message or "").strip().lower()
    if not text:
        return False
    # A bare lifecycle command ('build', 'approve', 'define') is a command, not
    # an edit — even though 'build' leads the edit-verb list.
    if _lifecycle_verb(message) is not None:
        return False
    first = text.split()[0] if text.split() else ""
    # A question wins: 'can you add a page?' still reads as a request, so only
    # treat as a question when it leads with an interrogative AND names no edit.
    leads_question = first in _QUESTION_LEADS or any(
        text.startswith(q) for q in _QUESTION_LEADS)
    has_edit = (first in _EDIT_LEAD_VERBS
                or any(p in text for p in _EDIT_PHRASES))
    if has_edit:
        return True
    if leads_question:
        return False
    return False


# A 'why did you decide…' question, and the words that carry its meaning.
_WHY_LEADS = ("why", "how did you decide", "how come", "on what basis",
              "what made you", "what's the reason", "whats the reason")
_CITE_STOPWORDS = frozenset("""
why did you decide decided decides deciding that this the a an is are was were
be been being only can cannot could would should do does don't didn't i we it
they them there here what when where how to of for on in and or but with as by
from make made makes choose chose chosen your my our me us so such not no yes
about into over under than then just also have has had will won't smith app
application system reason think thought going want wanted need needs
""".split())


def _discovery_answers(turns) -> list[tuple[str, str]]:
    """(question, answer) pairs from a transcript: each USER turn that answers a
    preceding SMITH question. The opening brief (a user turn with no question
    before it) is not an answer and is skipped.

    Deliberately structural, not semantic — it does not try to say WHICH
    artifact an answer decides (that binding needs the model, and getting it
    wrong corrupts confidence). It only captures that the user was asked X and
    said Y, which is exactly what a discovery decision records.
    """
    pairs: list[tuple[str, str]] = []
    last_q = ""
    for role, text in turns:
        text = (text or "").strip()
        if not text:
            continue
        if str(role).lower() in ("smith", "assistant"):
            last_q = text
        elif str(role).lower() == "user" and last_q:
            pairs.append((last_q, text))
            last_q = ""
    return pairs


def _record_discovery_answers(output_dir, turns, emit=None) -> int:
    """Record the user's discovery answers as `source: user` decisions.

    DEFECT-B-03: the answers to Smith's clarification questions never reached
    current.json as decisions — `by_user` was 0, the Decisions view was empty,
    and there was nothing to cite. The full Smith engine records them bound to
    the artifact each one settles; this deterministic path records them UNBOUND
    (the schema needs only id/decision/source) so it adds a real audit trail
    with `source: user` WITHOUT the semantic artifact-binding that would touch
    confidence if it guessed wrong. Idempotent by a content key, best-effort:
    a failure to record must never fail the turn.
    """
    pairs = _discovery_answers(turns)
    if not pairs:
        return 0
    try:
        from services.blueprint.service import BlueprintService
        from services.smith.smith import bootstrap as _bind_ids
        svc = BlueprintService.load(output_dir=str(output_dir))
    except Exception:  # noqa: BLE001 — no Blueprint yet, nothing to attach to
        return 0
    try:
        _bind_ids(svc)
        # Dedupe by CONTENT, not by the allocator's natural key: a discovery
        # decision is unbound, so a fresh bootstrap re-keys it and the key-based
        # dedup would miss — recording the same answer twice on a re-define.
        # The decision text is the stable identity here.
        existing = {(d.get("decision") or "").strip()
                    for d in (svc.doc.get("decisions") or [])
                    if isinstance(d, dict)}
        n = 0
        for question, answer in pairs:
            text = answer[:600].strip()
            if not text or text in existing:
                continue
            existing.add(text)
            key = "discovery-" + hashlib.sha1(
                answer.lower().encode("utf-8")).hexdigest()[:10]
            body = {
                "decision": text,
                "reason": (f"In discovery, asked: {question}"[:600]),
                "source": "user",
                "approvedBy": "user",
                "binding": True,
                "status": "APPROVED",
                "version": svc.doc.get("version", 1),
            }
            svc.upsert("decisions", body, natural_key=key)
            n += 1
        if not n:
            return 0
        svc.validate()
        svc.save()
        logger.info("[smith-chat] recorded %d discovery decision(s) for %s",
                    n, output_dir)
        return n
    except Exception as exc:  # noqa: BLE001 — audit trail is a courtesy, not a gate
        logger.warning("[smith-chat] discovery-answer recording skipped: %s", exc)
        return 0


def _cite_from_blueprint(doc: dict, message: str) -> str | None:
    """A 'why did you decide X' question answered by CITING the Blueprint's own
    decision or requirement, or None when nothing matches well enough.

    DEFECT-B-03: 'Why did you decide that only recruiters can add candidates?'
    was met with 'I did not follow that. Which screen should I change?' — a
    change-request deflection to a question that has an answer in the document.
    The decisions[] ledger and the requirements both record the reasoning; this
    finds the best-matching one and quotes it, rather than letting the model
    treat the question as an edit. Conservative: needs a real keyword overlap,
    else it returns None and the model handles it — a weak guess is worse than
    no guess (§116).
    """
    low = (message or "").lower().strip()
    # A QUESTION ABOUT A DECISION, NOT EVERY "WHY". "Why do some areas have
    # Nepal with Uttar Pradesh?" is about what the application shows, and was
    # answered by quoting REQ-010 — the requirement that shared the most
    # words, not one that explained anything (Test2, 2026-09-28). Only a
    # question about what Smith or the definition chose is cited from it;
    # everything else reaches the loop, which can look before it answers.
    about_a_choice = bool(re.search(r"\bwhy (did|do|would|have|has) (you|smith|we|it)\b", low)) \
        or any(p in low for p in _WHY_LEADS if p != "why")
    if not about_a_choice:
        return None
    words = {w for w in re.findall(r"[a-z0-9]+", low) if len(w) >= 3
             and w not in _CITE_STOPWORDS}
    if len(words) < 2:
        return None  # nothing distinctive to match on

    def _score(text: str) -> int:
        toks = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
        return len(words & toks)

    best_kind = best_text = best_id = None
    best = 1  # require at least 2 overlapping content words (strictly > 1)
    # Decisions first — a recorded decision is the most direct citation.
    for d in (doc.get("decisions") or []):
        if not isinstance(d, dict):
            continue
        sc = _score(f"{d.get('decision', '')} {d.get('reason', '')}")
        if sc > best:
            best, best_kind, best_id = sc, "decision", d.get("id")
            best_text = d.get("reason") or d.get("decision") or ""
    for r in (doc.get("requirements") or []):
        if not isinstance(r, dict):
            continue
        sc = _score(r.get("description", ""))
        if sc > best:
            best, best_kind, best_id = sc, "requirement", r.get("id")
            best_text = r.get("description") or ""
    if best_kind is None:
        return None
    text = " ".join(str(best_text).split())
    if best_kind == "decision":
        return (f"That's a recorded decision — {best_id}: \"{text}\". "
                "It's in the definition's decision log, not a guess.")
    return (f"The definition records that as {best_id}: \"{text}\". "
            "That requirement is where the choice is written down.")


#: A requirement id, however the user spaces or cases it ("REQ-001", "req 12").
_REQ_ID_RE = re.compile(r"\bREQ[-_ ]?0*(\d+)\b", re.IGNORECASE)
#: Words that make a message an INSPECTION of a requirement rather than an edit
#: to one. "trace REQ-001", "is REQ-3 implemented", "where is REQ-007".
_TRACE_HINTS = ("trace", "show", "explain", "where", "what", "which", "status",
                "verif", "implement", "cover", "does ", "is ", "has ", "trace",
                "?")


def _requirement_query(message: str) -> str | None:
    """The requirement id a message is ASKING ABOUT, normalised to `REQ-NNN`,
    or None. Fires only when the message names a REQ id AND reads as an
    inspection — a change like 'reword REQ-001' is left for the mover.

    DEFECT-I-05: 'Trace REQ-001' came back 'the Blueprint contains no
    requirement IDs', denying ids the Blueprint plainly has. The trace machinery
    (verification.requirement_verdict + code_intel.trace) already answers this;
    the live chat just never reached it. This detector routes the question to a
    deterministic answer instead of the model that was getting it wrong.
    """
    if not message:
        return None
    m = _REQ_ID_RE.search(message)
    if not m:
        return None
    low = message.lower()
    edit_words = ("reword", "rename", "change ", "remove ", "delete ", "edit ",
                  "update ", "add ")
    if any(w in low for w in edit_words) and not any(
            h in low for h in ("trace", "show", "explain", "where", "status")):
        return None
    if not any(h in low for h in _TRACE_HINTS):
        return None
    return f"REQ-{int(m.group(1)):03d}"


def _requirement_report(doc: dict, req_id: str) -> str:
    """A deterministic trace of one requirement — its text, PASSED/FAILED
    verdict, and the artifact ids that implement it — read straight off the
    Blueprint. Honest when the id is genuinely absent (names that, does not
    deny the whole scheme)."""
    reqs = [r for r in (doc or {}).get("requirements") or [] if isinstance(r, dict)]
    match = next((r for r in reqs if str(r.get("id")) == req_id), None)
    if match is None:
        known = ", ".join(str(r.get("id")) for r in reqs[:6])
        if not reqs:
            return (f"{req_id} can't be traced yet — this project has no "
                    "requirements defined. Say `define` first.")
        return (f"`{req_id}` isn't a requirement in this Blueprint. It has "
                f"{len(reqs)} requirement(s), e.g. {known}.")
    desc = str(match.get("description") or "").strip()
    lines = [f"**{req_id}** — {desc}" if desc else f"**{req_id}**"]
    try:
        from services.smith import code_intel
        tr = code_intel.trace(doc, req_id)
        lines.append(f"- **Verdict:** {getattr(tr, 'verdict', 'UNKNOWN')}")
        chain = getattr(tr, "chain", {}) or {}
        order = ("FLOW", "RULE", "PAGE", "API", "ENTITY", "TEST")
        parts = [f"- **{p.title()}:** " + ", ".join(f"`{i}`" for i in chain[p])
                 for p in order if chain.get(p)]
        # Anything the ordered list didn't name, so nothing is silently dropped.
        parts += [f"- **{p.title()}:** " + ", ".join(f"`{i}`" for i in ids)
                  for p, ids in sorted(chain.items())
                  if p not in order and ids]
        if parts:
            lines.extend(parts)
        else:
            lines.append("- Nothing cites it yet — it has no implementing "
                         "artifacts in the Blueprint.")
    except Exception:  # noqa: BLE001 — a trace degrades to the text + id, never 500s
        pass
    return "\n".join(lines)


#: Action verbs whose presence means the app actually DOES something. A brief
#: with none of these and an explicit "just/only shows text" shape is a page
#: that does nothing (DEFECT-C-06).




#: The §94 chain a define walks through, all ungated. Used to advance a live
#: define run to the review gate (DEFECT-B-07: state stuck at DISCOVERY).
_DEFINE_STATE_CHAIN = _brief_mod._DEFINE_STATE_CHAIN
_ACTION_HINTS = _brief_mod._ACTION_HINTS
_FUNCTIONLESS_SHAPE = _brief_mod._FUNCTIONLESS_SHAPE




class BlueprintGenerateRequest(BaseModel):
    """§4.1 — the prompt, and nothing the engine can work out for itself."""

    description: str = Field(..., min_length=1)
    #: §96 — CRM, HRMS, ATS… Left blank when the domain agent should infer it.
    domain: str = ""
    #: §4/§14 — text the user supplied rather than typed: a requirements
    #: document, a spec, a brief. §5 says there is one engine with several ways
    #: of expressing intent, not a second pipeline per input, so evidence joins
    #: the description instead of arriving through a parallel path.
    #:
    #: Text only, and extracted by the client. A .docx or .pdf reader here
    #: would be a second file-format dependency in the request path, and the
    #: requirements agent reads prose either way.
    evidence: list[str] = Field(default_factory=list)
    #: Stop after the Blueprint. §114 step 4 proposes before it regenerates,
    #: and the same courtesy is worth having on a first build: the definition
    #: is cheap, the dozen agent calls that follow are not.
    define_only: bool = False
    #: Discard an existing Blueprint and start over. Off by default, and
    #: deliberately explicit: a Blueprint carries the decisions the user made
    #: (§20) and the ids every generated artifact is keyed to (§12), so
    #: replacing one silently is not a regeneration, it is amnesia.
    fresh: bool = False
    #: §25 — the user has seen the definition and accepted it.
    #:
    #: The PRD puts a checkpoint between understanding and building: "once the
    #: application definition is accepted, Smith generates the build plan."
    #: Without it a single POST spends forty minutes and a dozen model calls on
    #: an understanding nobody has looked at. Approval applies at meaningful
    #: product boundaries (§25), not per property — so this is one flag, not a
    #: field-by-field diff.
    approved: bool = False


def _unbuilt_pages(doc: dict | None) -> list[dict]:
    """Declared pages that nothing composed — routes that will 404.

    A page whose composition failed leaves no layout, so the projection writes
    no schema and the route falls through to the catch-all. The run reports
    success, the Blueprint keeps every other page, and nothing says a route is
    missing until somebody opens it: /tickets 404'd in a generated app after
    one API read timed out, and the only trace was a log line.

    `functional_completeness` already decides this — its `page-not-composed`
    rule is exactly the question — so this asks it rather than re-deriving,
    and takes only that rule. The rest of what it finds is about pages that
    exist; these are the ones that do not.
    """
    if not doc:
        return []
    try:
        from services.blueprint.functional_completeness import functional_findings

        return [{"page": f.get("page"), "detail": f.get("detail")}
                for f in functional_findings(doc)
                if f.get("rule") == "page-not-composed"]
    except Exception:  # noqa: BLE001 — a report must not fail the run it reports
        return []


def _plan_event(plan: list[str], already: Any, awaiting: bool) -> dict:
    """The plan as the panel and the office read it: the nodes, and — so the
    office can seat the right people and show who works beside whom — the
    agent behind each node and the concurrency levels of this plan."""
    from services.blueprint.orchestrator import DAG, levels

    in_plan = set(plan)
    return {
        "nodes": plan, "total": len(plan),
        "alreadyComplete": sorted(already), "awaitingApproval": awaiting,
        "agents": {k: DAG[k].agent for k in plan if k in DAG},
        "levels": [[k for k in lvl if k in in_plan] for lvl in levels() if any(k in in_plan for k in lvl)],
    }


def _report_payload(report: Any, doc: dict | None = None) -> dict:
    """The run outcome, including what did *not* run — and what did not build.

    Skipped and blocked nodes are named rather than counted. A plan that
    quietly drops nodes reads exactly like one that ran them and found nothing
    to do, and the Blueprint is left holding whatever it held before.

    `unbuilt` is the same argument one step later. Every node can complete and
    a page still have no layout, because composition is per-page and a page
    that fails is a page the run carries on without. That is a 404 waiting for
    a user, and it belonged in the outcome rather than in a log line.
    """
    return {
        "completed": list(report.completed),
        "skipped": [
            {"node": n, "unmet": getattr(report, "skipped_because", {}).get(n, "")}
            for n in report.skipped
        ],
        "blocked": list(report.blocked),
        "failed": [
            {"node": n,
             "why": getattr(report, "failed_because", {}).get(n, "")}
            for n in report.failed
        ],
        "unbuilt": _unbuilt_pages(doc),
        # The API could not be paid: the run stopped, nothing authored was
        # lost, and a rebuild continues from here.
        "paused": str(getattr(report, "paused_because", "") or ""),
        # §73 closed at the node: what the observer sent back and got right,
        # and what it flagged because no round brought it round.
        "repaired": list(getattr(report, "repaired", []) or []),
        "fallbacks": list(getattr(report, "fallbacks", []) or []),
        "unrepaired": [
            {"node": n, "why": why}
            for n, why in (getattr(report, "unrepaired", {}) or {}).items()
        ],
    }


def _sign_in_line(doc: dict) -> str:
    """The test logins the seed made, as a table: one per role, with its
    password and where it lands. F&B's owner could only ever be the
    administrator: "it didn't provide the option to login with different type
    of users" (2026-10-02); a sentence naming the logins was missed, so they
    are handed over as a table the person can test from. The seed makes these
    (`seedRoleLogins`, `seedAdmin`) with the addresses `demo_logins` derives;
    an app without sign-in has none to give."""
    try:
        from services.blueprint.account_model import (
            demo_logins, has_sign_in, home_route, landing_by_role,
        )
        from services.post_gen_actions import admin_credentials
        if not has_sign_in(doc):
            return ""
        logins = demo_logins(doc)
        if not logins:
            return ""
        password = admin_credentials()["password"]
        lands = landing_by_role(doc)
        home = home_route(doc)
        rows = "\n".join(f"| {role} | `{email}` | `{password}` | `{lands.get(role) or home}` |"
                          for email, role in logins)
        return ("\n\n**Test logins** — seeded so you can try the app as each kind of user:\n\n"
                "| Role | Email | Password | Lands on |\n|---|---|---|---|\n" + rows)
    except Exception:  # noqa: BLE001 — the announcement never fails a build
        return ""


def _failing_processes_line(doc: dict) -> str:
    """The processes the build ran, tried to fix, and could not get through
    (`process_trials`) — said, never shipped as working."""
    left = [i for i in ((doc.get("runtime") or {}).get("issues") or [])
            if isinstance(i, dict) and i.get("kind") == "process"]
    if not left:
        return ""
    names = ", ".join(str(i.get("name") or i.get("workflow")) for i in left)
    return (f"\n\nStill not working after I tried to fix {'it' if len(left) == 1 else 'them'}: {names}. "
            "Tell me to carry on and I will keep at it.")


def _check_score(doc: dict) -> str:
    """What using the application found (`app_check`, `process_trials`),
    as the sentence that opens the completion message — or "" when no check
    ran (a build before it existed). "Built" stopped meaning "works" the day a
    page could be on disk and broken; this says how many were proven to work."""
    check = (doc.get("runtime") or {}).get("check")
    if not isinstance(check, dict) or not check.get("pages"):
        return ""
    from services.blueprint.process_trials import manual_workflows
    pages, working = int(check.get("pages") or 0), int(check.get("working") or 0)
    issues = [i for i in (doc.get("runtime") or {}).get("issues") or [] if isinstance(i, dict)]
    flows = len(manual_workflows(doc))
    stuck = [i for i in issues if i.get("kind") == "process"]
    fixed = list(check.get("fixed") or [])
    parts = [f"{working} of {pages} page{'' if pages == 1 else 's'} opened and worked for every kind of "
             f"person they are for"]
    if flows:
        parts.append(f"{flows - len(stuck)} of {flows} process{'' if flows == 1 else 'es'} ran through and "
                     f"showed what they saved")
    said = "I used the whole application before handing it over: " + "; ".join(parts) + "."
    if fixed:
        said += f" Fixed while checking: {', '.join(fixed[:6])}{' and more' if len(fixed) > 6 else ''}."
    failing = [i for i in issues if i.get("kind") == "page_check"]
    if failing:
        lines = "\n".join(f"- {i.get('route')} — {str(i.get('detail') or '').split(' | ')[0][:160]}"
                           for i in failing[:8])
        said += f"\n\nStill not working:\n{lines}\nTell me to carry on and I will keep at it."
    return said


def _phone_line(doc: dict | None) -> str:
    """The phone's screens that could not be written, in the hand-over message. Empty when every page has one (or the
    app is not native): the web app is complete either way, so this says only what the phone is missing."""
    try:
        from services.blueprint.native_projection import screen_gaps
        gaps = screen_gaps(doc or {})
    except Exception:  # noqa: BLE001 - the message is never held up by a check
        return ""
    if not gaps:
        return ""
    names = ", ".join(str(p.get("name") or p.get("route")) for p in gaps[:6]) + (" and more" if len(gaps) > 6 else "")
    n = len(gaps)
    return (f"\n\nOn the phone, {n} screen{'s' if n != 1 else ''} could not be written ({names}). The web app is complete; on the phone "
            f"{'that page shows' if n == 1 else 'those pages show'} a notice with a link to the web version. "
            f"Tell me to write the phone screens and I will try again.")


def _build_complete_message(doc: dict | None) -> str | None:
    """One line, in Smith's voice, saying the build finished — or ``None``
    when nothing was built to announce.

    A build OUTLIVES THE STREAM THAT LAUNCHED IT. A long run or a dropped
    connection releases the panel with "still running… reload", and the
    completion card is rebuilt from telemetry — but the conversation kept only
    the last thing said, so a reload showed the app looking unfinished when it
    was done. Every other thing Smith says is a `message`, which `_remember`
    writes to the transcript; the one moment the user most wants confirmed was
    the only one that never spoke. Emitting it here persists it, so the user is
    told the app is ready whenever they next look, not only if they were
    watching when it landed.
    """
    if not doc:
        return None
    # THE MODULES THAT WAIT ARE NOT A SHORTFALL. Their screens are declared
    # and deliberately not built (see `scope`); counting them as planned
    # would report a partial build the person chose as a failed one.
    from services.blueprint.scope import built_view, deferred_modules
    full = doc
    doc = built_view(doc)
    waiting = [str(m.get("name") or m.get("id")) for m in full.get("modules") or []
               if isinstance(m, dict) and str(m.get("id")) in deferred_modules(full)]
    later = (f" Not built yet, as you chose: {', '.join(waiting)} — build "
             f"{'it' if len(waiting) == 1 else 'them'} from the product model whenever you're ready."
             if waiting else "")
    served_pages = [p for p in (doc.get("pages") or [])
                    if str(p.get("status") or "").upper() not in ("REMOVED", "DEPRECATED")]
    unbuilt = _unbuilt_pages(doc)
    funnel = (doc.get("runtime") or {}).get("pages") or {}
    planned = funnel.get("planned")
    if planned is None:
        planned = len(served_pages)
    served = funnel.get("served")
    if served is None:
        served = max(planned - len(unbuilt), 0)

    if planned == 0:
        # Nothing to announce — a run that stopped before it composed a page
        # is not a built application, and saying so would be a false claim.
        return None

    later += _sign_in_line(full) + _failing_processes_line(full) + _phone_line(full)

    # THE CARD, WHEN THE APP WAS HANDED OVER WITH ONE: what is proven so far,
    # what is not yet, what the checks could not try; the checks fill it in
    # after this message and say each fix as it lands.
    from services.blueprint import scorecard
    card = scorecard.read(full)
    if card:
        lead = ("Your application is built. " if not unbuilt else
                f"Your application is built — {served} of {planned} pages are served; the rest are on the "
                "card below and are the first thing I fix. ")
        return (lead + "Open the preview to use it, or Publish when you're happy "
                "with it." + later + scorecard.opening(full)
                + ("\n\nI'm now checking every page, route, process and rule as each kind of person, "
                   "and will report here what I fix. You can use the app meanwhile."
                   if card.get("status") in ("checking", "fixing") else ""))
    # WHAT WAS PROVEN, NOT WHAT WAS WRITTEN. When the build used the app,
    # the message says how much of it worked, and names what did not.
    score = _check_score(full)
    if score:
        lead = ("Your application is built. " if not unbuilt else
                f"Your application is built — {served} of {planned} pages are served. ")
        return lead + score + later

    if not unbuilt:
        s = "" if planned == 1 else "s"
        return (f"Your application is built — {planned} page{s} ready. Open the "
                f"preview to see it, or Publish when you're happy with it." + later)

    # Honest about the shortfall: a dropped page 404s, and telling the user it
    # is "built" without saying which route is missing is the silent-loss this
    # whole seam exists to prevent.
    routes = sorted({(u.get("detail") or "").split(" ", 1)[0]
                     for u in unbuilt if u.get("detail")}
                    ) or [str(u.get("page")) for u in unbuilt]
    n = len(unbuilt)
    page_word = "page" if n == 1 else "pages"
    if not served:
        # NOT "EVERYTHING ELSE WORKS" WHEN NOTHING IS SERVED. A two-screen app
        # with 0 of 2 pages was handed over with those words (8qug271e,
        # 2026-10-09; Crumb, "0 of 4 pages ready… everything else works").
        return (f"Your application is not usable yet — none of its {planned} pages could be composed "
                f"({', '.join(routes)}), so nothing is served. Tell me to retry them, or say which "
                "to start with." + later)
    return (f"Your application is built — {served} of {planned} pages are ready "
            f"to preview. {n} {page_word} couldn't be composed "
            f"({', '.join(routes)}) and {'is' if n == 1 else 'are'} not served "
            f"yet; the other {served} work. Preview what's there, or tell me to "
            f"retry {'it' if n == 1 else 'them'}." + later)


#: What Smith offers after a build. The first is the consent that runs the
#: review; the second declines. Frontend sends the picked option back as the
#: message, so the consent test matches the option text exactly (plus the
#: obvious typed phrasings).
#: "Verify on my computer": the same journeys, but Chrome opens on the PERSON's computer (a small runner they start)
#: and only the app copy stays here. See `services.remote_verify`.
REMOTE_VERIFY_OPTION = "Verify on my computer"
_VERIFY_OFFER_OPTIONS = ("Verify & fix", REMOTE_VERIFY_OPTION, "Not now")

_VERIFY_OFFER_TEXT = (
    "Want me to check that it works? I'll use your app the way a person would: on a computer, then on a "
    "phone-sized screen, and I'll open every page and press every button. "
    "I work on a copy of your data, and I'll tell you what I find — I won't change anything."
)
#: After a build that already used every page: the build's own checks covered the pages, so what
#: is left to offer is the journeys — what the app does — and the same pass in a real browser.
#: (How each page LOOKS is a separate, paid offer made at the end of a verify.)
_LOOK_OFFER_TEXT = (
    "The build already used every page. Want me to also use your app the way a person would: on a "
    "computer, then on a phone-sized screen, and open every page? I work on a copy of your data, "
    "and I'll tell you what I find — I won't change anything."
)


def _announce_build_complete(doc: dict | None, emit, *, offer_verify: bool,
                             where: str = "") -> None:
    """Say the build finished and, when offered, ask to verify — as ONE act.

    Both go through the same ``emit`` at the same moment, so both are persisted
    (the chat path writes every ``message`` to the transcript) and both reach a
    panel that reloads after a long build. The offer used to be emitted by the
    caller *after* ``_run_dag`` returned; a build that outran its turn released
    the panel, finished in the background, announced completion from here, and
    the offer — a few lines later, with the stream already gone and nothing
    persisting it — never arrived. The user never saw the option to verify.

    Best-effort: an announcement that cannot be worded must not fail a build
    that succeeded.
    """
    try:
        done = _build_complete_message(doc)
        if not done:
            return
        emit("message", {"text": done})
        if offer_verify:
            checked = isinstance(((doc or {}).get("runtime") or {}).get("check"), dict)
            emit("message", {"text": _LOOK_OFFER_TEXT if checked else _VERIFY_OFFER_TEXT,
                             "options": list(_VERIFY_OFFER_OPTIONS),
                             "status": "asked"})
    except Exception:  # noqa: BLE001 — never let the announcement fail the build
        logger.warning("[blueprint] %s: could not announce completion", where)


async def _build_estimate(db: AsyncSession, project: Any, modules: list[str] | None = None) -> dict:
    """What this build will cost (`services.build_estimate`): past builds' cost per screen × the screens it makes."""
    from sqlalchemy import select as _select
    from models.project import Project as _Project
    from services import build_estimate, credits, spending
    from services.blueprint.service import BlueprintService
    from services.build_usage import read_ledger
    projects, _names = await credits.projects_known(db)
    rows = list(spending.attributed(read_ledger(), projects))
    dirs = {str(s): str(d) for s, d in (await db.execute(_select(_Project.short_id, _Project.output_dir))).all() if d}
    doc = BlueprintService.load(output_dir=str(_output_dir(project))).doc
    return build_estimate.estimate(rows, dirs, screens=build_estimate.screens_to_build(doc, modules),
                                   org=str(getattr(project, "org_id", "") or ""))


@router.get("/api/projects/{project_id}/build-estimate")
async def read_build_estimate(
    project_id: uuid.UUID,
    modules: str = "",
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """What building this app (or the modules named, comma-separated) is expected to cost, and whether what is
    left of the organisation's balance and limits covers it: shown at the product-model review, before the build."""
    project = await get_project_with_auth(project_id, user, db)
    from services import credits
    picked = [m for m in modules.split(",") if m.strip()] or None
    try:
        out = await _build_estimate(db, project, picked)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no Blueprint for this project") from None
    left = await credits.headroom(db, org_id=getattr(project, "org_id", ""), user_email=str(user.email or ""),
                                  project_short_id=str(project.short_id or ""))
    out["left"] = None if left is None else round(left, 2)
    out["enough"] = left is None or left >= out["usd"]
    return out


async def _spend_gate(db: AsyncSession, project: Any, user: Any, *, build: bool, turns: int = 1,
                      modules: list[str] | None = None) -> float | None:
    """NOTHING STARTS THAT THE ORGANISATION CANNOT PAY FOR (`services.credits.gate`):
    before a build or a turn, the organisation's balance (when one is
    recorded) must cover what it is expected to cost, and no limit over the
    platform, the organisation, the person or the application may be
    reached — else 402, in the administrator's terms.

    AND NOTHING SPENDS MORE THAN IS LEFT. Returns the run's ceiling — what the
    balance and the limits still allow — which the work carries
    (`_actor_of(..., ceiling)`, `build_usage.run_budget`)."""
    from services import credits, spending
    who = dict(org_id=getattr(project, "org_id", ""), user_email=str(getattr(user, "email", "") or ""),
               project_short_id=str(getattr(project, "short_id", "") or ""))
    estimate = spending.TURN_USD * max(1, turns)
    if build:
        # the figure the review showed (`_build_estimate`); the gate's own typical build when it cannot be sized
        try:
            estimate = (await _build_estimate(db, project, modules))["usd"]
        except Exception:  # noqa: BLE001 — sizing never stops a build; the gate falls back to its own figure
            estimate = None
    await credits.gate(db, **who, estimate=estimate, turn=not build)
    return await credits.headroom(db, **who)


def _acting_with(work: Any, actor: dict | None) -> Any:
    """`work`, run as `actor` ({"user": email, "org": id}): every usage row it
    writes names them (`build_usage.acting`). The executor's thread does not
    inherit the request's context, so it is set inside the call. With a
    `job`, the work is that job's (`jobs.working`): its row says running,
    then done or failed."""
    if not actor:
        return work
    from services import jobs
    from services.build_usage import acting, run_budget

    def run() -> Any:
        with acting(user=str(actor.get("user") or ""), org=str(actor.get("org") or "")), \
                run_budget(actor.get("ceiling")), jobs.working(actor.get("job")):
            return work()
    return run


def _actor_of(user: Any, project: Any, ceiling: float | None = None) -> dict:
    """Who the work is for, and the most it may spend (`_spend_gate`)."""
    return {"user": str(getattr(user, "email", "") or ""), "org": str(getattr(project, "org_id", "") or ""),
            "ceiling": ceiling}


def _acting_as(work: Any, user: Any, project: Any, ceiling: float | None = None, job: str | None = None) -> Any:
    return _acting_with(work, {**_actor_of(user, project, ceiling), "job": job})


def _request_args(req: Any, *drop: str) -> dict:
    """What a job keeps of its request: its own fields, less the bulky ones
    the Blueprint already holds (the documents, the recent history)."""
    try:
        return req.model_dump(exclude=set(drop))
    except Exception:  # noqa: BLE001 — a request that cannot be dumped is kept by its message
        return {"message": str(getattr(req, "message", "") or getattr(req, "description", ""))}


def _output_dir(project: Any) -> Path:
    """Where this project's application lives.

    `create_project` makes output/<short-id>, git-initialises it and records
    it on the row; generation derived output/<uuid> instead and wrote there.
    Every project therefore had two directories — an empty git repo the
    product knows about, and the actual application it does not — and
    export_service and git_service both operate on the recorded one. Export
    would have shipped an empty repository.

    The row wins. `project_root` remains the fallback for rows created before
    output_dir was populated, and it validates the id against traversal.
    """
    recorded = getattr(project, "output_dir", None)
    if recorded:
        return Path(recorded)
    return project_root(str(project.id))






def _with_evidence(req: "BlueprintGenerateRequest") -> str:
    """The description, plus whatever the user uploaded.

    Appended rather than carried separately because §5 asks for one engine
    with several ways of expressing intent — a second field would mean a
    second path through every agent that reads the brief. The requirements
    agent already extracts requirements from prose; a specification is prose
    the user did not have to retype.

    Labelled, so the agent can tell what the person said from what a document
    said. An unlabelled concatenation makes a 40-page spec look like it was
    typed into a chat box, and the agent weights it accordingly.
    """
    blocks = [t.strip() for t in (req.evidence or []) if t and t.strip()]
    if not blocks:
        return req.description
    parts = [req.description, "", "SUPPLIED DOCUMENTS — the user provided these "
             "rather than typing them. Treat them as requirements evidence "
             "(\u00a714), not as conversation:"]
    for i, block in enumerate(blocks, start=1):
        parts.append(f"\n--- document {i} ---\n{block}")
    return "\n".join(parts)


@router.post("/api/projects/{project_id}/generate/blueprint")
async def generate_via_blueprint(
    project_id: uuid.UUID,
    req: BlueprintGenerateRequest,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Generate an application through the Blueprint engine, streaming progress."""
    project = await get_project_with_auth(project_id, user, db)
    # Defining what to build is changing the app; running the build is building it.
    await require_permission(user, project.org_id, "app.build" if (req.approved and not req.define_only) else "app.edit",
                             db, project=project)
    ceiling = await _spend_gate(db, project, user, build=bool(req.approved and not req.define_only), turns=3,
                                modules=getattr(req, "modules", None))

    from services.blueprint.executors import (
        RunUsage, make_executor, tiered_router)
    from services.blueprint.observer import anthropic_observer
    from services.blueprint.orchestrator import (
        DAG, completed_nodes, levels, run, nodes_recorded_done)
    from services.blueprint.service import BlueprintService
    from services.smith.smith import domain_nodes

    try:
        output_dir = _output_dir(project)
    except ValueError as exc:  # pragma: no cover - defensive
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    output_dir.mkdir(parents=True, exist_ok=True)
    _adopt_design_references(output_dir, str(project_id))
    await _adopt_brand_language(output_dir, project, db)
    # The application is projected beside the Blueprint it comes from, so a
    # later incremental change has somewhere to write. A projection with no
    # app root blocks, and takes every node that depends on it.
    app_root = str(output_dir / "app")

    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def emit(event: str, data: dict) -> None:
        """Push an event from the worker thread into the loop's queue.

        ``Queue.put_nowait`` is not thread-safe. Called directly from the
        executor thread it appends without ever waking the loop, so the
        consumer stays blocked on ``get()`` and every event arrives at once
        when the future resolves — which is what happened: ninety seconds of
        keep-alive pings, then the whole run's progress in a single burst.
        ``call_soon_threadsafe`` is what actually crosses the boundary.
        """
        loop.call_soon_threadsafe(
            queue.put_nowait, {"event": event, "data": json.dumps(data)}
        )
        # Also record it where a client that is NOT holding this stream can
        # find it. See services/run_registry.
        run_registry.note(str(project_id), event, data)

    run_registry.begin(str(project_id), phase="build", output_dir=output_dir)
    # ON RECORD BEFORE IT STARTS, so a restart finds it (`services.jobs`).
    from services import jobs
    job = await jobs.open(project_id=project_id, kind="build", args=_request_args(req, "evidence"),
                          actor=_actor_of(user, project, ceiling))

    async def generate() -> None:

        def work() -> dict:
            # Resume if there is something to resume. Creating unconditionally
            # meant a second POST wiped the first Blueprint — with it the
            # recorded decisions, the change history, and the stable ids every
            # projected file is keyed to. The CLI has always resumed; the
            # endpoint did not, which made clicking generate twice destructive.
            existing = output_dir / ".forge" / "blueprint" / "current.json"
            resumed = existing.is_file() and not req.fresh
            if resumed:
                svc = BlueprintService.load(output_dir=str(output_dir))
                # A resumed Blueprint keeps its own description unless this
                # request restates it; the request is the newer intent.
                #
                # It belongs on `application`, not `product` — `product` holds
                # objectives, personas, terminology and capabilities and admits
                # nothing else. Writing it to the wrong section poisoned the
                # document with a field the contract refuses, and every resumed
                # run then failed on the first validate: the requirements node
                # died and all twenty-one behind it were skipped.
                if req.description:
                    svc.doc.setdefault("application", {})["description"] = req.description
                    svc.validate()   # never persist a document that will not load
                    svc.save()
            else:
                svc = BlueprintService.create(
                    output_dir=str(output_dir),
                    app_id=str(project_id),
                    name=getattr(project, "name", "") or "Application",
                    domain=req.domain or "unknown",
                    description=_with_evidence(req),
                )

            from services.blueprint.plan_forecast import forecast

            definition = domain_nodes()
            plan = [k for lvl in levels() for k in lvl]
            awaiting = req.define_only or not req.approved
            if awaiting:
                # §25 — stop at the definition and wait to be accepted. The
                # definition is two calls; what follows is a dozen or more, so
                # the checkpoint costs almost nothing and saves the case where
                # the understanding was wrong.
                plan = definition

            # Resume means continue, not redo. Without this the endpoint
            # re-executed all 22 nodes against a document that was already
            # fourteen nodes in: it paid for them twice and, because a re-run
            # appends to a section rather than replacing it, came back with 39
            # requirements and 34 pages where the first pass had 31 and 30.
            # `fresh` remains the escape hatch for starting over.
            already: set[str] = set()
            if resumed:
                already = completed_nodes(svc.doc, confirmed=nodes_recorded_done(output_dir) or None)
                plan = [k for k in plan if k not in already]

            emit("plan", _plan_event(plan, already, awaiting and not req.approved))

            # A single client rather than a router: per-node model choice is a
            # tuning decision, and defaulting every node to one model keeps the
            # first wiring honest about what it is doing.
            # Effort is per node: thinking bills as output, and a node filling
            # in a constrained shape does not need a frontier thinking budget.
            # The nodes everything downstream derives from stay at `high`.
            usage = RunUsage.for_app(svc)
            router = tiered_router()
            executor = make_executor(svc, router, usage=usage)
            # §73 — the observer judges each node as it lands and sends what
            # is incomplete back to its author before dependents run. Its
            # spend is in the same ledger, under observer:<node>.
            watcher = anthropic_observer(router, usage=usage)
            # Progress is read off the run ledger — the account the
            # orchestrator keeps anyway — rather than counted around the
            # executor. Counting calls marked a fan-out node done at its
            # first page, never saw the nodes that are services rather than
            # agent calls, and left a reloaded page with a count and no rows.
            progress = Progress(emit, total=len(plan))

            if not awaiting:
                # A BUILD CARRIES ON FROM THE BLUEPRINT'S OWN STATE, so a restart can
                # pick it up again (`jobs.recover`), and it runs in one of the
                # platform's build slots (`build_slots`).
                jobs.note_resume({"phase": "build", "app_name": getattr(project, "name", "") or ""})
            with (nullcontext() if awaiting else build_slots.held(emit)):
                report = run(svc, executor, plan=plan, commit=True,
                             user_request=req.description, app_root=app_root,
                             observer=progress, observer_agent=watcher)

            # §26 — what the finished application should contain, so the run
            # can be checked against the plan rather than only watched.
            counts = forecast(svc.doc)
            emit("forecast", counts)

            # What the run actually cost, per node — so the next question about
            # a bill is answered from the run rather than from prompt sizes.
            emit("usage", usage.summary())

            return {"resumed": resumed,
                    "awaitingApproval": awaiting and not req.approved,
                    "forecast": counts,
                    "report": _report_payload(report, svc.doc),
                    "version": svc.doc.get("version"),
                    "blueprint": str(svc.current_path)}

        try:
            emit("started", {"projectId": str(project_id),
                             "engine": "blueprint"})
            outcome = await loop.run_in_executor(_LONG_TURNS, _acting_as(work, user, project, ceiling, job))
            # COMMIT THE BUILT APP. The mainline generate path commits after a
            # build; this DAG path did not, so the app tree stayed untracked and
            # Smith's first change landed in an untracked working tree — its
            # ground-truth (git diff vs a baseline) saw no new modified path and
            # reported "nothing changed on disk" for a rename that had in fact
            # written the file. Commit here so the first change is detectable.
            if (req.approved and not req.define_only
                    and isinstance(outcome, dict)
                    and not outcome.get("awaitingApproval")):
                try:
                    from services.git_service import git_commit, git_init
                    # The project's git_init runs at CREATION, before this build
                    # made output_dir exist, so it no-ops and the app has no repo
                    # — then Smith's ground-truth (git status vs a baseline) reads
                    # every change as "nothing changed on disk". git init is
                    # idempotent, and output_dir exists now, so ensure the repo
                    # here before the baseline commit.
                    await git_init(str(output_dir))
                    await git_commit(
                        str(output_dir),
                        f"Initial generation: {(req.description or '')[:80]}",
                        actor="generator")
                except Exception:  # noqa: BLE001 — a failed commit must not fail the build
                    logger.warning("post-build git commit failed for %s",
                                   project_id, exc_info=True)
            emit("done", outcome)
        except Exception as exc:  # noqa: BLE001 - the client needs the reason
            logger.exception("blueprint generation failed for %s", project_id)
            emit("error", {"message": str(exc)})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def stream():
        task = asyncio.create_task(generate())
        # THE RUN OUTLIVES THE READER. This used to cancel on the way out, so
        # closing the tab, expiring a session or a dropped connection killed a
        # build that had already been paid for — and left a half-written
        # Blueprint with no error to explain it.
        #
        # The trade is that Stop no longer halts the work, only the watching.
        # A build that survives a network blip is worth more than one that can
        # be stopped by one, and stopping deserves an endpoint of its own
        # rather than a side effect of hanging up.
        _detach(task)
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    return EventSourceResponse(stream())


@router.get("/api/projects/{project_id}/smith/greeting")
async def smith_greeting(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """§107 step 1 — what Smith says before the user says anything.

    A project with no Blueprint yet is not an error here: "nothing yet" is one
    of the two things a greeting has to be able to say, and 404 would push the
    panel back onto the fixed sentence for exactly the case that sentence is
    right for — while giving it nothing for the case it is wrong for.

    Deterministic and cheap (§116): no model, no agents, no DAG. It reads the
    document and §94's state, so it is safe to call on every panel mount.
    """
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService
    from services.smith.greeting import greet
    from services.smith.clarification import select

    try:
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
        doc = svc.doc
    except (FileNotFoundError, ValueError):
        doc = {}

    # A PROJECT STARTED FROM A TEMPLATE opens on the one question that must be
    # settled first — the same two answers Smith's page offers, as buttons.
    from services import project_templates
    staged = project_templates.pending(str(_output_dir(project))) \
        if not project_templates.is_defined(doc or {}) else None
    if staged:
        facts = staged.get("summary") or {}
        counts = facts.get("counts") or {}
        held = project_templates.counted(counts, ("pages", "entities", "workflows"))
        return {
            "state": "DISCOVERY",
            "headline": f"Start from “{staged.get('name')}”",
            "detail": (f"This template holds {held}. " if held else "")
            + "Do you want the exact same app, or something like it but different? "
              "Nothing is built until you approve it.",
            "nextAct": "",
            "openers": [],
            "choices": ["The exact same app", "Something like it, but different"],
            "facts": {"named": False, "template": staged.get("name"), **counts},
        }

    g = greet(doc, open_questions=len(select(doc)) if doc else 0)
    return {
        "state": g.state,
        "headline": g.headline,
        "detail": g.detail,
        "nextAct": g.next_act,
        "openers": [{"kind": o.kind, "example": o.example} for o in g.openers],
        "choices": [],
        "facts": g.facts,
    }


@router.get("/api/projects/{project_id}/run")
async def read_run(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Whether a run is in flight for this project, and how far along.

    The panel rebuilds its progress from the SSE stream, so a reload during a
    build showed an idle project over a working DAG — the run was only ever
    visible to the client that started it. This is how a client that arrives
    late finds out there is something to wait for.

    Answers about THIS process only: the run is a detached task here, so if the
    process is gone the run is too, and reporting one would be a lie.
    """
    project = await get_project_with_auth(project_id, user, db)
    # THE LIVE PICTURE, FOR A PAGE THAT WAS RELOADED: its stream carried the address once, and a reload lost it.
    from services import live_view as _live
    _view = _live.active_for(_output_dir(project).name)
    _where = {"live": f"/api/live-view/{_view.token}"} if _view is not None else {}
    snap = run_registry.snapshot(str(project_id))
    if snap.get("active") or snap.get("status") not in (None, "idle"):
        return {**snap, **_where}
    # THIS WORKER NEVER SAW THE RUN. The registry is one process's memory
    # and the backend runs two; the ledger on disk is what every worker can
    # read. A run it shows as ended more than a couple of minutes ago is not
    # this visit's run — the same rule the registry keeps.
    ledger = run_registry.ledger_snapshot(_output_dir(project))
    if ledger and ledger.get("interrupted"):
        return _interrupted_turn(project, ledger)
    if ledger and (ledger.get("active") or (time.time() - float(ledger.get("endedAt") or 0)) < 120):
        return {**ledger, **_where}
    return {**snap, **_where}


def _interrupted_turn(project: Any, ledger: dict) -> dict:
    """A Smith turn whose process died: said once in the conversation, and
    closed in its ledger so it is said once.

    The person's message was left with no answer — the turn died with the
    worker, and nothing that lived on knew it had been asked (ihf6pjga,
    2026-10-05, two asks unanswered). Whichever poll finds the dead turn
    first claims it; the claim is a file only one process can create."""
    runs = _output_dir(project) / ".forge" / "runs"
    run_id = str(ledger.get("runId") or "")
    try:
        os.close(os.open(runs / f"{run_id}.noted", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        return ledger
    try:
        with (runs / f"{run_id}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": "run:crashed", "error": "its process went away",
                                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
    except OSError:
        pass
    _remember(asyncio.get_running_loop(), project.id, "assistant", str(ledger.get("error") or ""),
              {"status": "error"})
    return ledger


@router.post("/api/projects/{project_id}/build/stop")
async def stop_build(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The person pressed Stop. The build in flight ends at its next step
    and hands over what is built; the checks after a hand-over end at their
    next page. Before this, Stop only closed the stream that watched the
    work, and the work went on (forge-v3, 2026-10-10)."""
    project = await get_project_with_auth(project_id, user, db)
    await require_permission(user, project.org_id, "app.build", db, project=project)
    run_registry.request_stop(str(project_id), _output_dir(project))
    return {"stopping": True}


@router.get("/api/projects/{project_id}/looks/{page_id}/{attempt}/{name}")
async def read_look(
    project_id: uuid.UUID, page_id: str, attempt: int, name: str,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """A screenshot the build took of a page as it wrote it (`page_look`) —
    what the reviewer scored. Named parts only: a page id, a look number and
    `desktop` or `mobile`; nothing here walks a path."""
    from fastapi.responses import FileResponse

    project = await get_project_with_auth(project_id, user, db)
    if name not in ("desktop", "mobile") or not re.fullmatch(r"[A-Za-z0-9_-]+", page_id) or attempt < 1:
        raise HTTPException(status_code=404, detail="no such look")
    path = _output_dir(project) / ".forge" / "look" / page_id / f"look-{attempt}" / f"{name}.png"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no such look")
    return FileResponse(str(path), media_type="image/png")


@router.get("/api/projects/{project_id}/blueprint")
async def read_blueprint(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The Blueprint as it stands — §110's tree, and what §113 links against."""
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService

    try:
        # Same directory the generator writes to, or this reads a Blueprint
        # from a path nothing produces.
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
    except FileNotFoundError:
        raise HTTPException(status_code=404,
                            detail="no Blueprint for this project") from None
    return svc.doc


@router.get("/api/projects/{project_id}/flows")
async def read_flows(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The App Flow view: each flow as screens and the moves between them
    (`app_flows.graph`), with what in the flows names nothing."""
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.app_flows import flow_findings, graph
    from services.blueprint.service import BlueprintService

    try:
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
    except FileNotFoundError:
        raise HTTPException(status_code=404,
                            detail="no Blueprint for this project") from None
    # THE WHOLE MAP beside the flows: every screen, the menu, the links and
    # what is missing — the App Map view draws both on one canvas.
    from services.blueprint.app_map import app_map
    return {**graph(svc.doc), "findings": flow_findings(svc.doc), "map": app_map(svc.doc)}


@router.get("/api/projects/{project_id}/blueprint/history")
async def read_blueprint_history(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Build history: every recorded change to the application, newest first,
    and which earlier versions can be restored. A Blueprint application keeps
    its history here, not in git — its repository has no commits, so the old
    git-based list showed nothing but publishes."""
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService
    from services.smith.revert import history
    try:
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no Blueprint for this project") from None
    return history(svc)


class RestoreRequest(BaseModel):
    version: int


@router.post("/api/projects/{project_id}/blueprint/restore")
async def restore_blueprint_version(
    project_id: uuid.UUID,
    req: RestoreRequest,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bring the application back to how it stood at an earlier version and
    write it out again. Recorded as a change of its own, so it can be undone;
    the live app changes only when it is published again."""
    project = await get_project_with_auth(project_id, user, db)
    await require_permission(user, project.org_id, "app.edit", db, project=project)
    from services.blueprint.service import BlueprintService
    from services.smith.revert import restore_to
    from services.smith.section_change import SectionChangeError
    out_dir = _output_dir(project)
    try:
        svc = BlueprintService.load(output_dir=str(out_dir))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no Blueprint for this project") from None
    try:
        out = await asyncio.to_thread(restore_to, svc, int(req.version), app_root=str(Path(out_dir) / "app"))
    except SectionChangeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"restored": out["restored"], "version": out["version"]}


@router.get("/api/projects/{project_id}/gates")
async def read_gates(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The two reviews before a build, as the panel draws them: which one is
    open, the requirements grouped with what the last change moved, and the
    product model module by module (see `services.smith.gates`)."""
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService
    from services.smith import gates as _gates

    output_dir = _output_dir(project)
    try:
        svc = BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError:
        raise HTTPException(status_code=404,
                            detail="no Blueprint for this project") from None
    out = _gates.payload(svc.doc, output_dir)
    # What learning brings to the review: the app as Forge reads it, and learned questions.
    try:
        from platform_admin import is_super_admin
        from services.learning import knowledge as _knowledge

        out["learning"] = _knowledge.gate_view(output_dir, super_admin=is_super_admin(user))
        _knowledge.note_shown(output_dir, out["learning"], project_id=project.id,
                              org_id=getattr(project, "org_id", None))
    except Exception:  # noqa: BLE001 — the review stands without it
        logger.warning("[learning] gate view not read for %s", project_id, exc_info=True)
    return out


class ProfileCorrection(BaseModel):
    type: list[str] | None = None
    domain: list[str] | None = None
    users: list[str] | None = None
    traits: list[str] | None = None


@router.post("/api/projects/{project_id}/profile")
async def correct_profile(
    project_id: uuid.UUID,
    body: ProfileCorrection,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The person says what the app is, where Forge read it wrong. Kept over every later reading."""
    project = await get_project_with_auth(project_id, user, db)
    from platform_admin import is_super_admin
    from services.learning import knowledge as _knowledge
    from services.learning import profiles as _profiles

    output_dir = _output_dir(project)
    change = {k: v for k, v in body.model_dump().items() if v is not None}
    if not change:
        raise HTTPException(status_code=422, detail="say what the app is: a type, domain, users or traits")
    await _profiles.correct(db, project, output_dir, change, by=user.id)
    await db.commit()
    try:
        await _knowledge.resolve(db, output_dir)
    except Exception:  # noqa: BLE001
        logger.warning("[learning] knowledge pack not rewritten for %s", project_id, exc_info=True)
    return _knowledge.gate_view(output_dir, super_admin=is_super_admin(user))


@router.get("/api/projects/{project_id}/blueprint/verification")
async def read_verification(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """§75 cross-artifact verification result for the whole application.

    DEFECT-I-01: the build runs the matrix but `apply_findings` only stamps
    per-artifact OUT_OF_SYNC status and the report itself was discarded — no
    endpoint exposed it, so 'was requirement X verified' had no answer. The
    matrix is deterministic, so compute it on demand from the on-disk Blueprint
    and surface the summary + findings + a per-requirement PASSED/FAILED roll-up.
    """
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService
    from services.blueprint.verification import verify, requirement_verdict
    try:
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no Blueprint for this project") from None
    report = verify(svc.doc)
    verdicts = []
    for r in (svc.doc.get("requirements") or []):
        rid = r.get("id") if isinstance(r, dict) else None
        if not rid:
            continue
        try:
            verdicts.append(requirement_verdict(svc.doc, rid))
        except Exception:  # noqa: BLE001 — one bad requirement must not 500 the roll-up
            verdicts.append({"requirement": rid, "result": "UNKNOWN"})
    passed = sum(1 for v in verdicts if v.get("result") == "PASSED")
    return {
        "summary": report.summary() if hasattr(report, "summary") else {},
        "findings": [f.__dict__ if hasattr(f, "__dict__") else f
                     for f in (getattr(report, "findings", []) or [])],
        "requirements": verdicts,
        "counts": {"total": len(verdicts), "passed": passed, "failed": len(verdicts) - passed},
    }


@router.get("/api/projects/{project_id}/blueprint/requirement/{requirement_id}")
async def read_requirement_trace(
    project_id: uuid.UUID,
    requirement_id: str,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Per-requirement PASSED/FAILED verdict + the §18 trace chain (REQ→FLOW→
    RULE→PAGE→API→ENTITY→TEST) and the files that implement it.

    DEFECT-I-05: the requirement ids and `code_intel.trace` exist but the runtime
    chat never queried them, so Smith wrongly claimed 'no requirement IDs'. This
    endpoint answers directly from the Blueprint.
    """
    project = await get_project_with_auth(project_id, user, db)
    from services.blueprint.service import BlueprintService
    from services.blueprint.verification import requirement_verdict
    from services.smith import code_intel
    try:
        svc = BlueprintService.load(output_dir=str(_output_dir(project)))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="no Blueprint for this project") from None
    ids = {str(r.get("id")) for r in (svc.doc.get("requirements") or []) if isinstance(r, dict)}
    if requirement_id not in ids:
        raise HTTPException(status_code=404,
                            detail=f"{requirement_id} is not a requirement in this Blueprint")
    verdict = requirement_verdict(svc.doc, requirement_id)
    try:
        trace = code_intel.trace(svc.doc, requirement_id)
        trace_out = trace.render() if hasattr(trace, "render") else (
            trace.__dict__ if hasattr(trace, "__dict__") else trace)
        files = list(getattr(trace, "files", []) or [])
    except Exception as e:  # noqa: BLE001
        logger.warning("trace failed for %s/%s: %s", project_id, requirement_id, e)
        trace_out, files = None, []
    return {"requirement": requirement_id, "verdict": verdict, "trace": trace_out, "files": files}


class SmithChatTurn(BaseModel):
    """One earlier turn, as the client has it."""

    role: str = "user"
    text: str = ""


class SmithChatRequest(BaseModel):
    """One turn of conversation, and the conversation it belongs to.

    IT USED TO BE ONE TURN AND NOTHING ELSE, and the docstring said so. §16
    has Smith ask rather than assume, so it asks "you want priority removed
    entirely — is that right?", and the next request arrives carrying the word
    "yes" and no question for it to be a yes to. Smith answered "your message
    just says yes, could you let me know what you'd like to change", which is
    the only honest reply available to a turn with no past.

    §8 makes conversation the first of Smith's four memory layers and nothing
    reads it — `smith_chat` persists no turn, so the server cannot recover
    what it asked a moment ago. The client has the transcript, so it sends it.
    That is transport, not storage: persisting turns server-side stays the
    right fix, and this stops clarifying questions being useless in the
    meantime.
    """

    message: str = Field(..., min_length=1)
    #: Recent turns, oldest first. Bounded by the client; a clarifying
    #: question and its answer are adjacent, so a short window is enough.
    history: list[SmithChatTurn] = Field(default_factory=list)
    source: str = "user"
    #: §25 — the definition has been seen and accepted, so build the rest.
    approved: bool = False
    #: §14 — the text of documents the person supplied rather than typed. It
    #: lived only on the legacy generate request, and the panel posts here: an
    #: attached specification was dropped at this door and the requirements
    #: were written from the one-line brief alone.
    #: Files attached to this turn (`/api/projects/{id}/attachments`). The
    #: requirements documents among them — a BRD, a PRD, as .docx, .pdf, .md
    #: or .txt — are read at upload; their text joins `evidence` here.
    attachment_ids: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    #: Which review an `approved` answers — `requirements` (lock them and work
    #: out the product model) or `product_model` (build). Empty means the
    #: review the application is waiting on, which is what an older panel
    #: that only knew one button meant.
    gate: str = ""
    #: The modules to build, when the person picked some at the product-model
    #: review. Absent means the whole application.
    modules: list[str] | None = None


def _attach_named_design(output_dir: Any, named: dict, emit) -> None:
    """Attach the design an opening brief named, now that a Blueprint exists.

    The same exchange `connect_figma` runs from a later message, without the
    later message: the token is resolved by NAME from the org's integrations
    or the environment, `treatAs` is recorded, and what was found is said.
    A failure is said too, as a question — a wrong link or a missing token is
    the user's to fix, and the definition stands either way.
    """
    from services.smith.figma_connect import FigmaConnectError, connect
    from services.smith.uxpilot_connect import (
        UxPilotConnectError, connect as connect_uxpilot,
    )

    try:
        if named.get("provider") == "uxpilot":
            out = connect_uxpilot(output_dir, uxpilot_ref=named["uxpilot_ref"],
                                  key_env=named["key_env"], treat_as=named["treat_as"])
        else:
            out = connect(output_dir, figma_url=named["figma_url"],
                          token_env=named["token_env"], treat_as=named["treat_as"])
        emit("message", {"text": out["summary"]})
    except (FigmaConnectError, UxPilotConnectError) as exc:
        emit("message", {"text": f"The design could not be attached: {exc}",
                         "status": "needs_user"})
    except Exception as exc:  # noqa: BLE001 — the definition stands
        logger.warning("[smith-chat] design attach failed: %s", exc)
        emit("message", {"text": f"The design could not be attached: {exc}",
                         "status": "needs_user"})




def _remember(loop: Any, project_id: Any, role: str, content: str,
              meta: dict | None = None, lock: Any = None) -> None:
    """Append one turn to the project's conversation, best effort.

    Fire-and-forget on the event loop: the turn is already streaming and a
    write that is slow, or a database that is briefly unavailable, must not
    hold up what the user is reading. A conversation with a hole in it is a
    smaller loss than a chat that stalls.

    ORDERED, THOUGH. `conversations` is read back by `seq`, a Postgres
    sequence, so display order is insert order — and two fire-and-forget
    writes race. A reloaded transcript showed "Let me define that first"
    above the answer that prompted it, which reads as Smith replying before
    it was asked. One lock per request restores the order without making the
    stream wait for the database.
    """
    if not (content or "").strip():
        return

    # §42: chat history is the first place a raw credential must not come to
    # rest. `understand_ask` already drops one out of the field the model
    # returns, so it never reaches the Blueprint or a reply — but the message
    # itself was stored exactly as typed, which put a pasted token on disk and
    # handed it back to every later turn through the history endpoint.
    from services.smith.secrets_scrub import scrub as _scrub
    content = _scrub(content)

    async def _write() -> None:
        try:
            if lock is not None:
                await lock.acquire()
            from database import async_session
            from models.project import Conversation, MessageRole, MessageType

            async with async_session() as sess:
                sess.add(Conversation(
                    project_id=project_id,
                    role=MessageRole(role),
                    content=content,
                    message_type=MessageType.chat,
                    metadata_=meta or {},
                ))
                await sess.commit()
        except Exception as exc:  # noqa: BLE001 — never fail a turn over memory
            logger.warning("[smith] could not remember a turn: %s", exc)
        finally:
            if lock is not None and lock.locked():
                lock.release()

    try:
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_write()))
    except Exception:  # noqa: BLE001
        pass


async def _adopt_skills(output_dir: Path, project: Any, db: AsyncSession) -> None:
    """The organisation's skills (what it turned on for every app, and the
    ones it added from GitHub) read into the project's `.forge/` on every
    turn, so Smith and the build agents see them without a database.
    Best-effort, in its own SAVEPOINT: never stops a turn."""
    org_id = getattr(project, "org_id", None)
    if org_id is None:
        return
    try:
        from services import features as _features
        from services import skills as owner_skills
        async with db.begin_nested():
            if not await _features.is_enabled(db, org_id, "skills"):
                # Switched off for this organisation: nothing it chose reaches Smith or the builders.
                owner_skills.write_org_snapshot(output_dir, [], [])
                owner_skills.mark_disabled(output_dir)
                return
            owner_skills.clear_disabled(output_dir)
            await owner_skills.adopt(output_dir, org_id, db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[smith-chat] skills not read for %s: %s", output_dir.name, exc)


async def _adopt_mcp_servers(output_dir: Path, project: Any, db: AsyncSession) -> None:
    """The organisation's MCP servers, read into the project on every turn:
    their tools for the step author and the contract
    (`.forge/mcp-servers.json`), their addresses for the app
    (`app/.env.local`). Nothing did this for a Blueprint app, so SnapIT's
    Firecrawl steps named no server and the app had none to match
    (2026-09-28). Best-effort: a server that is down never stops a turn."""
    org_id = getattr(project, "org_id", None)
    if org_id is None:
        return
    # Each read in its own SAVEPOINT (see `_adopt_brand_language`): one that fails
    # must not leave the shared transaction aborted for the next.
    try:
        from services.blueprint import mcp_catalog
        async with db.begin_nested():
            await mcp_catalog.refresh(output_dir, org_id, db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[smith-chat] MCP servers not read for %s: %s", output_dir.name, exc)
    if (output_dir / "app" / "package.json").is_file():
        try:
            from services.env_writer import write_env_local_from_platform
            async with db.begin_nested():
                await write_env_local_from_platform(output_dir, org_id, db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[smith-chat] app settings not written for %s: %s", output_dir.name, exc)


def _designated(project_id: Any) -> set[str]:
    """The attachments the person marked as design references."""
    from services import chat_attachments, design_reference
    try:
        return set(design_reference.read_design_references(chat_attachments.attachments_root(), str(project_id)))
    except Exception:  # noqa: BLE001 — no designation readable is none
        return set()


def _attached_documents(project_id: Any, attachment_ids: list[str]) -> list[dict]:
    """The requirements documents attached to a turn, as read at upload. A PDF
    the person marked as a DESIGN is not one: its pages go to the design agents
    as pictures (`_turn_attachments`), not its words to the requirements."""
    if not attachment_ids:
        return []
    from services import chat_attachments
    designs = _designated(project_id)
    try:
        return chat_attachments.document_texts(chat_attachments.attachments_root(), str(project_id),
                                               [a for a in attachment_ids if a not in designs])
    except Exception:  # noqa: BLE001 — a document that cannot be found is said below, never a lost turn
        logger.warning("[smith] attached documents could not be read", exc_info=True)
        return []


def _keep_documents(output_dir: str, attached: list[dict], evidence: list[str] | None) -> tuple[list[dict], list[str]]:
    """Store this turn's readable documents beside the Blueprint at once, and
    return them with the turn's evidence: every document on record, first
    arrived first, then whatever else the request carried."""
    from services.blueprint import documents as documents_mod
    readable = [d for d in attached if d.get("text")]
    if readable:
        documents_mod.store(output_dir, [_document_evidence(d) for d in readable])
    kept = documents_mod.texts(output_dir)
    return readable, kept + [e for e in (evidence or []) if e not in kept]


def _turn_attachments(project_id: Any, attachment_ids: list[str]) -> tuple[list[dict], str]:
    """What Smith is SHOWN this turn, and the line that says what each is for.

    The pictures attached to the message — and a PDF marked as a design — as
    `chat_attachments.locate` records (with their paths), so the turn puts them
    in front of the model and verbs like `set_logo` can take one. The builder
    chat stored and designated them and passed none on: Smith answered
    "make it look like this" without having seen "this" (2026-10-20).

    Each is said to be a design to follow or a picture of a problem, as the
    person marked it, because the same screenshot is direction in one message
    and a bug report in the next."""
    if not attachment_ids:
        return [], ""
    from services import chat_attachments
    try:
        found = chat_attachments.locate(chat_attachments.attachments_root(), str(project_id),
                                        list(attachment_ids))
    except Exception:  # noqa: BLE001 — a picture not found is a turn without it
        logger.warning("[smith] attached pictures could not be found", exc_info=True)
        return [], ""
    designs = _designated(project_id)
    shown, lines = [], []
    for rec in found:
        design = rec.get("id") in designs
        if rec.get("kind") == chat_attachments.KIND_IMAGE or (rec.get("kind") == chat_attachments.KIND_PDF and design):
            shown.append(rec)
            name = rec.get("filename") or "an attachment"
            lines.append(f"- {name}: " + ("a DESIGN REFERENCE — what the person wants the app to look like"
                                          if design else "a picture of what they mean — read it as evidence, "
                                          "not as a design to copy"))
    note = ("\n\nAttached with this message, and shown to you:\n" + "\n".join(lines)) if lines else ""
    return shown, note


def _document_about(doc: dict) -> str:
    """" (12 pages, transcribed from a scan)" — what a reader should know about
    where the text came from; a transcript may say [illegible]."""
    bits = [f"{doc['pages']} pages"] if doc.get("pages") else []
    if doc.get("transcribed"):
        bits.append("transcribed from a scan")
    return f" ({', '.join(bits)})" if bits else ""


def _document_evidence(doc: dict) -> str:
    """One attached document as the evidence block the definition reads."""
    return f"# {doc['filename']}{_document_about(doc)}\n\n{doc['text']}"


def _document_note(output_dir: str, docs: list[dict], *, late: bool = False) -> str:
    """For a turn on an application that exists: keep each readable document
    beside the Blueprint and tell Smith where it is, rather than putting forty
    pages into every step of the turn. Smith opens it with `read_file`.

    `late`: the requirements were written before the document arrived. The
    agents that read documents have already run and will not run again, so
    nothing in it reaches the application unless Smith carries it there — and
    whether to change agreed requirements is the person's call. Smith compares
    and offers; it does not rewrite unasked."""
    from services.blueprint import documents as documents_mod
    readable = [d for d in docs if d.get("text")]
    if not readable:
        return ""
    documents_mod.store(output_dir, [_document_evidence(d) for d in readable])
    _refresh_api_reference(output_dir)
    lines = []
    for d in readable:
        path = documents_mod.path_of(output_dir, _document_evidence(d))
        rel = f".forge/documents/{path.name}" if path else ".forge/documents/"
        lines.append(f"- {d['filename']}{_document_about(d)}: its text is at `{rel}`")
    note = ("\n\nThe person attached these documents with this message. Read the parts that bear on the "
            "ask with read_file before acting, and follow what they say:\n" + "\n".join(lines))
    if late:
        note += ("\n\nTHESE ARRIVED AFTER THE REQUIREMENTS WERE WRITTEN, so nothing in them is in the "
                 "application yet. Unless the message already says what to do with them, read them against "
                 "the requirements and the outside systems on record, and tell the person what they add "
                 "(requirements, outside systems or APIs, rules) and what they contradict, each in a line. "
                 "Then offer, as options, to bring them in — all of it, or the parts they choose — and "
                 "change nothing until they say.")
    return note


def _refresh_api_reference(output_dir: str) -> None:
    """A document that arrives after the build may be the manual for an outside
    system the application already calls; `api_reference` is written during
    the build, so without this the step author never sees it. Rewrites only a
    system whose material changed (`api_reference.write` keeps the rest)."""
    from services.blueprint import api_reference
    from services.blueprint.service import BlueprintService
    try:
        doc = BlueprintService.load(output_dir=output_dir).doc
        if any(api_reference.called_by_http(i) for i in api_reference._live(doc.get("integrations"))):
            api_reference.write(output_dir, doc)
    except Exception:  # noqa: BLE001 — the reference is help for the author, never the turn
        logger.warning("[api-reference] not refreshed for %s", output_dir, exc_info=True)


@router.post("/api/projects/{project_id}/smith/chat")
async def smith_chat(
    project_id: uuid.UUID,
    req: SmithChatRequest,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """§6 — Smith decides what to do, says so, and does it. One stream.

    The routing used to live in the panel: it decided whether a message was a
    first build, whether to consult the architect, and whether a verdict should
    start the DAG. §6 makes Smith the Engineering Manager — "delegate
    implementation tasks, monitor agent execution" — and that logic sat in a
    React component, where a second client would have to reimplement it and the
    two would drift.

    So the decision moves here and the panel renders what arrives. Smith emits
    `message` for what it is doing, `asked` when §16 says ask first, and the
    generator's own events — plan, node:start, node:done, forecast, usage —
    when it runs the DAG. One protocol, so the client needs no rules of its own.

    §116 keeps the lifecycle deterministic: Smith INVOKES `run()`, it never
    chooses the node order. §28's graph stays authoritative.
    """
    project = await get_project_with_auth(project_id, user, db)
    await require_permission(user, project.org_id, "app.edit", db, project=project)
    if getattr(req, "approved", False):
        # An approved message starts the build itself: that is building, not only talking.
        await require_permission(user, project.org_id, "app.build", db, project=project)
    ceiling = await _spend_gate(db, project, user, build=bool(getattr(req, "approved", False)),
                                modules=getattr(req, "modules", None))

    from services.blueprint.executors import (
        RunUsage, make_executor, tiered_router)
    from services.blueprint.orchestrator import (
        DAG, completed_nodes, levels, run, nodes_recorded_done)
    from services.blueprint.service import BlueprintService
    from services.smith.smith import domain_nodes
    from services.blueprint.plan_forecast import forecast
    from services.smith_chat_v2 import ChatV2Request, handle_chat_v2

    output_dir, app_root = await prepare_project_tree(project, db, person_id=getattr(user, "id", None))

    # THE DOCUMENTS ATTACHED TO THIS TURN. A BRD or PRD, read at upload, joins
    # the evidence the definition reads — the same path a document supplied on
    # the new-app page takes — so the requirements cite it as `document N`.
    attached_docs = _attached_documents(project_id, list(getattr(req, "attachment_ids", None) or []))
    shown_files, shown_note = _turn_attachments(project_id, list(getattr(req, "attachment_ids", None) or []))
    # KEPT FROM THE MOMENT THEY ARRIVE. A document used to be stored only by
    # the turn that wrote the definition, so one attached to a turn Smith
    # answered with a question — the usual first turn — was gone by the next:
    # an API manual sent first and a BRD after defined the app from the BRD
    # alone (2026-10-20). Every document on record goes with every turn's
    # evidence until the definition exists.
    readable_docs, req.evidence = _keep_documents(str(output_dir), attached_docs, req.evidence)

    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()

    # WHAT THIS TURN ACTUALLY DID, for the line logged when it ends.
    #
    # A turn that produces no assistant message leaves no trace anywhere:
    # `_remember` drops empty content deliberately, `work()` logs nothing on
    # the way out, and a run that never starts writes no ledger. So a turn that
    # answered and a turn that vanished look identical afterwards — one arrived
    # at 16:22, made four model calls, wrote nothing, and cost twenty minutes
    # of archaeology to NOT explain.
    said: dict[str, Any] = {"events": 0, "messages": 0, "chars": 0,
                            "status": "", "ran": False}

    def emit(event: str, data: dict) -> None:
        said["events"] += 1
        if event == "message":
            said["messages"] += 1
            said["chars"] += len(str(data.get("text") or ""))
            said["status"] = str(data.get("status") or said["status"])
            if data.get("intent"):
                said["intent"] = data.get("intent")
        elif event == "plan":
            said["ran"] = True
        loop.call_soon_threadsafe(
            queue.put_nowait, {"event": event, "data": json.dumps(data)})
        # §8 LAYER 1, WRITTEN DOWN. Smith's conversation memory had no store:
        # every turn was streamed to whoever was watching and then gone, so the
        # panel opened blank on a project with a long history, and Smith could
        # not recall the question it had asked a moment earlier. The client was
        # carrying the whole transcript because nothing else did.
        #
        # Only what Smith SAID. `node:start`, `usage` and the rest are a run's
        # telemetry, replayed from the Blueprint and its report; keeping them
        # here would make the transcript unreadable to reconstruct a progress
        # bar nobody is watching any more.
        if event == "message":
            _remember(loop, project_id, "assistant", str(data.get("text") or ""),
                      {k: v for k, v in data.items()
                       if k in ("options", "diffSummary", "status", "intent", "secret", "paymentChoice")
                       and v},
                      lock=memory_lock)
        # The telemetry is still not written to the transcript — it would make
        # the conversation unreadable. It goes to the run registry instead, so
        # a page that loads mid-run can rebuild the progress bar without the
        # stream that produced it. `review` is the exception: it is a live view
        # of Smith looking at the render, carrying full-page screenshots as data
        # URIs, and persisting those would bloat the registry for a window that
        # only means anything while the review is happening. Streamed, not kept.
        if event != "review":
            run_registry.note(str(project_id), event, data)

    # One per request: turns from this conversation queue behind each other
    # and nothing else waits on them.
    memory_lock = asyncio.Lock()
    _remember(loop, project_id, "user", req.message, lock=memory_lock)
    for _d in attached_docs:
        if _d.get("text"):
            emit("thought", {"text": f"Read {_d['filename']}{_document_about(_d)}"
                             + (" — long, so only its first part was kept" if _d.get("truncated") else "") + ".",
                             "kind": "reasoning", "node": ""})
        else:
            emit("message", {"text": f"{_d.get('unreadable') or 'I could not read ' + _d['filename'] + '.'} "
                                     "I have gone on without it."})

    # `approved` is the difference between defining and building, and it is
    # what the panel needs to word the wait correctly.
    run_registry.begin(str(project_id),
                       phase="build" if req.approved else "define", output_dir=output_dir)
    # ON RECORD BEFORE IT STARTS, so a restart finds it (`services.jobs`).
    from services import jobs
    job = await jobs.open(project_id=project_id, kind="turn", args=_request_args(req, "history", "evidence"),
                          actor=_actor_of(user, project, ceiling))

    def _after_turn(result: Any) -> None:
        """A build that handed over an application starts its checks here —
        after `done`, outside the turn, so the panel is free and the person
        can use the app while every page, route, process and rule is tried
        and the reds are fixed (`fix_to_green`)."""
        checks = result.get("checks") if isinstance(result, dict) else None
        if not isinstance(checks, dict) or not checks.get("pending"):
            return

        async def settings_then_checks() -> None:
            # THE ORGANISATION'S SETTINGS REACH THE NEW APP FIRST: its payment
            # gateways' test keys, its integrations, its MCP servers. They were
            # written only at the start of a later Smith turn, so a freshly
            # built app's preview had no gateway keys and took payments through
            # the stand-in (Zenith Yoga, 2026-11-11) — and its checks ran on it.
            try:
                from database import async_session
                from services.env_writer import write_env_local_from_platform
                async with async_session() as sess:
                    await write_env_local_from_platform(Path(checks["output_dir"]), project.org_id, sess)
            except Exception:  # noqa: BLE001 — the next turn writes them; the checks still run
                logger.warning("[smith-chat] the new app's settings were not written for %s", project_id,
                               exc_info=True)
            _start_checks(loop, str(project_id), checks["output_dir"], checks["app_root"],
                          memory_lock=memory_lock, app_name=getattr(project, "name", "") or "",
                          actor=_actor_of(user, project, ceiling))
        asyncio.ensure_future(settings_then_checks())

    async def turn() -> None:

        def work() -> dict:
            existing = output_dir / ".forge" / "blueprint" / "current.json"
            svc = None
            defined = False
            if existing.is_file():
                svc = BlueprintService.load(output_dir=str(output_dir))
                # WHETHER THERE IS ANYTHING TO REASON OVER, which is not the
                # same as whether anything is built. This asked for `pages`,
                # so between the define run and approval — the window where
                # §25 is explicitly inviting the user to talk — every message
                # bypassed the architect and was treated as a fresh brief.
                #
                # Asking "is it going to store the data into a database?" at
                # the approval gate re-ran define, reported "2 stages already
                # complete", and showed the gate again. The answer was sitting
                # in the requirements the run had just written; Smith was
                # never given the chance to read them.
                #
                # A definition is enough to reason over. The DAG stays the
                # only thing that builds: an intent chat_v2 will not serve
                # comes back `handoff` or `not_enabled` and falls through to
                # it below, which is exactly what used to happen immediately.
                defined = bool(svc.doc.get("requirements")
                               or svc.doc.get("pages"))

            # GOOGLE MAPS KEY: "saved" (the box stored it; this turn's start already copied it into the app). Those are the
            # panel's own words, recognised only after Smith's ask (`maps_key`), and they need no definition: the ask can come
            # with the very first plan. The ask has no answer buttons on purpose: a second open question beside the platform
            # question made the page send both answers as one reply, which read as neither.
            _chat_so_far = [(t.role, t.text) for t in req.history if t.text]
            # THE ONE-TAP ANSWER to "was that a fix, or a new idea?" (services.learning.iterations):
            # recognised only right after the question, recorded, and not a brief to reason about.
            from services.learning import iterations as _iterations
            _sort_answer = _iterations.answer_in(req.message, _chat_so_far)
            if _sort_answer:
                _iterations.take_answer(output_dir, _sort_answer, project_id=project_id)
                emit("message", {"text": _iterations.THANKS, "status": "reported"})
                return {"status": "reported"}
            if maps_key.key_saved_in(req.message, _chat_so_far):
                emit("message", {"text": maps_key.SAVED_TEXT, "status": "reported"})
                return {"status": "reported"}

            # DEFECT-STATUS-VERB: a typed `status` is a COMMAND, not a brief to
            # reason about. Answer it deterministically from the Blueprint and
            # return — it must NEVER fall through and trigger a define (which it
            # did, because this handler had no verb parsing at all).
            # A YES TO SMITH'S OFFER IS THAT OFFER. Smith ended with "Say
            # “carry on” and I will keep at it"; the person said "Go ahead";
            # it was read as a build consent and answered "It is already
            # built… what would you like to do?" (pcn4owv7, 2026-10-15 05:36).
            if _yes_to_a_carry_on_offer(req.history, req.message):
                req.message = "carry on"
            # A BUILD THAT STOPPED SHORT IS PICKED UP, NOT POINTED AT. "continue",
            # "resume", "rerun", "Build app" after a build whose process went
            # away or whose step failed got the card to press, a canned "press
            # Approve and build", a tool loop inventing a change, or nothing
            # at all (fyuhs16i, qpqhdugb, 97l5iqsp, grpz7rl5, 23libgx8,
            # fnocleub, 20nhpelj, 2026-10). The ledger says where it stopped;
            # say that, then run the same phase again from the definition.
            from services.smith import plan as _plan_mod
            dead = run_registry.dead_build(output_dir) if _asks_to_carry_on(req.message) else None
            if dead is not None and not _plan_mod.peek(output_dir) and not req.approved:
                emit("message", {"text": run_registry.stopped_line(dead)
                                 + " Starting it again from the definition now; what was already "
                                   "built is kept.", "status": "reported"})
                _phase = str(dead.get("phase") or "") or "build"
                return _run_dag(str(output_dir), app_root, "", approved=_phase == "build", emit=emit,
                                app_name=getattr(project, "name", "") or "", phase=_phase)
            verb = _lifecycle_verb(req.message)
            if verb == "status":
                emit("message", {"text": _status_report(svc.doc if svc else {}, output_dir),
                                 "status": "reported"})
                return {"status": "reported"}
            # THE WHOLE LIST. "Fix the remaining issues", "review and fix",
            # "check the app again", or a yes to the checks' own offer: the
            # checks run again and every red is worked, not one.
            if svc is not None and defined and _is_built(output_dir) \
                    and _wants_the_whole_list(req.message, req.history):
                return _fix_everything(output_dir, app_root, emit)
            # THE OTHER LIFECYCLE WORDS, ANSWERED WHERE THEY ARE TYPED. They
            # were declared in `_LIFECYCLE_VERBS` and handled nowhere, so the
            # architect took them as changes to reason about.
            if verb == "preview":
                emit("message", {"text": _preview_report(svc.doc if svc else {}, output_dir),
                                 "status": "reported"})
                return {"status": "reported"}
            if verb == "export":
                emit("message", {"text": _export_report(output_dir), "status": "reported"})
                return {"status": "reported"}
            if verb == "deploy":
                emit("message", {"text": _deploy_refusal(), "status": "needs_user"})
                return {"status": "needs_user"}
            if verb == "help":
                # ONE LIST, NOT THE MODEL'S RECOLLECTION OF ONE. See
                # services.smith.capabilities: the answer built from the verb
                # table alone left out `verify & fix` and every lifecycle
                # command, which are not verbs.
                from services.smith.capabilities import summary as _capabilities
                emit("message", {"text": _capabilities(), "status": "reported"})
                return {"status": "reported"}

            # DEFECT-I-05: 'Trace REQ-001' is a question with a determinate
            # answer — the requirement's text, verdict and the ids that cite it,
            # all in the Blueprint. Answer it here rather than let the model
            # deny the id exists. Only fires on a defined project that actually
            # has the requirements to trace.
            if svc is not None:
                asked_req = _requirement_query(req.message)
                if asked_req:
                    emit("message", {"text": _requirement_report(svc.doc, asked_req),
                                     "status": "reported"})
                    return {"status": "reported"}

            # DEFECT-B-03: 'Why did you decide X?' is a question the Blueprint
            # can answer — the decision log and the requirements both record the
            # reasoning. Cite it here rather than let the model treat the
            # question as an edit ('which screen should I change?'). Only fires
            # on a confident match; otherwise the model answers.
            if svc is not None:
                cited = _cite_from_blueprint(svc.doc, req.message)
                if cited:
                    emit("message", {"text": cited, "status": "reported"})
                    return {"status": "reported"}

            # DEFECT-F-07 was an integration ask met with an interview about
            # sync direction for a capability that does not exist. The answer
            # then was a phrase list that refused anything naming an outside
            # system. Two verbs answer it now, and which one depends on
            # whether there is an adapter: `connect_service` CONNECTS the
            # outbound email — the service is recorded, the app is projected
            # to send through it, and the owner sets the key on the platform —
            # while `add_integration` DECLARES anything else with the names of
            # the secrets it would need and says plainly that nothing is
            # wired. A declaration that looked like a connection was the whole
            # of "the confirmation email never came".

            # WHOSE DESIGN LANGUAGE — the offer, and the answer to it. Read
            # once per turn from what was adopted beside the Blueprint rather
            # than from the database, so the gate asks about exactly the
            # language the build would use. None when the organisation never
            # finished discovery, which is when nobody is asked at all.
            _offer = _design_language_offer(output_dir) if svc is not None else None

            # THE ANSWER IS A COMMAND, like the approval it stands in for. The
            # option was clicked on the card Smith showed at the gate, so it
            # arrives as an ordinary message and must not be reasoned about —
            # `answer_in` recognises it only when the immediately preceding
            # turn was the question itself, which is what keeps the company's
            # name in a normal sentence from deciding anything.
            if svc is not None:
                _answer = design_language.answer_in(
                    req.message,
                    [(t.role, t.text) for t in req.history if t.text],
                    (_offer or ("", ""))[0])
                if _answer:
                    emit("message", {
                        "text": design_language.record(
                            svc, _answer,
                            company_name=(_offer or ("", ""))[0])})
                    return _run_dag(str(output_dir), app_root, req.message,
                                    approved=True, emit=emit,
                                    app_name=getattr(project, "name", "") or "")

            # WHO DESIGNS THE SCREENS — the answer, and the key that goes with UX Pilot. Both are
            # commands like the design-language answer above: the option or the "key saved" line
            # arrives as an ordinary message and is recognised only when the turn before it was
            # the question (`answer_in`, `key_saved_in`), so these words in a sentence decide
            # nothing. Nothing here carries the key: the panel stores it straight to the
            # organisation's integrations and says only that it did.
            if svc is not None:
                _history = [(t.role, t.text) for t in req.history if t.text]

                # FIGMA: the link to the design, or the way forward after its coverage check. Both
                # are recognised only by the turn before them (`figma_gate.link_in` / `choice_in`),
                # and the token never travels here: the panel stored it before sending the link.
                _figma_link = ui_figma_gate.link_in(req.message, _history)
                _figma_choice = "" if _figma_link else ui_figma_gate.choice_in(req.message, _history)
                if _figma_link or _figma_choice:
                    if _figma_link or _figma_choice == "update":
                        emit("message", {"text": "Reading your Figma design and checking it against "
                                                 "the requirements…", "status": "reported"})
                    elif _figma_choice == "check":
                        emit("message", {"text": "Checking your Figma design against the requirements…",
                                         "status": "reported"})
                    _figma = ui_figma_gate.handle(svc, output_dir, link=_figma_link, choice=_figma_choice)
                    emit("message", _figma.message)
                    if not _figma.proceed:
                        return {"status": "asked"}
                    return _run_dag(str(output_dir), app_root, "",
                                    approved=True, emit=emit,
                                    app_name=getattr(project, "name", "") or "",
                                    modules=_modules_picked(output_dir))

                _designer = ui_designer.answer_in(req.message, _history)
                _key_saved = (not _designer) and ui_designer.key_saved_in(req.message, _history)
                if _designer or _key_saved:
                    _said = ui_designer.record(svc, _designer) if _designer else ""
                    # Figma chosen when a design was already named in the brief: it is connected
                    # but nobody has checked it against the requirements, so that happens now.
                    if _designer == ui_designer.FIGMA and ui_figma_gate.unchecked(svc.doc, output_dir):
                        if _said:
                            emit("message", {"text": _said})
                        emit("message", {"text": "Checking your Figma design against the requirements…",
                                         "status": "reported"})
                        _figma = ui_figma_gate.handle(svc, output_dir)
                        emit("message", _figma.message)
                        if not _figma.proceed:
                            return {"status": "asked"}
                        return _run_dag(str(output_dir), app_root, "",
                                        approved=True, emit=emit,
                                        app_name=getattr(project, "name", "") or "",
                                        modules=_modules_picked(output_dir))
                    _stop = ui_designer.gate(svc.doc, output_dir)
                    if _stop is not None:
                        emit("message", _stop)
                        return {"status": "asked"}
                    emit("message", {"text": _said or "Key saved. Building now."})
                    return _run_dag(str(output_dir), app_root, "",
                                    approved=True, emit=emit,
                                    app_name=getattr(project, "name", "") or "",
                                    modules=_modules_picked(output_dir))

            # AN APPROVAL IS A COMMAND, NOT A MESSAGE TO REASON ABOUT. §25's
            # gate is answered by pressing the button, and the answer means
            # build — there is nothing to clarify and nothing to ask back.
            #
            # Routing it through the architect made the gate unreachable once a
            # definition existed: chat_v2 handles every message, hands off only
            # on `handoff`/`not_enabled`, and a clarifying question ends the
            # turn. So the definition was written, the gate was shown, and
            # pressing approve started a conversation instead of a build.
            # ALREADY ANSWERED, EARLIER. The clarifier offers the company's
            # own palette on its colour question, which is the first and most
            # natural moment to ask. Somebody who took it there has decided —
            # putting the same question to them again at the gate, in
            # different words, is the product forgetting what it was told.
            if svc is not None and _offer is not None \
                    and not design_language.chosen(svc.doc) \
                    and design_language.chose_company_earlier(
                        [(t.role, t.text) for t in req.history if t.text]
                        + [("user", req.message)], _offer[0]):
                design_language.record(
                    svc, design_language.COMPANY, company_name=_offer[0],
                    reason="Chosen from the palette question while defining.")

            # WHICH REVIEW THE APPLICATION IS WAITING ON (services.smith.gates):
            # the requirements, then the product model. An approval answers the
            # one it names, or the one that is open.
            from services.smith import gates as _gates
            _gate = _gates.current(svc.doc, output_dir) if svc is not None else None
            if req.approved and svc is not None \
                    and (req.gate or _gate) == _gates.REQUIREMENTS:
                return _approve_requirements(str(output_dir), app_root, emit=emit,
                                             app_name=getattr(project, "name", "") or "",
                                             message=req.message)

            if req.approved:
                # ONE QUESTION FIRST, AND ONLY WHEN THERE IS SOMETHING TO ASK
                # ABOUT. Both nodes that consume the answer run inside the
                # build below, so it has to be settled before `_run_dag`. A
                # two-option question with an empty option is an obstacle in
                # front of a build rather than a choice, which is why this is
                # gated on the organisation having a language at all.
                if _offer is not None \
                        and design_language.undecided(svc.doc, available=True):
                    name, summary = _offer
                    emit("message", {
                        "text": design_language.question(name, summary=summary),
                        "options": design_language.options(name),
                        "status": "asked"})
                    return {"status": "asked"}

                # (How it takes money is asked in `_run_dag`, for every door a build comes through.)

                # VERIFICATION IS THE USER'S CALL, NOT AN AUTOMATIC COST. `_run_dag`
                # offers it beside the completion line for every approved build
                # (see there), so a build that outran its turn still delivers the
                # offer. The review runs on the next turn, only if the user takes
                # it (see `_is_verify_consent`).
                # A review's button is a decision, not more brief.
                # `documents=`: an approved first build keeps its evidence too.
                built = _run_dag(str(output_dir), app_root,
                                 "" if req.gate else req.message,
                                 approved=True, emit=emit,
                                 app_name=getattr(project, "name", "") or "",
                                 documents=req.evidence,
                                 modules=getattr(req, "modules", None))
                return built

            # "BUILD IT" IS A DOOR, NOT A SIGNPOST. Typed by a layman it was
            # answered with a description of a card to press, which is the
            # answer a machine gives. The gate is not bypassed: this records
            # the approval the same way the card does, so a definition changed
            # since the last approval is still refused as stale — the refusal
            # just happens after the click rather than instead of it.
            # A YES TO SMITH'S OWN QUESTION IS SMITH'S. Med Tracker's tester
            # asked to remove a field; Smith showed what that takes and asked
            # "Shall I go ahead?"; "Go ahead" is also a build consent, so it
            # was answered here — "It is already built … nothing has changed"
            # — and the removal never ran. Three times (2026-09-29).
            _answers_smith = _smith_is_waiting(output_dir, req.message)
            _guard_answer = None if _answers_smith else _rebuild_guard_answer(req.message, svc.doc if svc is not None else {})
            if _guard_answer is not None:
                emit("message", {"text": _guard_answer, "status": "reported"})
                return {"status": "reported"}
            if not _answers_smith and _gate == _gates.REQUIREMENTS and (_is_build_consent(req.message)
                                                 or _is_gate_consent(req.message)):
                # "Go" said at the requirements review is yes to THEM — the
                # product model is worked out next, and nothing is built
                # until the person has seen that too.
                return _approve_requirements(str(output_dir), app_root, emit=emit,
                                             app_name=getattr(project, "name", "") or "",
                                             message=req.message)
            if svc is not None and defined and not _answers_smith \
                    and (_is_build_consent(req.message) or _is_forced_rebuild(req.message)):
                from services.blueprint import approval as _approval
                # A BUILD THAT STOPPED SHORT IS NOT "ALREADY BUILT". "approve and
                # build" after one got "already built, nothing has changed since"
                # with no hand-over on record (baicuft0, 2026-10-09).
                if not _is_forced_rebuild(req.message) and _is_built(output_dir) \
                        and _approval.state_of(svc.doc, "plan") == "approved" \
                        and run_registry.dead_build(output_dir) is None:
                    # Already built, and nothing has changed since it was
                    # approved: rebuilding costs minutes and money for the
                    # same application, so it is asked rather than assumed.
                    emit("message", {
                        "text": ("It is already built from this definition, and "
                                 "nothing has changed since. Building it again "
                                 "takes a few minutes and produces the same "
                                 "application.\n\nWhat would you like to do?"),
                        "options": ["Build it again anyway", "Show me the screens",
                                    "Nothing, I'll change something first"],
                        "status": "asked"})
                    return {"status": "asked"}
                from services.payments.app_payments import build_question as _payment_question
                _asked = _payment_question(svc)
                if _asked is not None:
                    emit("message", _asked)
                    return {"status": "asked"}
                emit("message", {"text": "Building it now — this takes a few minutes."})
                return _run_dag(str(output_dir), app_root, req.message,
                                approved=True, emit=emit,
                                app_name=getattr(project, "name", "") or "")

            # THE USER TOOK THE VERIFY OFFER. A built application and a message
            # that is the consent to the review Smith offered after the build —
            # so run it now. Gated on `_is_built`: the offer only exists for a
            # built app, and "verify" said to a definition is not this.
            # DECLINING IS AN ANSWER. "Not now" is one of the options Smith
            # itself offers, and it used to fall through to the architect,
            # which read it as a change to reason about.
            if _gate is None and \
                    " ".join((req.message or "").strip().lower().rstrip(".!").split()) in _DECLINED:
                emit("message", {"text": ("Right — nothing run. Say `verify` "
                                          "whenever you want me to read the pages, "
                                          "or just tell me what to change."),
                                 "status": "reported"})
                return {"status": "reported"}

            # WHAT IT COSTS, BEFORE IT IS SPENT. The chip asks the scope; a
            # typed "verify" named none, and the whole application is fifteen
            # to twenty-five minutes of composing. Asked once, with the same
            # three scopes the chip offers — and the answer is itself a verify
            # consent, so the next turn runs it.
            # A BUILD STILL RUNNING IS NOT A BUILT APP. `_is_built` is true from
            # the install step on, minutes before the pages exist; a review then
            # reads placeholders and re-composes all of them.
            if svc is not None and (_is_verify_consent(req.message) or _is_look_consent(req.message)
                                    or _is_remote_verify_consent(req.message) or _is_fix_consent(req.message)):
                running = build_in_flight(output_dir)
                if running is not None:
                    emit("message", {"text": busy_message(running), "status": "reported"})
                    return {"status": "busy"}

            # THE REVIEWER MODEL'S LOOK AT EACH PAGE is its own ask, taken from the offer
            # at the end of a verify: it costs model calls and, on a big application,
            # fifteen to twenty-five minutes. Verify & fix itself (below) is free and quick.
            if svc is not None and _is_built(output_dir) and _is_look_consent(req.message):
                _run_look_review(str(output_dir), app_root, emit=emit,
                                 app_name=getattr(project, "name", "") or "", routes=None)
                return {"status": "verified"}

            if svc is not None and _is_built(output_dir) and _is_fix_consent(req.message):
                _run_fix_review(str(output_dir), app_root, emit=emit,
                                app_name=getattr(project, "name", "") or "")
                return {"status": "verified"}

            if svc is not None and _is_built(output_dir) and _is_remote_verify_consent(req.message):
                _run_remote_review(str(output_dir), app_root, emit=emit,
                                   app_name=getattr(project, "name", "") or "")
                return {"status": "verified"}

            if svc is not None and _is_built(output_dir) \
                    and _is_verify_consent(req.message):
                _run_smith_review(str(output_dir), app_root, emit=emit,
                                  app_name=getattr(project, "name", "") or "",
                                  routes=_verify_scope(req.message, svc.doc),
                                  # "Verify only the current page" is about one page, not the journeys.
                                  journeys="current page" not in " ".join((req.message or "").lower().split()))
                return {"status": "verified"}

            if not defined:
                # SMITH v4 — THE TURN BEFORE THERE IS AN APPLICATION IS THE SAME
                # TURN AS ANY OTHER. The loop's page says nothing is defined and
                # what the person has said so far is the brief; its moves are
                # `open_decisions` (the clarifier as a read — one question a
                # turn, capped) and `define_application` (the DAG's domain
                # nodes, stopped at review). This router used to run that
                # phase as its own state machine; now it emits what the turn
                # said and, when a definition landed, draws the card.
                from services.smith.figma_connect import find_in as _figma_in
                from services.smith.uxpilot_connect import find_in as _uxpilot_in
                from services.smith4.context import defined as _defined_now
                # `ChatV2Request` / `handle_chat_v2` come from the enclosing
                # scope. Importing them HERE made both local to `work()`, and
                # the defined path — which skips this branch — met
                # `handle_chat_v2` unbound (live, 2026-09-25).

                _the_brief = _brief_with_documents(_brief_from(req.history, req.message), req.evidence)
                named_design = _figma_in(_the_brief) or _uxpilot_in(_the_brief)
                turn_result = handle_chat_v2(ChatV2Request(
                    project_id=str(project_id), output_dir=str(output_dir), user_id=str(user.id),
                    message=req.message + shown_note,
                    attachments=shown_files,
                    history=[(t.role, t.text) for t in req.history if t.text][-10:],
                    evidence=list(req.evidence or []),
                    app_name=getattr(project, "name", "") or "",
                    reasoning_fn=lambda text, kind="reasoning", node="": emit(
                        "thought", {"text": text, "kind": kind, "node": node}),
                ))
                answer_text = (turn_result.answer or "").strip() or (
                    "Tell me what the application is for and what people should be "
                    "able to do in it, and I will define it.")
                emit("message", {"text": answer_text, "options": turn_result.options,
                                 "status": turn_result.status})
                _maps_ask = maps_key.ask_after_turn(output_dir, _brief_from(req.history, req.message))   # a map in the plan and no Google key: say so, once
                if _maps_ask is not None:
                    emit("message", _maps_ask)
                if not _defined_now(str(output_dir)):
                    return {"status": turn_result.status}
                # A DEFINITION LANDED THIS TURN: the design it named, the answers
                # that shaped it, and the card.
                from services.blueprint.plan_forecast import forecast as _forecast
                svc = BlueprintService.load(output_dir=str(output_dir))
                if named_design:
                    _attach_named_design(output_dir, named_design, emit)
                _record_discovery_answers(
                    output_dir,
                    [(t.role, t.text) for t in req.history if t.text]
                    + [("user", req.message)],
                    emit=emit)
                counts = _forecast(svc.doc)
                state = str(svc.doc.get("state") or "")
                emit("forecast", counts)
                emit("state", {"state": state})
                return {"awaitingApproval": True, "forecast": counts, "state": state,
                        "report": {"completed": [], "skipped": [], "blocked": [], "failed": []}}

            # DEFECT-C-03/B-09: A DEFINITION exists but the app is NOT built
            # yet, and this is a request to change what will be built. That is
            # an edit to the definition, not to a running app — so redraft the
            # definition (re-run the domain nodes with the request appended) and
            # re-show it for review, then advance to BLUEPRINT_REVIEW. Routing
            # it to the composer instead is what produced "there is no page at
            # /clients" and "no pages defined yet": the composer has no built app
            # to change before the build has run. Only clear edits redraft; a
            # question ("what does this app do?") still falls through to be
            # answered.
            # AT A REVIEW, SMITH REVIEWS. A message while the requirements or
            # the product model are on screen is about them: a change is made
            # and shown as what moved, a question is answered from them, a yes
            # is a yes. Anything else — connecting a design, a colour — is an
            # ordinary turn below.
            if _gate is not None:
                handled = _gate_turn(svc, _gate, str(output_dir), app_root, req, emit=emit,
                                     app_name=getattr(project, "name", "") or "")
                if handled is not None:
                    return handled

            # A DOCUMENT IS NOT A DEFINITION EDIT. Re-running the definition
            # skips the requirements already written, so "here is the BRD" took
            # this path, stored the file and changed nothing. With a document
            # attached the turn goes to Smith, who is told it came late.
            if svc is not None and not _is_built(output_dir) \
                    and not readable_docs and _definition_edit(req.message):
                return _run_dag(str(output_dir), app_root, req.message,
                                approved=False, emit=emit,
                                app_name=getattr(project, "name", "") or "",
                                documents=req.evidence)

            # An application exists, so Smith reasons about it.
            # §7 — WHAT SMITH IS THINKING, WHILE IT THINKS IT. A turn that
            # composes a screen runs for a minute behind one `message`, and
            # until it lands the panel shows a spinner and the user cannot
            # tell a long turn from a stuck one. Emitting the reasoning as it
            # arrives is what makes the wait legible.
            #
            # `emit` is already thread-safe (`call_soon_threadsafe`) and this
            # runs in the executor thread, which is the same arrangement every
            # other event here uses. Not remembered: `_remember` writes only
            # `message`, so reasoning stays out of the transcript — it is how
            # Smith got to the answer, not part of the conversation.
            #
            # §111 asks that BUILD PROGRESS show observable status rather than
            # model reasoning; the stage list above still does exactly that.
            # This is the conversation, and it is where the user asked for it.
            turn_result = handle_chat_v2(ChatV2Request(
                project_id=str(project_id), output_dir=str(output_dir), user_id=str(user.id),
                message=req.message + _document_note(
                    str(output_dir), attached_docs,
                    late=bool(svc is not None and (svc.doc.get("requirements") or svc.doc.get("pages")))) + shown_note,
                attachments=shown_files,
                # The recent exchange only — Smith reads the last few turns.
                history=[(t.role, t.text) for t in req.history if t.text][-10:],
                reasoning_fn=lambda text, kind="reasoning", node="": emit(
                    "thought", {"text": text, "kind": kind, "node": node}),
                defer_check=True,
            ))
            # A TURN ALWAYS ANSWERS. An empty answer posted an empty bubble —
            # or, read back from the transcript, no reply at all.
            answer_text = (turn_result.answer or "").strip() or (
                "I could not work out what to change from that. Tell me which screen "
                "(for example /tools) and what should be different on it.")
            emit("message", {
                "text": answer_text,
                "options": turn_result.options,
                "diffSummary": turn_result.diff_summary,
                "status": turn_result.status,
                "intent": turn_result.intent,
            })
            _maps_ask = maps_key.ask_after_turn(output_dir, _brief_from(req.history, req.message))   # a map in the plan and no Google key: say so, once
            if _maps_ask is not None:
                emit("message", _maps_ask)
            # THE CHECK, AFTER THE ANSWER. The pages the change reaches are
            # opened as the people they are for and what this change broke is
            # repaired once; what was already not working is said as known.
            if turn_result.status in ("resolved", "needs_user") and turn_result.touched_paths:
                try:
                    run_registry.turn_step(output_dir, "checking the pages the change reaches")
                    # SAID IN THE TRAIL, so the panel reads "Checking…" and not
                    # "Thinking" for the minutes this takes (cxz95dd1, 13:38 UTC).
                    emit("thought", {"text": "Checking the pages this change reaches, as the people they are for…",
                                     "kind": "step", "node": ""})
                    from services.blueprint.app_check import check_change as _check_change
                    _checked = _check_change(str(output_dir), list(turn_result.touched_paths),
                                             asked=req.message, emit=emit)
                    if _checked and _checked.get("said"):
                        emit("message", {"text": _checked["said"], "status": "resolved"})
                except Exception:  # noqa: BLE001 — the change landed; its check is a bonus
                    logger.exception("[smith4] checking the pages a change reaches failed")

            # `asked` and `needs_user` are the conversation doing its job —
            # §16 holds rather than guessing. `resolved` already changed the
            # Blueprint. Only a handoff needs the graph.
            _follow = str(getattr(turn_result, "follow_up", "") or "")
            if _follow.startswith("run:"):
                _phase = _follow[4:] or "build"
                return _run_dag(str(output_dir), app_root, "", approved=_phase == "build", emit=emit,
                                app_name=getattr(project, "name", "") or "", phase=_phase)
            if turn_result.status in ("handoff", "not_enabled"):
                return _run_dag(str(output_dir), app_root, req.message,
                                approved=req.approved, emit=emit,
                                app_name=getattr(project, "name", "") or "")
            return {"status": turn_result.status}

        try:
            emit("started", {"projectId": str(project_id)})
            # DEFECT-CHANGE-STREAM-STALL: a compose/change turn that HANGS on a
            # stuck stage never returns, so no `done`/`error` is ever emitted;
            # sse_starlette keeps the connection alive with pings, and the panel
            # loops on those forever with its input locked, until the user
            # reloads. Bound the turn and emit a terminal event so the panel
            # always unlocks. The work runs in a thread we cannot cancel, so it
            # keeps going and commits its result to the Blueprint in the
            # background (a reload then shows it) — the same recovery the panel
            # already relies on, made automatic. A build (`approved`) genuinely
            # runs for many minutes behind a steady stream of stage events, so
            # it gets a far longer bound; a compose/define/answer does not.
            # A build is a very long turn with its own steady progress stream,
            # so its bound is generous (a genuinely dead build, not a slow one);
            # a compose/define/answer that runs past ten minutes is stuck.
            # A page review ("Verify & fix") reads every page in a browser —
            # fifteen to twenty-five minutes on thirteen pages — and was cut
            # loose at ten with "Still building", its result never said.
            _reviewing = (_is_verify_consent(req.message) or _is_look_consent(req.message)
                          or _is_remote_verify_consent(req.message) or _is_fix_consent(req.message))
            _turn_timeout = 3600.0 if (req.approved or _reviewing) else 600.0
            # Shielded so the timeout does not cancel the executor future — the
            # background thread cannot be cancelled anyway, and shielding lets it
            # set its result cleanly (no "set result on cancelled future" noise).
            # Keep the INNER future too: `wait_for` cancels the shield on timeout,
            # but the inner build keeps running, and it is the inner one we wait
            # on to emit the real completion afterwards.
            _inner = loop.run_in_executor(
                _LONG_TURNS if (req.approved or _reviewing) else _SHORT_TURNS,
                _acting_as(work, user, project, ceiling, job))
            # ON DISK, FOR EVERY WORKER. The registry above is this worker's
            # memory; a panel whose stream dropped polls whichever worker
            # answers, and only a ledger tells it the turn is still working —
            # or that the process working on it is gone.
            from services.blueprint.run_ledger import TurnLedger
            _turn_ledger = TurnLedger(output_dir, phase="build" if req.approved else "define")

            def _ledger_end(f: Any) -> None:
                _turn_ledger.end(None if f.cancelled() else f.exception())
            _inner.add_done_callback(_ledger_end)
            _fut = asyncio.shield(_inner)
            # FROM THE FIRST MINUTES, NOT FROM THE RELEASE. The progress line
            # began only once the panel was released — an hour into a build —
            # so a build was silent in chat for 33, 43 and 77 minutes while it
            # ran (fyuhs16i, 97l5iqsp, 23libgx8, 2026-10). Every few minutes
            # from the start: the stage the ledger says it is on.
            _progress = asyncio.ensure_future(_post_progress(_inner, output_dir, emit))
            try:
                _result = await asyncio.wait_for(_fut, timeout=_turn_timeout)
                _progress.cancel()
                emit("done", _result)
                _after_turn(_result)
            except asyncio.TimeoutError:
                logger.warning(
                    "smith turn exceeded %.0fs for %s — releasing the panel; "
                    "the work continues in the background",
                    _turn_timeout, project_id,
                )
                # A LONG BUILD IS NOT A STUCK ONE, AND THE USER SHOULD NOT HAVE
                # TO RELOAD. The turn is released so the panel stops holding one
                # connection open for an hour, but the DAG keeps running and the
                # panel keeps its status current by polling the run registry; the
                # completion message is posted here when it lands. So say what is
                # actually happening — still working, tracking it, will report —
                # not "reload in a moment", which read as "something went wrong".
                emit("message", {
                    "text": ("Still checking the pages — it's moving, not stuck. I'll post what I "
                             "found and fixed here the moment it's done; you don't need to do anything."
                             if _reviewing else
                             "Still working on it — this one's taking a while, but it's "
                             "moving, not stuck. I'm tracking it and I'll post the "
                             "result here the moment it's done; you don't need to "
                             "do anything."),
                })
                emit("done", {"status": "timeout"})
                # BETWEEN THAT NOTE AND THE END, THE PROGRESS LINE GOES ON. It
                # was the last word for the rest of the turn — fifty minutes
                # of it, and a turn that died read exactly the same (pcn4owv7,
                # 2026-10-15). The poster started above keeps posting the step
                # the ledger says it is on; the moment the ledger stops: that.
                # WHEN THE BACKGROUND BUILD ACTUALLY FINISHES, SAY SO. The panel
                # was released, but the run registry (which the panel now polls)
                # must still learn the run ended — otherwise it stays "running"
                # with every node done. Emit the REAL done on completion; it is a
                # no-op for the closed stream and the signal the registry (and any
                # reconnected client) needs to mark the run complete.
                def _late_done(f: Any) -> None:
                    _progress.cancel()
                    try:
                        _result = f.result()
                        emit("done", _result)
                        _after_turn(_result)
                    except Exception:  # noqa: BLE001 — the run already ran
                        pass
                _inner.add_done_callback(_late_done)
        except Exception as exc:  # noqa: BLE001 - the client needs the reason
            logger.exception("smith turn failed for %s", project_id)
            # SAID IN THE CONVERSATION, NOT ONLY AS AN EVENT. Only `message` is
            # written to the transcript, so a turn that failed left the user's
            # message unanswered for good — "built the discover page it is not
            # there" got no reply at all (UAT jubyt8jk, 18 Sep).
            emit("message", {
                "text": ("Something went wrong on my side while working on that, and I stopped "
                         f"({type(exc).__name__}). Please send it again — if it fails twice, "
                         "tell me which screen it is about and I will take a smaller step."),
                "status": "error",
            })
            emit("error", {"message": str(exc)})
        finally:
            # ONE LINE, ALWAYS. Whatever happened — answered, asked, ran the
            # graph, or fell out silently — this says so. `messages=0` is the
            # signature of the turn that could not be explained.
            logger.info(
                "[smith-chat] %s turn ended: messages=%d chars=%d status=%s "
                "ran_dag=%s events=%d approved=%s",
                project_id, said["messages"], said["chars"],
                said["status"] or "-", said["ran"], said["events"],
                bool(req.approved),
            )
            # What Forge learns from: the person's words and how the turn ended.
            # A turn that ran the build is a build, and the run ledger tells it.
            if not said["ran"] and (req.message or "").strip() and said["status"] != "reported":
                from services.learning import iterations as _iterations
                from services.learning.adapters import from_smith_reply
                _turn_event = from_smith_reply(output_dir, project_id=project_id, asked=req.message,
                                               meta={"status": said["status"], "intent": said.get("intent")},
                                               person_id=getattr(user, "id", None))
                # Unsure what kind of change that was, once a day at most: one tap to say.
                if _turn_event and _iterations.should_ask(output_dir, req.message, said["status"]):
                    _iterations.asked(output_dir, turn_event=_turn_event, words=req.message)
                    emit("message", {"text": _iterations.ASK_TEXT, "status": "reported",
                                     "options": [_iterations.ANSWER_FIX, _iterations.ANSWER_NEW]})
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def stream():
        # Same reasoning as the generation stream above: a turn that starts the
        # DAG is a build, and hanging up must not destroy it.
        task = asyncio.create_task(turn())
        _detach(task)
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    return EventSourceResponse(stream())


async def _adopt_brand_language(output_dir: Path, project: Any,
                                db: Any) -> bool:
    """Copy the organisation's design language in beside the Blueprint.

    Done here, before the run, for the reason `_adopt_design_references` is:
    `services.blueprint` is constructible from an output_dir and nothing else,
    which is what lets a Blueprint load from a fixture or an export with no
    database in the process. A node reaching into Postgres for a palette would
    end that.

    ADOPTED WHETHER OR NOT IT IS USED. The files being present is what lets
    the approval gate name the company and describe what was read; whether the
    application is actually BUILT in that language is
    `application.designLanguage`, which both consumers check
    (`brand_language.addendum`, the `brand_design_system` node). Copying is
    cheap; asking the user to choose between an unnamed option is not.

    Re-adopted on every run so a company that redesigns and re-runs discovery
    reaches the next build, and best-effort throughout: a profile that cannot
    be read is a build that proceeds without one, never a failed generation.
    """
    from services.blueprint import brand_language

    org_id = getattr(project, "org_id", None)
    if not org_id:
        return False
    try:
        from models.brand_profile import OrgBrandProfile
        from sqlalchemy import select

        # In a SAVEPOINT. This session is shared with everything the turn does next,
        # and Postgres refuses every statement after a failed one until the
        # transaction is rolled back — so an unreadable profile (a missing table)
        # silently took the MCP-server read down with it ("InFailedSQLTransaction").
        # The savepoint rolls back only this read; the transaction stays usable.
        async with db.begin_nested():
            found = await db.execute(
                select(OrgBrandProfile).where(OrgBrandProfile.org_id == org_id))
            profile = found.scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 — no profile readable is no profile
        logger.info("[brand] %s: profile not readable (%s)", org_id, exc)
        return False

    if profile is None or not profile.usable:
        brand_language.clear(output_dir)
        return False

    logo_bytes = logo_name = logo_media = None
    try:
        from services.brand_discovery.store import logo_file

        path = logo_file(str(org_id), (profile.design or {}).get("logo"))
        if path is not None:
            logo_bytes = path.read_bytes()
            logo_name = path.name
            logo_media = str((profile.design or {}).get("logo", {}).get("mediaType") or "")
    except Exception as exc:  # noqa: BLE001 — a mark is not the language
        logger.info("[brand] %s: mark not readable (%s)", org_id, exc)

    try:
        brand_language.adopt(
            output_dir,
            design_md=profile.design_md or "",
            design=profile.design or {},
            company_name=profile.company_name or "",
            logo_bytes=logo_bytes,
            logo_name=logo_name or "",
            logo_media=logo_media or "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[brand] %s: could not adopt (%s)", org_id, exc)
        return False
    return True




def _adopt_design_references(output_dir: Path, project_id: str) -> list[str]:
    """Copy the project's designated design references into the application.

    §5 — an application can be described by showing as well as by telling, and
    the designation already exists: `PUT /design-references` is how a user says
    which of their uploads is direction rather than a bug report. It fed the
    legacy brief author and stopped there, so the Blueprint agents never saw
    what the user had pointed at.

    Copied rather than read in place, because `services.blueprint` is
    constructible from an output_dir and nothing else — that is what lets a
    Blueprint load from a fixture or an export with no attachment store in the
    process. Re-adopted on every run so a change of designation takes effect,
    and best-effort throughout: a reference that cannot be read is a reference
    the run proceeds without, not a failed generation.
    """
    from services import chat_attachments, design_reference
    from services.blueprint import references

    try:
        root = chat_attachments.attachments_root()
        ids = design_reference.read_design_references(root, project_id)
    except Exception:                                    # noqa: BLE001
        logger.info("[references] %s: no designation readable", project_id)
        return []

    references.clear(output_dir)
    adopted: list[str] = []
    for att_id in ids:
        got = chat_attachments.read_attachment(root, project_id, att_id)
        if got is None:
            continue
        data, media = got
        rec = chat_attachments.describe(root, project_id, [att_id])
        name = (rec[0].get("filename") if rec else "") or att_id
        stored = references.adopt_bytes(
            output_dir, name, data, media_type=media, fallback=att_id)
        if stored is not None:
            adopted.append(stored.name)
    if adopted:
        logger.info("[references] %s: %s", project_id, ", ".join(adopted))
    return adopted


def build_in_flight(output_dir: str | Path) -> dict | None:
    """The run writing this application now, as its ledger tells it — read
    from disk because the backend runs two workers and either may hold it.
    The checks after a hand-over count: they edit the same tree."""
    from services.run_registry import ledger_snapshot
    # Builds only: the turn asking is itself in flight, and it is not a build.
    snap = ledger_snapshot(output_dir, turns=False)
    return snap if snap and snap.get("active") else None


def busy_message(run: dict) -> str:
    """What a person is told when they ask for work while a build is running."""
    if str(run.get("phase") or "") == "checking":
        return ("The application is built and I'm still checking and fixing it — every page, route, "
                "process and rule as each kind of person. I've left that to finish rather than build "
                "on top of it; you can use the app meanwhile, or press Stop and ask again.")
    done, total = int(run.get("nodesDone") or 0), int(run.get("nodesTotal") or 0)
    where = f" — {done} of {total} steps done" if total else ""
    return (f"The application is still being built{where}. I've left that build "
            "to finish rather than start another on top of it. When it lands "
            "you'll see it here, with the offer to verify it; ask again then.")


async def prepare_project_tree(project: Any, db: Any, *, person_id: Any = None) -> tuple[Path, str]:
    """The project's tree, ready for a turn: the output directory, the design
    references, the organisation's design language, its MCP servers and the
    app's reporter. What every Smith turn did first; the Drafts Room's
    hand-off does it too, since its build starts without a turn."""
    try:
        output_dir = _output_dir(project)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    output_dir.mkdir(parents=True, exist_ok=True)
    # ONE WRITER AT A TIME: a heal proving and applying a fix holds the app (`learning.applock`).
    from services.learning import applock as _applock
    if not await _applock.wait_free(output_dir):
        raise HTTPException(status_code=409, detail="Smith is applying a fix to this app. Try again in a few minutes.")
    _adopt_design_references(output_dir, str(project.id))
    # THE COMPANY'S OWN DESIGN LANGUAGE, when the organisation finished
    # discovery. Copied in on every turn, used only if the owner says so at
    # the gate — see `_adopt_brand_language`.
    await _adopt_brand_language(output_dir, project, db)
    app_root = str(output_dir / "app")
    await _adopt_mcp_servers(output_dir, project, db)
    await _adopt_skills(output_dir, project, db)
    # What Forge has learned that applies here: who the app is for, their house rules and taste.
    from services.learning import knowledge as _knowledge
    await _knowledge.adopt(output_dir, project, db, person_id=person_id)
    # Its failures reach Smith's inbox (services/app_reporting).
    try:
        from services.app_reporting import wire as _wire_reporting
        _wire_reporting(app_root, getattr(project, "id", None))
    except OSError as exc:
        logger.warning("[smith-chat] could not point the app's reporter at the platform: %s", exc)
    return output_dir, app_root


def start_build_in_background(loop: Any, project: Any, *, message: str | None, description: str,
                              documents: list[str], app_name: str, output_dir: Path, app_root: str,
                              modules: list[str] | None = None, actor: dict | None = None,
                              said: str = "") -> "asyncio.Future":
    """A first build started by the platform, not by a turn: the Drafts Room's
    hand-off. The build used to start only when the person's browser reached
    the new project and replayed the specification as an approved first
    message — close the tab and no build. Here it runs the way the checks
    after a hand-over run (`_start_checks`): in the background, every message
    to the transcript and every event to the run registry, so the project's
    panel shows it live and reattaches after a reload.

    `message` is what the app builder's Smith is told (the first row of the
    transcript); `description` is the app's own description, which the
    Blueprint carries as `application.description`; `documents` are the
    specification, kept beside the Blueprint for the agents that read
    documents. Returns the future of the build.

    A build picked up again after a restart (`resume_job`) has no `message`:
    nobody asked again. What Smith `said` about it opens it instead. The
    job, if any, is `actor["job"]`."""
    from services import run_registry
    from services.blueprint.run_ledger import TurnLedger

    project_id = str(project.id)
    memory_lock = asyncio.Lock()
    if message:
        _remember(loop, project_id, "user", message, lock=memory_lock)

    def background_emit(event: str, data: dict) -> None:
        if event == "message":
            _remember(loop, project_id, "assistant", str(data.get("text") or ""),
                      {k: v for k, v in data.items() if k in ("options", "status") and v},
                      lock=memory_lock)
        run_registry.note(project_id, event, data)

    # BEFORE THE RUN, OR ITS FIRST EVENTS ARE DROPPED: `note` folds events into
    # an entry `begin` creates. The turn ledger is what the OTHER worker reads
    # (`ledger_snapshot`) to say a build is active before the DAG's own ledger
    # exists.
    run_registry.begin(project_id, phase="build", output_dir=output_dir)
    turn_ledger = TurnLedger(output_dir, phase="build")
    if said:
        background_emit("message", {"text": said})

    def work() -> dict:
        return _run_dag(str(output_dir), app_root, description, approved=True, emit=background_emit,
                        app_name=app_name, documents=documents, modules=modules)

    def _ended(f: Any) -> None:
        error: BaseException | None = None
        try:
            result = f.result()
        except Exception as exc:  # noqa: BLE001 — said in the transcript, as a turn's failure is
            error = exc
            logger.exception("[hand-off build] %s failed", project_id)
            background_emit("message", {
                "text": ("Something went wrong on my side while building, and I stopped "
                         f"({type(exc).__name__}). Open the app and ask me to build it again."),
                "status": "error"})
            background_emit("error", {"message": str(exc)})
            return
        finally:
            turn_ledger.end(error)
        background_emit("done", result if isinstance(result, dict) else {})
        checks = result.get("checks") if isinstance(result, dict) else None
        if isinstance(checks, dict) and checks.get("pending"):
            _start_checks(loop, project_id, checks["output_dir"], checks["app_root"],
                          memory_lock=memory_lock, app_name=app_name, actor=actor)

    fut = loop.run_in_executor(None, _acting_with(work, actor))
    fut.add_done_callback(_ended)
    return fut


async def resume_job(row: Any) -> None:
    """A build a dead worker left, started again here from the Blueprint's
    own state (`jobs.recover`): what was built is kept and the graph runs
    what is left, in the background like the Drafts Room's build, under the
    job's own record. Its person is told in the chat that it was picked up.

    The ceiling is read again — the first run spent some of it — and an
    organisation that cannot pay now is not resumed (`jobs.NotResumed`)."""
    from database import async_session
    from models.project import Project
    from services import credits, jobs

    spec = dict(row.resume or {})
    actor = dict(row.actor or {})
    async with async_session() as db:
        project = await db.get(Project, row.project_id)
        if project is None:
            raise jobs.NotResumed("the application is gone.")
        who = dict(org_id=project.org_id, user_email=str(actor.get("user") or ""),
                   project_short_id=str(project.short_id or ""))
        why = await credits.refusal(db, **who)
        if why:
            raise jobs.NotResumed("; ".join(why) + ".")
        ceiling = await credits.headroom(db, **who)
        output_dir, app_root = await prepare_project_tree(project, db)
    # WHAT THE DEAD WORKER LEFT OPEN IS CLOSED, or the build reads its own
    # last run as still in flight and declines to start (`build_in_flight`).
    await asyncio.to_thread(run_registry.close_dead_ledgers, output_dir)
    await jobs.adopt(str(row.id), attempts=int(row.attempts or 1) + 1)
    when = time.strftime("%H:%M UTC", time.gmtime())
    start_build_in_background(
        asyncio.get_running_loop(), project, message=None,
        said=(f"The platform's process building your app went away at {when}. I've picked the build up "
              "again from where it stopped — what was already built is kept, and I'll post here when it's done."),
        description="", documents=[], app_name=str(spec.get("app_name") or getattr(project, "name", "") or ""),
        output_dir=output_dir, app_root=app_root,
        modules=spec["modules"] if spec.get("modules") is not None else _modules_picked(output_dir),
        actor={"user": str(actor.get("user") or ""), "org": str(actor.get("org") or project.org_id or ""),
               "ceiling": ceiling, "job": str(row.id)})
    logger.info("[jobs] resumed the build of %s (job %s)", project.short_id, row.id)


def _start_checks(loop: Any, project_id: str, output_dir: str, app_root: str, *,
                  memory_lock: Any = None, app_name: str = "", actor: dict | None = None) -> "asyncio.Future":
    """The checks after a hand-over, in the background: everything they say
    goes to the transcript (a reloaded panel reads it there) and to the run
    registry (the panel's strip), never to the stream that has ended."""
    from services import run_registry
    from services.blueprint.fix_to_green import run_checks_to_green
    from services.blueprint.service import BlueprintService

    def background_emit(event: str, data: dict) -> None:
        if event == "message":
            _remember(loop, project_id, "assistant", str(data.get("text") or ""),
                      {k: v for k, v in data.items() if k in ("options", "status") and v},
                      lock=memory_lock)
        run_registry.note(project_id, event, data)

    def work() -> dict:
        svc = BlueprintService.load(output_dir=output_dir)
        return run_checks_to_green(svc, output_dir, app_root, SimpleNamespace(), emit=background_emit,
                                   cancelled=lambda: run_registry.stop_requested(output_dir))

    run_registry.checking(project_id)

    def _ended(f: Any) -> None:
        try:
            out = f.result()
            run_registry.checks_done(project_id, "stopped" if out.get("stopped") == "stopped by the person" else "done")
        except Exception:  # noqa: BLE001 — said in the log; the app is handed over regardless
            logger.warning("[checks] %s: the checks failed", Path(output_dir).name, exc_info=True)
            run_registry.checks_done(project_id, "done")
    fut = loop.run_in_executor(None, _acting_with(work, actor))
    fut.add_done_callback(_ended)
    return fut


def _modules_picked(output_dir: Any) -> list[str] | None:
    """The modules the person picked for this build, as `_run_dag` takes them (``None`` is all).

    The continuation after a question the build stopped to ask (who designs the screens, the Figma link)
    starts `_run_dag` again with no selection of its own; without this it ran the whole application,
    deferred modules included."""
    from services.blueprint.scope import chosen
    from services.blueprint.service import BlueprintService

    return chosen(BlueprintService.load(output_dir=str(output_dir)).doc)


def _add_to_the_brief(svc: Any, description: str) -> None:
    """Append `description` to the application's own description. Saying it again changes nothing.

    Appended rather than merged cleverly: the agents read this as prose and a later sentence qualifying an
    earlier one is exactly how a person would have written it. Used where a build continues and where it
    stops to ask something, so a request's words are never lost to the stop."""
    if not description:
        return
    prior = str((svc.doc.get("application") or {}).get("description") or "")
    if not prior:
        merged = description
    elif description in prior:
        merged = prior          # said again, or resent — keep one copy
    else:
        merged = f"{prior}\n\n{description}"
    if merged == prior:
        return
    svc.doc.setdefault("application", {})["description"] = merged
    svc.validate()
    svc.save()


def _run_dag(output_dir: str, app_root: str, description: str, *,
             approved: bool, emit, app_name: str = "",
             announce_completion: bool = True,
             documents: Any = None, phase: str = "",
             modules: list[str] | None = None) -> dict:
    """Invoke §28's graph and narrate it. Never reorders it (§116).

    When an approved build reaches completion it offers to verify — as part of
    the completion announcement, the same emit at the same moment, so the offer
    is persisted and reaches a reloaded panel exactly as the "your application is
    built" line does. Offering it *after* ``_run_dag`` returned (in one of the
    several callers) meant a build that outran its turn — the common case —
    released the panel, finished in the background, announced completion from
    here, but the offer, emitted later in the caller with the stream gone and
    nothing persisting it, never arrived. Gating on ``approved`` here covers
    every build entry point at once; the review re-compose passes
    ``announce_completion=False`` and so never re-offers.
    """
    from services.blueprint.executors import (
        RunUsage, make_executor, tiered_router)
    from services.blueprint.observer import anthropic_observer
    from services.blueprint.orchestrator import (
        DAG, STOPPED_BY_PERSON, completed_nodes, levels, nodes_recorded_done, run,
    )
    from services.blueprint.plan_forecast import forecast
    from services.blueprint.service import BlueprintService
    from services.smith.smith import domain_nodes, model_nodes

    # THREE RUNS, BY WHAT THEY END IN: `define` writes the requirements and
    # stops at their review; `model` works out what the application is made
    # of and stops at the product model's review; `build` builds it.
    phase = phase or ("build" if approved else "define")

    # ONE BUILD OF AN APPLICATION AT A TIME. Every entry point lands here, and
    # none of them asked whether a run was already writing the same tree: a
    # verify started at 17:00 while the first build ran until 17:13, and a
    # "continue" started a third run at 17:24 while the verify's rebuild ran
    # until 17:28 — three runs re-composing one app, a review of a half-built
    # one ("25 pages need work"), and a last check that could not render what
    # the next run was rewriting (aszjcc2k, 2026-09-26). The running build is
    # left to finish; the person is told where it is.
    running = build_in_flight(output_dir)
    if running is not None:
        emit("message", {"text": busy_message(running), "status": "reported"})
        return {"status": "busy", "run": running}

    existing = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    if existing.is_file():
        svc = BlueprintService.load(output_dir=output_dir)
        # WHICH MODULES COME FIRST, BEFORE ANYTHING CAN STOP THE BUILD: the choice is part of what the
        # person said yes to (see `scope`), and a build that stops below to ask who designs the screens
        # would otherwise lose it: the answer starts the build again, and `None` means ALL. It is
        # recorded here, and the paths that start the build again carry it (`_modules_picked`).
        if approved and announce_completion:
            from services.blueprint.scope import choose as _choose_modules
            _choose_modules(svc, modules)
            # A BUILD THE PERSON STARTS TRIES AGAIN WHAT THE LAST ONE MISSED: a screen UX Pilot drew no
            # picture for, or a run that failed (a wrong key, a busy service), is not a verdict on the
            # brief. Within this build the misses are still believed, so no page pays for another run.
            from services.uxpilot import generate as _uxpilot
            _uxpilot.forget_misses(output_dir)
        # WHO DESIGNS THE SCREENS IS SETTLED BEFORE A BUILD STARTS, WHICHEVER DOOR IT CAME
        # THROUGH: the card, a typed "build", the product model's button. Asked once per
        # application; and when UX Pilot is the answer, the key it needs is asked for here too.
        if approved and announce_completion and phase == "build":
            _stop = ui_designer.gate(svc.doc, output_dir)
            if _stop is not None:
                # WHAT CAME WITH THE REQUEST IS KEPT EVEN THOUGH THE BUILD STOPS: the brief a person typed
                # beside "build" and the documents they attached. The answer starts the build again with
                # neither (`_run_dag(..., "")`), so left here they were lost for good.
                _add_to_the_brief(svc, description)
                if documents:
                    from services.blueprint import documents as _documents
                    _documents.store(output_dir, documents)
                emit("message", _stop)
                return {"status": "asked"}
            # A MAP IN THE PLAN WITH NO GOOGLE KEY: say so once, show the box, and carry on with the free map. Never a stop.
            try:
                _maps_ask = maps_key.ask(svc.doc, output_dir)
                if _maps_ask is not None:
                    emit("message", _maps_ask)
            except Exception as exc:  # noqa: BLE001 — a suggestion never stops a build
                logger.warning("[smith-chat] maps key not asked for %s: %s", Path(str(output_dir)).name, exc)
            # HOW IT TAKES MONEY, BEFORE IT IS BUILT, WHICHEVER DOOR IT CAME
            # THROUGH. An app that sells something waits for its owner to choose
            # the gateways (the dialog opens on this message); one that takes no
            # money builds. It used to be asked at the card alone, and the answer
            # to the design question, a resumed build and Smith's "build" went past it.
            from services.payments.app_payments import build_question as _payment_question
            _asked = _payment_question(svc)
            if _asked is not None:
                _add_to_the_brief(svc, description)
                if documents:
                    from services.blueprint import documents as _documents
                    _documents.store(output_dir, documents)
                emit("message", _asked)
                return {"status": "asked"}
        if approved and announce_completion:
            # "APPROVE AND BUILD" IS THE APPROVAL. Recorded now, against the
            # definition as it stands, so a plan approval that had gone stale
            # (the definition changed after the last approval) is renewed by
            # the person's click — and a chat "build" between the change and
            # this click is refused as stale rather than silently renewed.
            # The review's re-compose passes announce_completion=False and
            # records nothing: nobody approved anything there.
            from services.blueprint import approval as _approval
            # (The module choice was recorded above, before the designer gate.)
            # §95 Gate 2 is the product model the person was looking at when
            # they pressed Build; Gate 3 is the build itself. One click, two
            # facts, both fingerprinted against this document.
            for _g in ("blueprint", "plan"):
                if _approval.state_of(svc.doc, _g) != "approved":
                    try:
                        _approval.record(svc, _g)
                    except Exception:  # noqa: BLE001 — a gate that cannot be written must not stop the build
                        logger.exception("could not record the %s approval for %s", _g, output_dir)
            # WHAT WAS OFFERED AND BUILT PAST IS LEFT OUT ON PURPOSE. The reference
            # items the product model's review said were "not in the model yet"
            # are declined here, with the reason, so the checks after hand-over
            # hold the app to the model that was approved and not to a list the
            # person chose to build without (Mark 8, 2026-10-16).
            try:
                from services.blueprint.reference_coverage import decline_unasked
                _left_out = decline_unasked(svc, by="build")
                if _left_out:
                    emit("thought", {"text": "Left out, as built: " + ", ".join(d["name"] for d in _left_out[:8])
                                     + (" and more" if len(_left_out) > 8 else "")
                                     + " — such products have them; this one was built without. Ask for any of them to add it.",
                                     "kind": "step", "node": "domain_reference"})
            except Exception:  # noqa: BLE001 — a note on the record, never the build
                logger.exception("could not record what the build left out for %s", output_dir)
        if description:
            # AN ANSWER ADDS TO THE BRIEF, IT DOES NOT REPLACE IT. This
            # assigned, so a clarifying exchange destroyed the request that
            # prompted it: Smith asked who may close a ticket, the reply
            # "Any team member can close any ticket" became the whole of
            # `application.description`, and a six-page application was
            # defined from that one sentence with the ticket queue it was
            # about nowhere in the document.
            #
            # Appended rather than merged cleverly. The agents read this as
            # prose and a later sentence qualifying an earlier one is exactly
            # how a person would have written it in the first place.
            _add_to_the_brief(svc, description)
    else:
        # THE PROJECT ALREADY HAS A NAME AND THIS THREW IT AWAY. A build
        # started from chat created the Blueprint with the literal string
        # "Application", so a project the user called "EMR" produced an
        # application titled "Application" — in its own login screen, its
        # navigation and its page titles. NO AGENT CAN REPAIR IT LATER:
        # `application` is outside every capability in the registry, so the
        # value written here is the value that ships.
        #
        # `domain` stays "unknown" and is a smaller loss than it looks: the
        # brief reaches every agent through `application.description`, which is
        # why this run still produced 33 correct requirements and named
        # capabilities. Nothing may write `domain` either, so classifying it
        # (§96) needs a capability change rather than a better default here.
        svc = BlueprintService.create(
            output_dir=output_dir, app_id=Path(output_dir).name,
            name=app_name or "Application", domain="unknown",
            description=description)

    # WHAT THE USER HANDED OVER, KEPT WHERE EVERY RUN CAN READ IT. The
    # documents travel with the request that carried them; the runs that
    # follow — the clarified re-definition, the build after approval — read
    # them from beside the Blueprint (services.blueprint.documents), so the
    # requirements agent cites `document 1` on each of them and the
    # description above stays the user's own words.
    if documents:
        from services.blueprint import documents as _documents
        _documents.store(output_dir, documents)

    plan = [k for lvl in levels() for k in lvl]
    if phase == "define":
        # §25 — the definition is one call, what follows is a dozen more.
        # `domain_nodes` rather than a list spelled out here: the gate is one
        # fact about the lifecycle, and three copies of it drift.
        plan = domain_nodes()
    elif phase == "model":
        plan = model_nodes()
    already = completed_nodes(svc.doc, confirmed=nodes_recorded_done(output_dir) or None)
    plan = [k for k in plan if k not in already]
    # AN EXACT COPY OF A TEMPLATE RE-AUTHORS NOTHING THE TEMPLATE HOLDS. Its
    # sections came whole from the template, so `completed_nodes` already skips
    # every agent whose work is there; what is left is what the source never
    # got to (a template saved before its pages were coded is coded now — a
    # blanket skip left all of them unplanned and 404, live 2026-10-09).
    from services import project_templates as _templates
    exact_copy = phase == "build" and approved and _templates.exact_build_pending(output_dir)
    if exact_copy:
        authoring = [k for k in plan if DAG[k].kind == "agent"]
        logger.info("[blueprint] %s: exact copy of a template — %s", Path(output_dir).name,
                    f"still to author: {', '.join(authoring)}" if authoring
                    else "nothing to author, building from the template as it is")

    emit("plan", _plan_event(plan, already, phase != "build"))

    usage = RunUsage.for_app(svc)
    router = tiered_router()
    executor = make_executor(svc, router, usage=usage)
    watcher = anthropic_observer(router, usage=usage)
    progress = Progress(emit, total=len(plan))

    if phase == "build" and approved and announce_completion:
        # FROM HERE THE BUILD CARRIES ON FROM THE BLUEPRINT'S OWN STATE: its job
        # records how, so a restart picks it up again (`jobs.recover`).
        from services import jobs
        jobs.note_resume({"phase": "build", "app_name": app_name, "modules": modules})
    # ONE OF THE PLATFORM'S BUILD SLOTS for as long as the graph runs (`build_slots`).
    with (build_slots.held(emit) if phase == "build" else nullcontext()):
        report = run(svc, executor, plan=plan, commit=True,
                     user_request=description, app_root=app_root,
                     observer=progress, observer_agent=watcher,
                     should_stop=lambda: run_registry.stop_requested(output_dir))
    # DEFECT-B-07: a define run left the state at DISCOVERY (the DAG never calls
    # transition()), so GET /blueprint reported DISCOVERY forever and the
    # approve/build gates were unreachable. A define that produced requirements
    # has reached the review gate — advance the §94 state to BLUEPRINT_REVIEW.
    # (Not on the approved/build pass; that path moves past review on its own.)
    if phase == "define" and (svc.doc.get("requirements") or svc.doc.get("pages")):
        _advance_state_to_review(svc)
        from services.smith import gates as _gates
        _gates.record_version(output_dir, _gates.REQUIREMENTS, svc.doc, request=description)
    if phase == "model" and svc.doc.get("pages"):
        from services.blueprint.orchestrator import IllegalTransition, transition
        from services.smith import gates as _gates
        try:
            transition(svc, "PLAN_REVIEW")
        except IllegalTransition:
            logger.info("[blueprint] %s: model drafted at %s", Path(output_dir).name,
                        svc.doc.get("state"))
        _gates.record_version(output_dir, _gates.PRODUCT_MODEL, svc.doc)
    if exact_copy and not report.failed and not getattr(report, "paused_because", ""):
        # The source's direct edits to its files (`file_edit`) came with the
        # template; the build rewrote those files, so they are put back.
        from services.smith.file_edit import reapply
        for line in reapply(output_dir):
            logger.info("[blueprint] %s: template edit %s", Path(output_dir).name, line)
        _templates.mark_built(output_dir)
    state = str(svc.doc.get("state") or "")
    stopped = getattr(report, "paused_because", "") == STOPPED_BY_PERSON
    built = _booted(svc.doc) and (Path(app_root) / "package.json").is_file()
    # THE APPLICATION IS THE PERSON'S THE MOMENT IT BOOTS. The checks that
    # used to run here — page repair, process trials, the app check, each
    # with its own rounds — held the build turn for an hour and a half after
    # the app served, with "Building…" on screen and Publish disabled (ECom
    # L2, 2026-10-11). They run after this turn ends (`fix_to_green`, started
    # by the chat turn from `checks`), and report into the conversation.
    checks = ({"output_dir": str(output_dir), "app_root": str(app_root), "pending": True}
              if approved and phase not in ("define", "model") and built and not stopped else None)
    if approved:
        # THE BUILD USED TO LEAVE THE STATE WHERE THE DEFINITION LEFT IT. This
        # path never called `transition`, so a compiled, served application
        # read BLUEPRINT_REVIEW and `status` said the definition was waiting
        # to be accepted. The walk follows what completed (§94), the same
        # function `Smith.build` uses.
        from services.smith.smith import settle_state_after_build

        state = settle_state_after_build(svc, report)
        logger.info("[blueprint] %s built: state=%s completed=%d failed=%s",
                    Path(output_dir).name, state, len(report.completed),
                    report.failed or "-")
        # Smith says, in the conversation, that the generation is done — the one
        # message the build path never spoke. Persisted like every other, so a
        # reload shows "built" even when the stream that launched it was long
        # gone by the time it landed. Best-effort: a completion that cannot be
        # worded must not fail a build that succeeded.
        if checks:
            from services.blueprint import scorecard
            scorecard.seed_from_boot(svc)
        if stopped:
            _announce_stopped(svc.doc, emit, built=built)
        elif announce_completion and not getattr(report, "paused_because", ""):
            _announce_build_complete(svc.doc, emit, offer_verify=approved and not checks,
                                     where=Path(output_dir).name)
    if getattr(report, "settled", None):
        _announce_settled(report.settled, emit)
    if getattr(report, "stuck", None):
        _announce_stuck(report.stuck, emit)
    counts = forecast(svc.doc)
    emit("forecast", counts)
    emit("usage", usage.summary())
    emit("state", {"state": state})
    return {"awaitingApproval": phase != "build", "forecast": counts,
            "state": state, "phase": phase,
            "report": _report_payload(report, svc.doc),
            **({"checks": checks} if checks else {})}


def _announce_settled(settled: dict[str, list[str]], emit) -> None:
    """What the build settled for instead of stopping (`AuthorRefusal.settle`),
    said once, at the end of the run that did it: each was the safe choice,
    and each is the person's to change."""
    try:
        lines = [f"- {s}" for said in settled.values() for s in said][:12]
        if not lines:
            return
        emit("message", {"text": (
            "To finish the build I settled for these where one of my checks kept refusing the work — each "
            "is the safe choice, and each is yours to change:\n" + "\n".join(lines) +
            "\n\nTell me how you want any of them and I will change it."), "status": "reported"})
    except Exception:  # noqa: BLE001 — never let the announcement fail the run
        logger.warning("[blueprint] could not announce what was settled", exc_info=True)


def _announce_stuck(stuck: dict[str, str], emit) -> None:
    """A step the build could not get past, said as what it is: Forge's own
    check refused the work the same way twice, or until the attempts ran out.
    That is most often a fault in Forge — the Refund And Chargeback build met
    one (2026-10-20) — so it is not put to the person as theirs; it is on the
    cockpit's record (`orchestrator._record_stuck`), and Build carries on from
    the step once it is fixed."""
    try:
        from services.office_events import NODE_LABEL
        lines = []
        for label, why in stuck.items():
            node = label.split(":", 1)[0]
            step = NODE_LABEL.get(node, node.replace("_", " "))
            lines.append(f"- {step}: {why[:240]}")
        emit("message", {"text": (
            "I could not finish the build. One of Forge's own checks refused the work at a step and kept "
            "refusing it after I asked again:\n" + "\n".join(lines) +
            "\n\nThat is a fault in Forge rather than in what you asked for, and it has been reported to the "
            "Forge team. Everything built up to that step is kept: press Build to carry on from there "
            "once it is fixed."), "status": "reported"})
    except Exception:  # noqa: BLE001 — never let the announcement fail the run
        logger.warning("[blueprint] could not announce a stuck step", exc_info=True)


def _booted(doc: dict) -> bool:
    """The assembly recorded a build that passed (with issues or without) —
    the stamp `project_service._build_passed` reads too."""
    status = str(((doc.get("runtime") or {}).get("build") or {}).get("status") or "")
    return status.startswith("passed")


def _announce_stopped(doc: dict, emit, *, built: bool) -> None:
    """A person's Stop ended the build: what is built is handed over as it
    stands; before the app booted, how to carry on."""
    try:
        if built:
            done = _build_complete_message(doc) or "Your application is built."
            emit("message", {"text": "Stopped, as you asked. What is built so far is yours to use:\n\n" + done})
        else:
            emit("message", {"text": "Stopped before the application was built. Press Build to carry on "
                                     "from where it stopped — what landed is kept."})
    except Exception:  # noqa: BLE001 — never let the announcement fail the stop
        logger.warning("[blueprint] could not announce the stop", exc_info=True)


def _approve_requirements(output_dir: str, app_root: str, *, emit, app_name: str = "",
                          message: str = "") -> dict:
    """Yes to the requirements: lock them, then work out the product model.

    The answer is recorded against exactly the requirements on screen (§95
    `understanding`, fingerprinted over their text), the state walks from the
    requirements' review into PLANNING, and the model's nodes run. The run
    stops at the product model's review; nothing is built from here."""
    from services.blueprint import approval as _approval
    from services.blueprint.orchestrator import IllegalTransition, transition
    from services.blueprint.service import BlueprintService
    from services.smith import gates as _gates

    running = build_in_flight(output_dir)
    if running is not None:
        emit("message", {"text": busy_message(running), "status": "reported"})
        return {"status": "busy", "run": running}
    svc = BlueprintService.load(output_dir=output_dir)
    _advance_state_to_review(svc)
    _approval.record(svc, _gates.APPROVAL_GATE[_gates.REQUIREMENTS], message_id=message[:200])
    try:
        transition(svc, "PLANNING")
    except IllegalTransition:
        logger.info("[blueprint] %s: requirements approved at %s", Path(output_dir).name,
                    svc.doc.get("state"))
    shown = _gates.versions(output_dir, _gates.REQUIREMENTS)
    version = f" v{shown[-1]['version']}" if shown else ""
    emit("message", {"text": (f"Requirements{version} are locked. Now I'm working out what the app is "
                              "made of — its modules, and in each the screens, records and "
                              "connections — so you can see all of it before anything is built.")})
    out = _run_dag(output_dir, app_root, "", approved=False, emit=emit, app_name=app_name,
                   phase="model")
    doc = BlueprintService.load(output_dir=output_dir).doc
    failed = [f.get("node") for f in ((out.get("report") or {}).get("failed") or [])]
    if doc.get("pages") and not failed:
        emit("message", {"text": _gates.say_model(doc), "status": "asked"})
    elif out.get("status") != "busy":
        # SAID, NOT LEFT FOR THE STAGE LIST TO IMPLY. The review still shows
        # what was worked out; Build finishes the rest before building.
        emit("message", {"text": ("I couldn't finish working out the product model"
                                  + (f" ({', '.join(labelled for labelled in failed if labelled)})"
                                     if failed else "")
                                  + ". What I have is on the right. Tell me what to change, or "
                                  "press Build app — the build finishes the model first."),
                         "status": "needs_user"})
    return out


def _detail_new_records(svc: Any, reasoning: Any = None) -> None:
    """Fields for records a model change just named — the DAG's own
    `entity_fields`, which authors only the records that have none yet."""
    from services.blueprint.executors import RunUsage, make_executor, tiered_router
    from services.blueprint.orchestrator import run

    router = tiered_router(reasoning=reasoning)
    run(svc, make_executor(svc, router, usage=RunUsage.for_app(svc, phase="change"),
                           reasoning=reasoning),
        plan=["entity_fields"], commit=True)


def _gate_turn(svc: Any, gate: str, output_dir: str, app_root: str, req: Any, *, emit,
               app_name: str = "") -> dict | None:
    """One message at a review. None when it is not about what is on screen,
    so the ordinary turn takes it."""
    from services.smith import gates as _gates

    history = [(t.role, t.text) for t in req.history if t.text]
    try:
        turn = _gates.interpret(svc.doc, gate, req.message, history)
    except Exception as exc:  # noqa: BLE001 — an unread message goes to the ordinary turn
        logger.warning("[gates] could not interpret %r: %s", req.message[:80], exc)
        return None
    kind = str(turn.get("kind") or "other")
    if kind == "other":
        return None
    if kind == "question":
        emit("message", {"text": str(turn.get("answer") or "").strip()
                         or "Ask me about any of it — I'll answer from what's on the right.",
                         "status": "reported"})
        return {"status": "reported"}
    if kind == "approve":
        if gate == _gates.REQUIREMENTS:
            return _approve_requirements(output_dir, app_root, emit=emit, app_name=app_name,
                                         message=req.message)
        emit("message", {"text": ("Good. Build the whole app now, or tick the modules on the right "
                                  "and build only those first?"),
                         "options": ["Build the whole app"], "status": "asked"})
        return {"status": "asked"}
    running = build_in_flight(output_dir)
    if running is not None:
        emit("message", {"text": busy_message(running), "status": "reported"})
        return {"status": "busy"}
    reasoning = lambda text, kind="reasoning", node="": emit(  # noqa: E731
        "thought", {"text": text, "kind": kind, "node": node})
    try:
        if gate == _gates.REQUIREMENTS:
            out = _gates.revise_requirements(svc, str(turn.get("brief") or ""),
                                             remove=list(turn.get("remove") or []),
                                             reword=list(turn.get("reword") or []),
                                             request=req.message, reasoning=reasoning,
                                             parts=list(turn.get("parts") or []),
                                             decline=list(turn.get("decline") or []))
            _names = {str(r.get("id")): str(r.get("description") or r.get("title") or "")
                      for r in (svc.doc.get("requirements") or []) if isinstance(r, dict)}
            text = _gates.say_requirements_change(out["diff"], out["version"],
                                                  declined=list(out.get("declined") or []),
                                                  reference=bool(out.get("reference")), names=_names)
        else:
            out = _gates.revise_model(svc, turn, request=req.message, reasoning=reasoning,
                                      detail=lambda s: _detail_new_records(s, reasoning))
            text = _gates.say_model_change(out)
    except _gates.GateChangeError as exc:
        emit("message", {"text": f"I couldn't make that change: {exc} Nothing was changed — "
                                 "say it another way, or name the item you mean.",
                         "status": "needs_user"})
        return {"status": "needs_user"}
    # A CHANGE THAT MAKES THE APP TAKE MONEY ASKS HOW, here too: "take payments
    # for the memberships" before the app is modelled came through this door,
    # and nothing asked which of the organisation's gateways it uses.
    _options: list[str] = []
    try:
        from services.payments.app_payments import sense_after_change
        _sensed = sense_after_change(output_dir, req.message)
        if _sensed:
            text = f"{text}\n\n{_sensed['said']}"
            _options = list(_sensed.get("options") or [])
    except Exception:  # noqa: BLE001 — the change stands; the Payments tab can still be opened
        logger.exception("[gates] sensing payments after a change failed")
    emit("message", {"text": text, "status": "resolved", **({"options": _options} if _options else {})})
    emit("state", {"state": str(svc.doc.get("state") or "")})
    return {"status": "resolved", "gate": gate, "version": out.get("version")}


_REMOTE_VERIFY_CONSENTS = frozenset({
    "verify on my computer", "verify on my pc", "verify on my machine", "test on my computer",
    "verify it on my computer", "run the verify on my computer", "verify & fix on my computer",
    "verify and fix on my computer",
})


def _is_remote_verify_consent(message: str) -> bool:
    """Taking the "Verify on my computer" button (or typing it). The whole message, like the others."""
    m = " ".join((message or "").strip().lower().rstrip(".!").split())
    return m in _REMOTE_VERIFY_CONSENTS


def _is_verify_consent(message: str) -> bool:
    """Whether a message is the user taking the verify-and-fix offer. Precise on
    purpose — the offer's own option, the Verify & Fix chip's own sentences,
    and a few unambiguous phrasings — so a message that merely mentions
    verifying ("did you verify the login page?") does not silently launch a run.

    The chip sends "Verify the app and fix anything that's broken.", "Verify
    only the current page: /route" and "Verify only the critical journeys." —
    none of which the exact list held, so the click fell through to the chat
    turn and nothing verified. A message that OPENS with the verb is the ask;
    a question about a past run is not."""
    m = " ".join((message or "").strip().lower().split())
    if not m or "not now" in m or m.startswith("no") or m.startswith("don"):
        return False
    if _is_remote_verify_consent(message):
        return False   # its own run, on the person's computer: not this one
    if m in {
        "verify & fix", "verify and fix", "verify", "auto-verify and fix",
        "auto verify and fix", "yes verify", "verify it", "verify the app",
        "check and fix", "verify & fix it",
    }:
        return True
    if m.startswith(("did you", "have you", "were you", "did it", "can you verify",
                     "could you verify", "how do")):
        return False
    return m.startswith(("verify ", "verify.", "verify!", "auto-verify ",
                         "auto verify ", "check and fix "))


#: The whole message, not a word inside it: "build a dashboard" is a screen to
#: compose and "build it" is the go-ahead. Matched like `_is_verify_consent`,
#: which this follows — the offer's own words plus the obvious typed ones.
_BUILD_CONSENT = frozenset({
    "build", "build it", "build the app", "build the application", "make it",
    "go on then", "go ahead", "do it", "start", "start it", "yes build it",
    "build it now", "approve and build", "yes, build it", "go", "proceed",
    "ok build it", "let's build it", "lets build it",
    "build the whole app", "build app", "build the whole application",
})


#: Yes to a review, typed — the requirements' button in words. A whole
#: message, like the build consent above, so "approve the refund flow" is a
#: change to reason about and not a click.
_GATE_CONSENT = frozenset({
    "approve", "approved", "approve requirements", "approve the requirements",
    "looks good", "look good", "lgtm", "that's right", "thats right", "correct",
    "yes", "yes that's right", "lock them in", "lock these in", "lock it in",
    "all good", "perfect", "great", "fine", "ok", "okay",
})


def _is_gate_consent(message: str) -> bool:
    m = " ".join((message or "").strip().lower().rstrip(".!").split())
    return m in _GATE_CONSENT


def _said(message: str) -> str:
    return " ".join((message or "").strip().lower().rstrip(".!").split())


#: The whole list, asked for: every open fault, not one of them.
_WHOLE_LIST = re.compile(
    r"\b(fix|sort out|clear|resolve|address)\b.{0,40}\b(remaining|open|outstanding|all|every|rest of the|these)\b.{0,30}"
    r"\b(issue|problem|fault|error|bug|item)s?\b"
    r"|\breview (the app |the application |it )?(once |all )?again\b"
    r"|\bcheck (the )?(app|application|whole app)( once)? again\b"
    r"|\brun the checks? again\b|\bfix everything\b|\bfix (them )?all\b", re.I)


def _wants_the_whole_list(message: str, history: Any) -> bool:
    """Whether the person asked for every open fault to be fixed — in those
    words, or as a yes to the checks' own "Tell me to carry on". "Fix the
    remaining issues" used to be one Smith turn that fixed one button label
    in fifty minutes (pcn4owv7, 2026-10-15); the list is the checks' loop."""
    m = " ".join((message or "").strip().lower().split())
    if _WHOLE_LIST.search(m):
        return True
    from services.smith import confirm
    if not (confirm.is_yes(m) or m in ("carry on", "continue", "keep going", "go on")):
        return False
    last = ""
    for t in reversed(list(history or [])):
        role = getattr(t, "role", None) if not isinstance(t, (tuple, list)) else t[0]
        text = getattr(t, "text", None) if not isinstance(t, (tuple, list)) else t[1]
        if str(role) == "assistant" and str(text or "").strip():
            last = str(text)
            break
    return "tell me to carry on" in last.lower()


def _fix_everything(output_dir: Any, app_root: Any, emit: Any) -> dict:
    """Check the whole application again, then fix every red it finds, each
    said here as it turns green — the checks' loop (`fix_to_green`), in the
    background, for up to its time cap. Started after this turn ends, by
    `_after_turn`, like the checks after a build."""
    from services.blueprint.fix_to_green import FIX_MINUTES
    going = run_registry.ledger_snapshot(output_dir, turns=False)
    if going and going.get("active") and str(going.get("phase") or "") == "checking":
        started = time.strftime("%H:%M UTC", time.gmtime(going.get("startedAt") or time.time()))
        emit("message", {"text": (f"A check of the whole application is already running (since {started}). "
                                  "I'll say each fault here as it turns green; nothing for you to do."),
                         "status": "reported"})
        return {"status": "reported"}
    emit("message", {"text": ("Checking the whole application again first — every page as every kind of person, "
                              "every process and rule — then working through everything that fails, by cause, "
                              f"for up to {FIX_MINUTES} minutes. I'll say each one here as it turns green. "
                              "The app stays usable meanwhile."),
                     "status": "reported"})
    return {"status": "reported", "checks": {"pending": True, "output_dir": str(output_dir), "app_root": str(app_root)}}


#: How often a released turn says where it is, in seconds.
PROGRESS_EVERY_S = int(os.environ.get("FORGE_TURN_PROGRESS_S") or 300)


def progress_line(snapshot: dict | None) -> str | None:
    """The line a released turn posts: how long, and the step it is on; None
    when the snapshot shows nothing running."""
    if not snapshot or not snapshot.get("active"):
        return None
    minutes = int(max(0, int(snapshot.get("elapsedMs") or 0) // 60000))
    step = str(snapshot.get("step") or "").strip()
    if step:
        return f"Still at it ({minutes} min): {step}."
    # A BUILD HAS NO STEP LINE; IT HAS A STAGE AND A COUNT.
    stage = str(snapshot.get("stage") or "").strip()
    done, total = int(snapshot.get("nodesDone") or 0), int(snapshot.get("nodesTotal") or 0)
    where = f" at {stage}" if stage else ""
    count = f", {done} of {total} steps done" if total else ""
    return f"Still building ({minutes} min){where}{count}." if (stage or total) else f"Still at it ({minutes} min)."


async def _post_progress(inner: Any, output_dir: Any, emit: Any, *, every: float | None = None) -> None:
    """While a released turn runs: its step every `every` seconds; the moment
    its ledger stops pulsing, that it stopped and how to go on."""
    every = PROGRESS_EVERY_S if every is None else every
    while not inner.done():
        try:
            await asyncio.sleep(every)
        except asyncio.CancelledError:
            return
        if inner.done():
            return
        try:
            snap = run_registry.ledger_snapshot(output_dir)
        except Exception:  # noqa: BLE001 — a note, never the turn
            continue
        if snap is None:
            continue
        if not snap.get("active"):
            when = time.strftime("%H:%M UTC", time.gmtime(snap.get("endedAt") or time.time()))
            emit("message", {"text": (f"That turn stopped at {when} before it finished — its ledger went quiet. "
                                      "Say “carry on” and I will pick up from where it stopped."),
                             "status": "stopped"})
            return
        line = progress_line(snap)
        if line:
            emit("message", {"text": line, "status": "progress"})


def _yes_to_a_carry_on_offer(history: Any, message: str) -> bool:
    """Whether `message` is a plain yes and the last thing Smith said offered
    to carry on. "Go ahead", "yes", "ok", "please" after "Say “carry on” and I
    will keep at it" are that, not a build consent and not a new request."""
    from services.smith import confirm
    if not confirm.is_yes(message):
        return False
    last = ""
    for t in reversed(list(history or [])):
        role = getattr(t, "role", None) if not isinstance(t, (tuple, list)) else t[0]
        text = getattr(t, "text", None) if not isinstance(t, (tuple, list)) else t[1]
        if str(role) == "assistant" and str(text or "").strip():
            last = str(text)
            break
    return "carry on" in last.lower()


def _smith_is_waiting(output_dir: Any, message: str) -> bool:
    """Whether this message is a plain yes to a question Smith asked and has
    not had answered — a confirmation, a plan, a clarifying question — so it
    goes to Smith and not to the build shortcuts here. Only a plain yes:
    "build app" said while Smith waits is still a build."""
    from pathlib import Path as _P
    from services.smith import confirm, pending_ask, plan
    if not confirm.is_yes(message):
        return False
    return any((_P(output_dir) / p).exists()
               for p in (confirm.PENDING_PATH, plan.PENDING_PATH, pending_ask.PENDING_PATH))


#: The rebuild question's own buttons (see "It is already built from this
#: definition"). Each does what it says: none of them fell anywhere before —
#: "Build it again anyway" and "Show me the screens" reached Smith as changes.
_FORCED_REBUILD = frozenset({"build it again anyway", "build it again", "rebuild it anyway",
                             "rebuild anyway"})
_SHOW_SCREENS = "show me the screens"
_CHANGE_FIRST = "nothing, i'll change something first"


def _is_forced_rebuild(message: str) -> bool:
    return _said(message) in _FORCED_REBUILD


def _rebuild_guard_answer(message: str, doc: dict) -> str | None:
    """The reply to "Show me the screens" or "Nothing, I'll change something
    first", or None for anything else."""
    m = _said(message)
    if m == _CHANGE_FIRST.rstrip("."):
        return "Right — nothing rebuilt. Tell me what to change and I will make it."
    if m != _SHOW_SCREENS:
        return None
    pages = [p for p in (doc or {}).get("pages") or []
             if isinstance(p, dict) and str(p.get("status") or "").upper() != "DEPRECATED"]
    if not pages:
        return "There are no screens yet. Tell me what the app should show."
    lines = [f"- **{p.get('name') or p.get('id')}** — `{p.get('route') or ''}`" for p in pages]
    return ("These are the screens, as built:\n" + "\n".join(lines)
            + "\n\nOpen the Preview to click through them, or tell me what to change.")


def _is_build_consent(message: str) -> bool:
    """Whether a message IS the go-ahead to build.

    A layman types it and used to be handed a description of a card. The
    approval gate is not bypassed by this — the caller records the approval
    exactly as the card does, and a definition that changed since the last
    approval is still refused as stale.
    """
    m = " ".join((message or "").strip().lower().rstrip(".!").split())
    return m in _BUILD_CONSENT


#: The three scopes, in the words the chip already uses so both paths agree.
#: The first two carry their own scope; the third is the whole application and
#: says so, which is what makes choosing it a decision rather than a default.
_VERIFY_SCOPES = ("Verify only the critical journeys.",
                  "Verify the whole application — every page",
                  "Not now")


def _scope_was_chosen(message: str) -> bool:
    """Whether this message is already an answer to the scope question, so the
    question is asked once rather than every time the answer comes back."""
    m = " ".join((message or "").strip().lower().split())
    return any(m == s.lower().rstrip(".") or m == s.lower() for s in _VERIFY_SCOPES) \
        or "whole application" in m or "critical journey" in m


#: Turning an offer down, as a whole message. Smith offered these words; it
#: should not then hand them to the architect as a change to interpret.
_DECLINED = frozenset({"not now", "no", "no thanks", "no thank you", "nope",
                       "later", "maybe later", "not yet", "skip", "skip it",
                       "nothing", "leave it", "no, leave it"})


def _verify_scope(message: str, doc: dict | None = None) -> list[str] | None:
    """The routes a verify ask narrows to — "verify only the current page:
    /admin/foo", or the critical journeys the Blueprint declares
    (`journeys.critical_journey_routes`) — or ``None`` for the whole app."""
    if doc is not None and "critical journey" in " ".join((message or "").lower().split()):
        from services.blueprint.journeys import critical_journey_routes
        return critical_journey_routes(doc) or None
    m = re.search(r"only\s+the\s+current\s+page[:\s]+([/\w\-\[\]\.]+)",
                  message or "", re.IGNORECASE)
    if not m:
        return None
    route = m.group(1).rstrip(".,")
    return [route if route.startswith("/") else "/" + route]


def _review_coded(output_dir: str, app_root: str, *, emit, routes: list[str] | None = None) -> None:
    """Verify & fix for an app written as React (`review_coded_pages`), told
    in the chat's own review events and a plain summary at the end."""
    from services.blueprint.orchestrator import review_coded_pages
    from services.blueprint.page_review import ReviewUnavailable
    from services.blueprint.service import BlueprintService

    svc = BlueprintService.load(output_dir=output_dir)
    pages = {str(p.get("id")): p for p in svc.doc.get("pages") or []}
    route_of = {pid: str(p.get("route") or pid) for pid, p in pages.items()}
    only = ({pid for pid, r in route_of.items() if r in set(routes)} if routes else None)
    emit("review", {"phase": "start"})
    try:
        outcome = review_coded_pages(svc, app_root, only=only, emit=emit)
    except ReviewUnavailable as exc:
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": f"I couldn't check the pages in a browser here: {exc}."})
        return
    report = outcome.get("pages") or {}
    rewritten = [route_of.get(p, p) for p, r in report.items() if r.get("rewritten")]
    passing = [route_of.get(p, p) for p, r in report.items() if r.get("passed")]
    # A page the reviewer could not judge (no key, provider down) is neither
    # passing nor "below the bar": nobody scored it. What the browser itself proved
    # about it is still said, below.
    unrated = {route_of.get(p, p): r for p, r in report.items()
               if (r.get("review") or {}).get("unrated")}
    short = {route_of.get(p, p): r for p, r in report.items()
             if not r.get("passed") and (r.get("review") or {}).get("unrated") is None}
    emit("review", {"phase": "done", "skipped": False, "converged": not short and not unrated,
                    "recomposed": rewritten, "remaining": sorted(short),
                    "unrated": sorted(unrated), "refused": [], "unrepaired": []})
    parts = [f"I opened {len(report)} page{'s' if len(report) != 1 else ''} in a browser — "
             "with data, with none, and on a record that doesn't exist — and pressed every "
             "button and link."]
    if rewritten:
        parts.append(f"I rewrote {len(rewritten)}: {', '.join(rewritten)}.")
    if passing:
        parts.append(f"{len(passing)} {'pass' if len(passing) != 1 else 'passes'} the review.")
    for route, r in sorted(short.items()):
        v = r.get("review") or {}
        why = (v.get("broken") or [None])[0] or next(
            (f"{i.get('where')}: {i.get('problem')}" for i in v.get("issues") or []), "")
        score = (r.get("scores") or [None])[-1]
        parts.append(f"{route} is still below the bar ({score}/10){': ' + why[:160] if why else ''}.")
    if unrated:
        reason = next(iter(unrated.values())).get("review", {}).get("unrated", "")
        parts.append(f"I could not have {len(unrated)} page{'s' if len(unrated) != 1 else ''} judged for how "
                     f"{'they look' if len(unrated) != 1 else 'it looks'} — the reviewer model did not answer "
                     f"({reason[:140]}) — so nothing was scored or rewritten.")
        for route, r in sorted(unrated.items()):
            found = (r.get("review") or {}).get("broken") or []
            if found:
                parts.append(f"The browser found on {route}: {found[0][:150]}"
                             + (f" (and {len(found) - 1} more)" if len(found) > 1 else "") + ".")
    # A screen whose page step failed has no code to open; it is named, not
    # passed over — the person asks for it to be built.
    from services.blueprint.page_review import unbuilt_pages
    never = [p for p in unbuilt_pages(svc.doc) if only is None or str(p.get("id")) in only]
    if never:
        parts.append("Never built, so not checked: " + ", ".join(f"{p.get('name')} ({p.get('route')})" for p in never)
                     + ". Ask me to build " + ("it" if len(never) == 1 else "them") + ".")
    emit("message", {"text": " ".join(parts)})


#: Taking the offer to have each page's LOOK rated by the reviewer model. The whole message,
#: like the other consents: a message that merely mentions "how it looks" is not it.
_LOOK_OPTIONS = ("Rate how it looks", "Not now")
_LOOK_CONSENTS = frozenset({"rate how it looks", "rate the look", "yes rate how it looks",
                            "review how it looks", "rate how the pages look", "yes, rate how it looks"})


def _is_look_consent(message: str) -> bool:
    m = " ".join((message or "").strip().lower().rstrip(".!").split())
    return m in _LOOK_CONSENTS


def _run_smith_review(output_dir: str, app_root: str, *, emit,
                      app_name: str = "", routes: list[str] | None = None,
                      journeys: bool = True) -> None:
    """Verify & fix: act out the Blueprint's journeys, then open every page in a browser.

    Quick, on a COPY of the data: see `services.blueprint.verify_run`. No model writes or judges anything; a small model may be
    asked which button a journey's step presses when the screen's code cannot say (its spend is recorded under "verify").
    It says what it found and changes nothing; how each page LOOKS is offered afterwards
    as its own, paid ask (`_run_look_review`). `routes` narrows the page checks;
    `journeys=False` skips the journeys ("verify only this page").
    """
    from services.blueprint.page_review import ReviewUnavailable
    from services.blueprint.service import BlueprintService
    from services.blueprint.verify_run import broken_flows, summarize, verify_app

    emit("review", {"phase": "start"})
    try:
        svc = BlueprintService.load(output_dir=output_dir)
        emit("message", {"text": ("I'll use your app the way a person would: on a computer first, then on a phone-sized "
                                  "screen, and I'll open every page. I work on a copy of your data, so nothing real is "
                                  "touched. This takes a few minutes.") if journeys else
                         "I'll open that page in a browser and press everything on it. It works on a copy of your data."})
        # The journeys may ask a small model which button a step presses (`journey_verifier.control_resolver`): that spend is
        # the application's and is written to the ledger like any other (PR #39 review, 2026-12-02).
        from services.build_usage import usage_scope
        with usage_scope(agent="verify", output_dir=str(output_dir), kind="review"):
            result = verify_app(svc, app_root, emit=emit, routes=routes, journeys=journeys)
    except ReviewUnavailable as exc:
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": f"I couldn't start the app to check it: {exc}. Nothing was changed."})
        return
    except Exception as exc:  # noqa: BLE001 — said, not crashed
        logger.warning("[verify] failed for %s: %s", Path(output_dir).name, exc)
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": ("I couldn't finish checking the app "
                                  f"({str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__}). "
                                  "Nothing was changed.")})
        return
    j, p = result.get("journeys") or {}, result.get("pages") or {}
    # settled: a retry that passed is a pass; a console warning is not a break. The phone app's
    # journeys count like the web's.
    broken = broken_flows(j.get("results") or []) + broken_flows((result.get("native") or {}).get("results") or [])
    remaining = sorted((p.get("findings") or {}).keys())
    emit("review", {"phase": "done", "skipped": False, "converged": not broken and not remaining,
                    "recomposed": [], "remaining": remaining, "refused": [], "unrepaired": []})
    emit("message", {"text": summarize(result)})
    # WHAT BROKE CAN BE FIXED, BUT ONLY IF THE PERSON SAYS SO: the fix is model calls, and it changes their app.
    from services.blueprint import journey_fix
    failed = journey_fix.failures_of(result)
    try:
        journey_fix.save(output_dir, failed)
    except OSError:
        failed = []
    if failed:
        emit("message", {"text": ("Want me to try to fix the things that didn't work? I fix one at a time, check "
                                  "again only those, and try up to three times each. It uses the model, so it "
                                  "costs money. Anything I can't fix, I put back exactly as it was."),
                         "options": list(_FIX_OPTIONS), "status": "asked"})
        return
    emit("message", {"text": ("Want me to also have a reviewer model rate how each page looks? It uses the model "
                              "and, on a big app, can take fifteen to twenty-five minutes."),
                     "options": list(_LOOK_OPTIONS), "status": "asked"})


#: Taking the offer to fix what the journeys found broken. The whole message, like the other consents.
_FIX_OPTIONS = ("Fix these", "Rate how it looks", "Not now")
_FIX_CONSENTS = frozenset({"fix these", "fix them", "yes fix these", "yes, fix these", "fix the journeys",
                           "fix what is broken", "fix the broken journeys"})


def _is_fix_consent(message: str) -> bool:
    m = " ".join((message or "").strip().lower().rstrip(".!").split())
    return m in _FIX_CONSENTS


def _run_fix_review(output_dir: str, app_root: str, *, emit, app_name: str = "") -> None:
    """Fix the journeys the last Verify & fix found broken (`services.blueprint.journey_fix`): one at a time, then run
    only those journeys again on a copy of the data, up to three tries; what still fails is put back as it was."""
    from services.blueprint import journey_fix
    from services.blueprint.executors import RunUsage, tiered_router
    from services.blueprint.page_review import ReviewUnavailable, RunningApp
    from services.blueprint.service import BlueprintService
    from services.blueprint import verify_run
    from services.build_usage import usage_scope

    failed = journey_fix.load(output_dir)
    if not failed:
        emit("message", {"text": "There is nothing to fix from the last check. Say `verify` and I will look again."})
        return
    try:
        with journey_fix.single_flight(output_dir):
            _run_fix_review_locked(output_dir, app_root, failed, emit=emit)
    except journey_fix.AlreadyRunning:
        emit("message", {"text": "I'm already fixing things for this app. I'll tell you here when that is done."})


def _run_fix_review_locked(output_dir: str, app_root: str, failed: list, *, emit) -> None:
    from services.blueprint import journey_fix
    from services.blueprint.executors import RunUsage, tiered_router
    from services.blueprint.page_review import ReviewUnavailable, RunningApp
    from services.blueprint.service import BlueprintService
    from services.blueprint import verify_run
    from services.build_usage import usage_scope

    emit("review", {"phase": "start"})
    emit("message", {"text": f"I'll try to fix {len(failed)} thing{'s' if len(failed) != 1 else ''}, one at a time."})
    svc = BlueprintService.load(output_dir=output_dir)
    router = tiered_router()
    clients = {"web": router.for_task("page_code", "ui_engineer"),
               "phone": router.for_task("native_code", "native_engineer")}

    def rerun(todo: list[dict[str, Any]]) -> list[dict[str, Any]]:
        web = [f["slug"] for f in todo if f["target"] == "web"]
        phone = [f["slug"] for f in todo if f["target"] == "phone"]
        routes = [f["slug"] for f in todo if f["target"] == "page"]
        view = None
        result: dict[str, Any] = {}
        with RunningApp(Path(app_root), on_wait=verify_run.waiting_notice(emit)) as app:
            from services.journey_verifier.harness import reset_test_credentials
            reset_test_credentials(app_root)               # a fresh copy of the data
            try:
                view = verify_run._open_view(emit, Path(output_dir).name)
                fdir = view.dir if view else None
                if web:
                    result["journeys"] = verify_run._walk_journeys(Path(app_root), app, None, fdir, only=web)
                if phone:
                    svc2 = BlueprintService.load(output_dir=output_dir)
                    nat = verify_run._walk_native_journeys(svc2, Path(app_root), app, fdir, only=phone)
                    if nat is not None:
                        result["native"] = nat
                if routes:
                    result["pages"] = verify_run._check_pages(BlueprintService.load(output_dir=output_dir), app, routes, fdir)
            finally:
                verify_run._close_view(view, emit)
        # A journey that could not be run again is still failing: nothing proved it works.
        now = journey_fix.failures_of(result)
        # (A journey the server stopped answering for was not run again either: `failures_of` leaves it out, so it must not count here.)
        _env = verify_run.is_environmental
        ran = {("web", r["slug"]) for r in (result.get("journeys") or {}).get("results") or [] if not _env(str(r.get("failure") or ""))} | \
              {("phone", r["slug"]) for r in (result.get("native") or {}).get("results") or [] if not _env(str(r.get("failure") or ""))}
        if routes and (result.get("pages") or {}).get("ran"):
            ran |= {("page", rt) for rt in routes}          # a page that was opened again, whatever it showed
        missing = [f for f in todo if (f["target"], f["slug"]) not in ran]
        return now + [{**f, "failure": "it could not be run again"} for f in missing]

    try:
        with usage_scope(agent="journey_fix", output_dir=str(output_dir), kind="review"):
            usage = RunUsage.for_app(svc, phase="review")
            from config import FORGE_FIX_BUDGET_USD
            import time as _time
            started = _time.time()
            # The spend is recorded under the folder's name by a run's own scope and under the Blueprint's id by a fix's calls.
            app_id = {Path(output_dir).name, str((svc.doc.get("application") or {}).get("id") or "")}
            emit("message", {"text": ("I will spend at most "
                                      + (f"${FORGE_FIX_BUDGET_USD:.2f}" if FORGE_FIX_BUDGET_USD else "no set limit")
                                      + " on this.")})
            outcome = journey_fix.fix_failures(
                svc, app_root, failed, clients, rerun=rerun, emit=emit, usage=usage,
                budget_usd=FORGE_FIX_BUDGET_USD, spent=lambda: journey_fix.spent_since(app_id, started))
    except ReviewUnavailable as exc:
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": f"I couldn't start the app to check the fixes: {exc}. Nothing was kept."})
        return
    except Exception as exc:  # noqa: BLE001 — said, not crashed
        logger.warning("[fix] failed for %s: %s", Path(output_dir).name, exc)
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": ("I couldn't finish fixing "
                                  f"({str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__}).")})
        return
    emit("review", {"phase": "done", "skipped": False, "converged": not outcome["left"],
                    "recomposed": [f["name"] for f in outcome["fixed"]],
                    "remaining": [f["name"] for f in outcome["left"]], "refused": [], "unrepaired": []})
    journey_fix.save(output_dir, outcome["left"])
    emit("message", {"text": journey_fix.said(outcome)})


def _runner_card(token: str) -> str:
    """What the person is told to do on their own computer."""
    from config import FORGE_PUBLIC_URL
    server = FORGE_PUBLIC_URL
    return (
        "A copy of your app is running here and waiting for your computer. To walk it in a Chrome window on YOUR computer:\n\n"
        f"1. Download the runner: {server}/api/remote-verify/runner.mjs  (save it as forge_runner.mjs)\n"
        "2. In a terminal, run:\n\n"
        f"    node forge_runner.mjs {server} {token}\n\n"
        "You need Node 18 or newer. The first time, it installs Playwright and Chrome (about 150 MB). "
        "The app and its data stay here; your computer only draws the pages and clicks. "
        "It works on a copy of your data. I'll wait up to ten minutes for it to connect."
    )


def _run_remote_review(output_dir: str, app_root: str, *, emit, app_name: str = "") -> None:
    """Verify with Chrome on the person's own computer: bring up the app copy, hand them the command,
    wait for their runner, and say what it found in the same words as Verify & fix.

    Only the website's journeys are walked this way: the phone screens and the page checks still
    need the app's own machine, and the report says so rather than passing over them.
    """
    from services import remote_verify
    from services.blueprint.verify_run import REMOTE_NOT_RUN, broken_flows, summarize

    emit("review", {"phase": "start"})
    emit("message", {"text": "I'll start a copy of your app here, with a copy of your data. A moment."})

    def finish(skipped: bool, *, converged: bool = False) -> None:
        emit("review", {"phase": "done", "skipped": skipped, "converged": converged,
                        "recomposed": [], "remaining": [], "refused": [], "unrepaired": []})

    try:
        run = remote_verify.start(output_dir, app_root)
        remote_verify.wait_for(run, "ready", 600)
    except Exception as exc:  # noqa: BLE001 — said, not crashed
        logger.warning("[remote-verify] could not start for %s: %s", Path(output_dir).name, exc)
        finish(True)
        emit("message", {"text": "I couldn't start the app to check it. Nothing was changed."})
        return
    if run.status not in ("ready", "running"):
        finish(True)
        emit("message", {"text": f"I couldn't start the app to check it ({(run.error or 'it did not come up')[:160]}). "
                                 "Nothing was changed."})
        remote_verify.abandon(run, run.error or "did not start")
        return

    emit("message", {"text": _runner_card(run.token), "status": "asked"})
    if not remote_verify.wait_until_claimed(run):
        finish(True)
        emit("message", {"text": "Nothing connected within ten minutes, so I shut the copy down. "
                                 "Choose \"Verify on my computer\" again when you're ready.",
                         "options": [REMOTE_VERIFY_OPTION, "Verify & fix"], "status": "asked"})
        return
    emit("message", {"text": "Your computer connected. It is walking the journeys now: watch the Chrome window. "
                             "This takes a few minutes."})
    remote_verify.wait_for(run, "finished", remote_verify.RUN_TTL_S)
    if run.results is None:
        finish(True)
        emit("message", {"text": "The runner never sent its results, so I have nothing to report. "
                                 "The copy is shut down and nothing was changed.",
                         "options": [REMOTE_VERIFY_OPTION, "Verify & fix"], "status": "asked"})
        return
    broken = broken_flows(run.results.get("results") or [])
    finish(False, converged=not broken and bool(run.results.get("ran")))
    emit("message", {"text": summarize({"journeys": run.results, "pages": {"ran": False}}) + "\n\n" + REMOTE_NOT_RUN})


def _run_look_review(output_dir: str, app_root: str, *, emit,
                     app_name: str = "", routes: list[str] | None = None) -> None:
    """Smith's OUTER render loop: review the built app, re-compose the pages a
    visual review flags, rebuild, review again — bounded. Best-effort and a
    clean no-op when the app cannot be screenshotted; it must never fail a build
    that otherwise succeeded.

    The loop's control flow lives in ``services.smith.review_loop``; this binds
    it to the real critique (screenshots + the vision critic) and the real
    re-compose (drop the flagged pages' layouts, leave their briefs in the
    transient file the composer reads, and re-run the build as a resume). The
    re-run passes ``announce_completion=False`` so the sub-builds do not each
    re-announce "built" — the loop narrates its own rounds instead.
    """
    # CODED PAGES ARE REVIEWED WHERE THEY ARE WRITTEN. The loop below drops a
    # page's layout and rebuilds — right for a page that IS its layout, and a
    # no-op for one written as React, whose rebuild is the same template. So
    # an app with coded pages gets the page review: every page opened, empty
    # and on a missing record, every control pressed, judged, and the weak
    # ones rewritten by their author.
    try:
        from services.blueprint.service import BlueprintService as _BS
        if (_BS.load(output_dir=output_dir).doc.get("pageCode") or []):
            _review_coded(output_dir, app_root, emit=emit, routes=routes)
            return
    except Exception as exc:  # noqa: BLE001 — fall through to say so below
        logger.warning("[review] coded review failed for %s: %s", Path(output_dir).name, exc)
        emit("review", {"phase": "done", "skipped": True})
        emit("message", {"text": ("I couldn't finish checking the pages "
                                  f"({str(exc).splitlines()[0][:160]}). The app is unchanged.")})
        return
    try:
        from services.blueprint.service import BlueprintService
        from services.smith.review_loop import run_review_loop
        from services.smith.review_wiring import (
            make_critique, invalidate_for_recompose,
            write_review_briefs, clear_review_briefs,
            layouts_of, restore_refused_layouts, refused_pages,
            unrepaired_pages, Rebuilt,
        )
        from services.smith.review_gaps import settle_crud_gaps
    except Exception as exc:  # noqa: BLE001
        logger.info("[review] unavailable: %s", exc)
        return

    def read_doc() -> dict:
        # Fresh each call, so a re-review sees the rebuilt document.
        return BlueprintService.load(output_dir=output_dir).doc

    def _routes_for(page_ids: list[str]) -> list[str]:
        by_id = {str(p.get("id")): str(p.get("route") or p.get("id"))
                 for p in (read_doc().get("pages") or []) if isinstance(p, dict)}
        return [by_id.get(pid, pid) for pid in page_ids]

    def settle(_only: set[str] | None) -> dict[str, str]:
        # What the Blueprint itself lacks for a page to be composable — a
        # declared Delete with no delete workflow — declared before any page
        # is re-composed, so the composer has the target and not a guess.
        svc = BlueprintService.load(output_dir=output_dir)
        return settle_crud_gaps(svc, emit=emit)

    def recompose_and_rebuild(briefs: dict) -> Rebuilt:
        svc = BlueprintService.load(output_dir=output_dir)
        before = layouts_of(svc.doc, briefs)
        hit = invalidate_for_recompose(svc.doc, briefs)
        if not hit:
            return Rebuilt()
        svc.save()
        write_review_briefs(output_dir, {pid: briefs[pid] for pid in hit})
        emit("review", {"phase": "fixing", "pages": _routes_for(hit)})
        try:
            built = _run_dag(output_dir, app_root, "", approved=True, emit=emit,
                             app_name=app_name, announce_completion=False)
        finally:
            clear_review_briefs(output_dir)
        # A REFUSED RE-COMPOSE LEAVES THE PAGE AS IT WAS, NOT AS NOTHING. The
        # layout was dropped so the resume would re-compose it; when the
        # composer produced no tree the contract accepts, the Blueprint held
        # no tree at all for a route it serves. Restore the pre-image and
        # report the refusal so the loop does not spend a round repeating it.
        refused = refused_pages(built)
        if refused:
            svc = BlueprintService.load(output_dir=output_dir)
            if restore_refused_layouts(svc.doc, before, refused):
                svc.save()
        # THE OBSERVER'S VERDICT IS THE ROUND'S VERDICT. A page it flagged
        # unrepaired has had its repairs; the next round would pay the same
        # chain — compose, judge, repair, judge — to reach the same line.
        return Rebuilt(refused=refused, unrepaired=unrepaired_pages(built))

    emit("review", {"phase": "start"})
    try:
        outcome = run_review_loop(
            read_doc=read_doc,
            critique=make_critique(output_dir, read_doc, emit, routes=routes),
            recompose_and_rebuild=recompose_and_rebuild,
            emit=emit,
            settle=settle,
        )
    except Exception as exc:  # noqa: BLE001 — a review never breaks a build
        logger.warning("[review] loop failed for %s: %s",
                       Path(output_dir).name, exc)
        emit("review", {"phase": "done", "skipped": True})
        return

    logger.info("[review] %s: %s", Path(output_dir).name, outcome.summary())
    emit("review", {"phase": "done",
                    "skipped": bool(outcome.skipped),
                    "converged": outcome.converged,
                    "recomposed": _routes_for(outcome.recomposed),
                    "remaining": _routes_for(sorted(outcome.remaining)),
                    "refused": _routes_for(sorted(outcome.refused)),
                    "unrepaired": _routes_for(sorted(outcome.unrepaired))})
    if not outcome.rounds:
        return  # nothing reviewed, or nothing needed fixing — say nothing
    n = len(outcome.recomposed)
    page_word = "page" if n == 1 else "pages"
    if outcome.skipped:
        why = f" ({outcome.skipped_because})" if outcome.skipped_because else ""
        emit("message", {
            "text": (f"I re-composed {n} {page_word} and the build finished, but I "
                     f"could not open the rebuilt app to check them{why}. The "
                     f"pages are in place. Say verify and I'll look at them again."),
            "options": ["Verify & fix"],
        })
        return
    if outcome.converged:
        emit("message", {"text":
            f"I reviewed the built app and re-composed {n} {page_word} that "
            f"weren't right — it looks good now."})
        return
    parts = [f"I reviewed the build and re-composed {n} {page_word}."]
    if outcome.refused:
        # Say WHICH page could not be redone and WHY — the refusal names the
        # contract problem — instead of counting it among "still had issues".
        for pid, why in sorted(outcome.refused.items()):
            route = _routes_for([pid])[0]
            parts.append(f"I couldn't re-compose {route}: {why.split(';')[0].strip()}")
    if outcome.unrepaired:
        # The composer's best answer stands; say what it still misses and
        # that a further round would not change the verdict.
        for pid, why in sorted(outcome.unrepaired.items()):
            route = _routes_for([pid])[0]
            parts.append(f"{route} is composed but still misses: "
                         f"{why.split(';')[0].strip()} — left as is rather than "
                         f"spending another round on the same verdict.")
    r = len(outcome.remaining)
    if r:
        parts.append(f"{r} still had issues I couldn't fully resolve in "
                     f"{outcome.rounds} rounds — worth a look.")
    emit("message", {"text": " ".join(parts)})
