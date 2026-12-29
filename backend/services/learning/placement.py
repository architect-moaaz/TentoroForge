"""Where a lesson goes: which ladder, which rung, which scope, in which words.

The two ladders, highest rung first (a higher rung is harder to get wrong and
harder to undo):

    build:        platform_code > projection_rule > check > building_block > skill > prompt
    requirement:  platform_default > type_default > org_default > gate_question > agent_note

A rung is chosen from what the fault is. A fault a machine can see (a page no
menu reaches, a column the database lacks, an id that names nothing) is a
**check**: the observer finds it and sends the step back. A fault of judgement
(leaving out part of what was asked) is a **skill**: words the authoring agent
reads before it writes. The platform's own faults are **platform code**, drafted
as a pull request. A business rule is only ever a gate question or a check.

Scope: a lesson stands above one organisation only with three contributing
organisations behind it; otherwise it is the organisation's own.

The words are general: no app, person or value, and no example from one kind of
application.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from services.learning.causes import Cause
from services.learning.lessons import Draft

#: component → the agents that author it (skill_router.AGENTS).
AGENTS_FOR = {
    "requirements": ["requirement", "product_analysis"],
    "data_model": ["data_model"],
    "business_rules": ["business_rules", "security"],
    "workflows": ["workflow"],
    "pages": ["page_design", "ui_engineer", "solution_architecture"],
    "design": ["ui_director", "accessibility"],
    "integrations": ["integration"],
    "analytics": ["analytics"],
    "sign_in": ["security"],
    "words": ["page_design"],
    "languages": ["page_design"],
    "emails": ["page_design"],
}

#: A shape's guidance, in general words, and whether a machine can see it.
_GUIDANCE = {
    "leaves out what was asked": (
        "Before finishing, read each requirement this part claims and include every field, column, filter and "
        "item it asks for, under the names the requirement uses.", False),
    "has no place to do it": (
        "Every action a requirement names needs a page, view or step where the person it is for can do it. "
        "Add one, or say which requirement it waits on.", False),
    "is not reachable": (
        "Every page must be reachable from the navigation of each role that uses it.", True),
    "is never set or shown": (
        "Every value a page or step relies on must be set by some step, and shown where its requirement says.",
        False),
    "names something not defined": (
        "Refer only to requirements, entities, fields and steps that exist in the definition; check each id "
        "against it before writing.", True),
    "contradicts another part": (
        "Check what you write against the rest of the definition. Where two parts disagree, follow the "
        "requirement and say what you changed.", False),
    "is duplicated": (
        "Write each thing once; before adding one, look for an existing one with the same purpose.", True),
    "sample data does not fit": (
        "Sample rows must fit the fields they fill and the relations they belong to: each value of the "
        "right kind, each reference pointing at a row that exists.", True),
}

_RUNTIME_GUIDANCE = {
    "data_model": ("A page or step may read only the columns and tables the data model declares. Take names "
                   "from the data model, not from a requirement's wording.", True),
    "pages": ("A page must check that a value is there, and of the kind it expects, before using it.", False),
    "workflows": ("A step that writes a row must set every value the data model requires.", True),
    "integrations": ("A call to another service must check what came back before reading it as JSON.", False),
}


def _orgs(examples: list[dict[str, Any]]) -> Counter:
    return Counter(str(e.get("org_id")) for e in examples if e.get("org_id"))


def place(pattern: Any, cause: Cause, examples: list[dict[str, Any]], *,
          profiles: list[dict[str, Any]] | None = None) -> Draft:
    kind = getattr(pattern, "kind", "") or ""
    family = (getattr(pattern, "node", None) or "").split(":", 1)[0]
    shapes = [(e.get("payload") or {}).get("shape") for e in examples]
    shape = next((s for s in shapes if s and s != "other"), None)
    component = cause.component or getattr(pattern, "component", None) or "platform"

    ladder = "build"
    need = None
    if kind == "iteration":
        from services.learning import needs

        need = needs.get(next((str((e.get("payload") or {}).get("need")) for e in examples
                               if (e.get("payload") or {}).get("need")), ""))
    if need is not None:
        # Asked for after the build in several apps: first a question at the gate, never an assumption.
        ladder, rung, statement = "requirement", "gate_question", f"Ask at the gate: {need.question}"
        carrier = needs.carrier(need, rung)
        component = need.component
    elif kind == "build.run" or component == "platform":
        statement = ("The platform must finish or hand over a build that is running when it restarts, so no "
                     "build stops without saying why.")
        rung, carrier = "platform_code", {"kind": "pr", "title": "Builds survive a platform restart",
                                          "body": statement + "\n\nCause: " + cause.text}
    elif kind.startswith("runtime."):
        statement, checkable = _RUNTIME_GUIDANCE.get(component, (
            "Code must check what it reads before it uses it.", False))
        rung = "check" if checkable else "skill"
        carrier = ({"kind": "check", "describe": statement, "node": family or component}
                   if checkable else {"kind": "skill", "agents": AGENTS_FOR.get(component, []), "body": statement})
    else:
        statement, checkable = _GUIDANCE.get(shape or "", (
            f"Check this part against its requirements before finishing: {cause.text}", False))
        rung = "check" if checkable else "skill"
        carrier = ({"kind": "check", "describe": statement, "node": family or component, "shape": shape}
                   if checkable else {"kind": "skill", "agents": AGENTS_FOR.get(component, []), "body": statement})

    # A business rule is never assumed: a check, or a question at the gate.
    if component == "business_rules" and rung not in ("check", "gate_question"):
        rung, carrier = "check", {"kind": "check", "describe": statement, "node": family or component}

    from services.learning import scopes

    contributing = getattr(pattern, "contributing_orgs", 0) or 0
    climb = (getattr(pattern, "scope_hint", None) or {}).get("climb_to")
    scope: dict[str, Any] = dict(climb) if climb and contributing >= scopes.ORGS_ABOVE_ONE else \
        scopes.choose(examples, profiles or [])

    components = [component] if component == (getattr(pattern, "component", None) or component) else \
        [component, getattr(pattern, "component", None)]
    return Draft(
        statement=statement, cause=cause.text, components=[c for c in components if c], rung=rung,
        ladder=ladder, scope=scope,
        applies_when={"components": [c for c in components if c], "node": family or None, "shape": shape},
        carrier=carrier,
        evidence={"pattern": str(getattr(pattern, "id", "") or ""), "signature": getattr(pattern, "signature", None),
                  "apps": getattr(pattern, "apps", 0), "orgs": getattr(pattern, "orgs", 0),
                  "contributing_orgs": contributing, "events": getattr(pattern, "events", 0),
                  "examples": [e.get("id") for e in examples[:10]], "walked": cause.walked,
                  "cause_by": cause.by},
    )


def prove_static(draft: Draft) -> dict[str, Any]:
    """Phase 3's proof: the lesson is well formed and would reach someone. The replay
    library (Phase 4) replaces this with cases that must now pass."""
    carrier = draft.carrier or {}
    checks = [
        {"check": "has a statement", "passed": len(draft.statement.strip()) >= 20},
        {"check": "has a carrier", "passed": carrier.get("kind") in ("skill", "check", "pr", "gate_question",
                                                                     "default", "note")},
        {"check": "reaches an agent or a check", "passed": bool(carrier.get("agents") or carrier.get("node")
                                                                 or carrier.get("kind") in ("pr", "gate_question"))},
        {"check": "names its components", "passed": bool(draft.components)},
    ]
    return {"kind": "static", "passed": all(c["passed"] for c in checks), "checks": checks}
