"""The cause of a pattern, and the earliest component it starts in.

A fault shows where it is noticed: a page fails to render, a step is sent back.
Its cause is often further up. The walk goes upstream along the order an app is
built in:

    requirements → data model → business rules → workflows → pages → design

and stops at the first component where the fault could have been prevented.
Rules answer first, from what the evidence already says (the check that found
it, its shape, the component that wrote the failing file). A model, reading the
generalised evidence and the provenance, answers when the rules cannot, or to
sharpen what they found.

This is the proposer's work. The reviewer never reads the cause it writes,
only the evidence and the proof.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from services.learning.signatures import generalise

logger = logging.getLogger(__name__)

UPSTREAM = ("requirements", "data_model", "business_rules", "workflows", "pages", "design")
PROPOSER_MODEL = os.environ.get("FORGE_LEARNING_PROPOSER_MODEL", "claude-sonnet-5-5")


@dataclass
class Cause:
    text: str
    component: str
    confidence: float
    by: str
    walked: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


#: (pattern in the generalised words, earliest component, why) for runtime errors.
_RUNTIME = [
    (re.compile(r"column .* does not exist|relation .* does not exist|no such (column|table)", re.I), "data_model",
     "a page or step reads a column or table the database was never given"),
    (re.compile(r"invalid input syntax for type uuid", re.I), "pages",
     "a page passes something that is not an id where an id is expected"),
    (re.compile(r"null value in column .* violates not-null", re.I), "workflows",
     "a step writes a row without a value the data model requires"),
    (re.compile(r"operator does not exist", re.I), "data_model",
     "two columns that are compared were given different types"),
    (re.compile(r"cannot read propert", re.I), "pages",
     "a page uses a value before checking it is there"),
    (re.compile(r"unexpected end of json|unexpected token", re.I), "integrations",
     "a call returned something other than the JSON the app expected"),
]

#: A finding's shape → where it starts, and why.
_SHAPES = {
    "sample data does not fit": ("data_model", "sample rows were written without the fields and relations they belong to"),
    "is not reachable": ("pages", "a page was made with no way to get to it"),
    "has no place to do it": ("pages", "a requirement names an action no page or step lets a person do"),
    "is never set or shown": ("workflows", "a value something relies on is never set by any step, or never shown"),
    "names something not defined": ("requirements", "it points at a requirement, entity or field that does not exist"),
    "leaves out what was asked": (None, "it leaves out part of what its requirement asks for"),
    "contradicts another part": (None, "it disagrees with another part of the definition"),
    "is duplicated": (None, "the same thing was written twice"),
}


def by_rules(pattern: Any, examples: list[dict[str, Any]]) -> Cause:
    kind = getattr(pattern, "kind", "") or ""
    component = getattr(pattern, "component", None) or "platform"
    title = getattr(pattern, "title", "") or ""
    walked: list[dict[str, str]] = []
    if kind.startswith("runtime."):
        written = [((e.get("payload") or {}).get("written_by") or {}).get("component") for e in examples]
        written = [w for w in written if w]
        for pattern_re, earliest, why in _RUNTIME:
            if pattern_re.search(title):
                walked.append({"component": component, "finding": "where it showed"})
                if written:
                    walked.append({"component": written[0], "finding": "the step that wrote the failing file"})
                walked.append({"component": earliest, "finding": why})
                return Cause(f"At runtime, {why}.", earliest, 0.7, "rules", walked)
        if written:
            return Cause("The failing file was written by this step.", written[0], 0.5, "rules",
                         [{"component": written[0], "finding": "the step that wrote the failing file"}])
        return Cause("A runtime error with no known shape.", component, 0.3, "rules", walked)
    if kind == "build.run":
        return Cause("The platform stopped while a build ran.", "platform", 0.6, "rules",
                     [{"component": "platform", "finding": "a run ended without its process"}])
    shapes = [(e.get("payload") or {}).get("shape") for e in examples]
    shape = next((s for s in shapes if s and s != "other"), None)
    if shape in _SHAPES:
        earliest, why = _SHAPES[shape]
        earliest = earliest or component
        walked.append({"component": component, "finding": f"the step that was sent back: {shape}"})
        if earliest != component:
            walked.append({"component": earliest, "finding": why})
        return Cause(f"The step's output {why}.", earliest, 0.6 if earliest == component else 0.55, "rules", walked)
    return Cause("A finding with no known shape.", component, 0.3, "rules",
                 [{"component": component, "finding": "where it was found"}])


_PROMPT = """You find the cause of a fault that keeps happening when an application builder builds applications.

The builder makes each application in this order: requirements, data model, business rules, workflows, pages, design.
A fault is noticed in one place but often starts earlier. Walk upstream from where it was noticed and name the
earliest component where it could have been prevented.

The fault, in generalised words (names and values are replaced by placeholders):
{title}

Seen {events} times in {apps} applications. Noticed in: {component}. Kind: {kind}.

Examples, newest first:
{examples}

What the rules found first: {rules}

Reply with JSON only:
{{"cause": "one or two sentences, in general words, naming no application, person or value",
  "earliest_component": "one of requirements, data_model, business_rules, workflows, pages, design, integrations, platform",
  "walked": [{{"component": "...", "finding": "..."}}],
  "confidence": 0.0}}"""


def _example_lines(examples: list[dict[str, Any]]) -> str:
    lines = []
    for e in examples[:6]:
        p = e.get("payload") or {}
        words = p.get("reason") or p.get("message") or p.get("critic") or p.get("error") or ""
        wrote = (p.get("written_by") or {}).get("node")
        lines.append(f"- [{e.get('node') or ''}] {generalise(words, limit=300)}"
                     + (f" (file written by {wrote})" if wrote else ""))
    return "\n".join(lines) or "- (none)"


def by_model(pattern: Any, examples: list[dict[str, Any]], ruled: Cause) -> Cause | None:
    try:
        from services.llm_client import complete

        raw = complete(model=PROPOSER_MODEL, max_tokens=600, content=_PROMPT.format(
            title=getattr(pattern, "title", ""), events=getattr(pattern, "events", 0),
            apps=getattr(pattern, "apps", 0), component=getattr(pattern, "component", "") or "unknown",
            kind=getattr(pattern, "kind", ""), examples=_example_lines(examples),
            rules=f"{ruled.text} Earliest: {ruled.component}."))
    except Exception:  # noqa: BLE001
        logger.info("[learning] the cause model could not run", exc_info=True)
        return None
    m = re.search(r"\{.*\}", str(raw or ""), re.S)
    try:
        doc = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    component = str(doc.get("earliest_component") or "")
    if not doc.get("cause") or component not in UPSTREAM + ("integrations", "platform"):
        return None
    walked = [w for w in (doc.get("walked") or []) if isinstance(w, dict)][:8]
    return Cause(generalise(str(doc["cause"]), limit=600), component,
                 max(0.0, min(1.0, float(doc.get("confidence") or 0.5))), "model", walked)


def find(pattern: Any, examples: list[dict[str, Any]], *, use_model: bool = True) -> Cause:
    ruled = by_rules(pattern, examples)
    if not use_model or ruled.confidence >= 0.7:
        return ruled
    modelled = by_model(pattern, examples, ruled)
    return modelled if modelled and modelled.confidence >= ruled.confidence else ruled
