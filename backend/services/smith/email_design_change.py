"""How the application's emails look is Smith's to change.

The owner says it in words — the colours, the header, the footer, what one
kind of email says around its words, a new design a workflow step should use
— and the design (Blueprint `emails`) is changed through
`services.emails.design`, the module the designer screen saves through, so the
two never describe it differently. The words of each email still come from
where it is sent: a workflow's email step, or the platform's own message.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from services.llm_client import tell

logger = logging.getLogger(__name__)

VERBS = ("design_email",)
MAX_ATTEMPTS = 2

_BLOCK = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "type": {"type": "string", "enum": ["heading", "text", "content", "button", "code", "image", "divider", "spacer", "note"]},
        "text": {"type": "string"}, "href": {"type": "string"}, "src": {"type": "string"}, "alt": {"type": "string"},
        "width": {"type": "integer"},
        "align": {"type": "string", "enum": ["left", "center", "right"]},
        "size": {"type": "string", "enum": ["small", "medium", "large"]},
    },
    "required": ["id", "type"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "themeAll": {"type": "boolean"},
        "theme": {
            "type": "object",
            "properties": {
                "brandColor": {"type": "string"}, "onBrandColor": {"type": "string"},
                "backgroundColor": {"type": "string"}, "panelColor": {"type": "string"},
                "textColor": {"type": "string"}, "mutedColor": {"type": "string"},
                "font": {"type": "string"}, "radius": {"type": "integer"},
                "header": {"type": "string", "enum": ["band", "plain", "none"]},
                "logo": {"type": "string"},
                "buttonStyle": {"type": "string", "enum": ["filled", "outline"]},
                "footer": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "templates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"}, "name": {"type": "string"}, "on": {"type": "boolean"},
                    "subject": {"type": "string"}, "preheader": {"type": "string"},
                    "blocks": {"type": "array", "items": _BLOCK},
                },
                "required": ["key", "blocks"],
                "additionalProperties": False,
            },
        },
        "steps": {
            "type": "array",
            "description": "Workflow email steps whose design changes: the step and the design key it now uses.",
            "items": {
                "type": "object",
                "properties": {"workflowId": {"type": "string"}, "step": {"type": "string"}, "template": {"type": "string"}},
                "required": ["workflowId", "step", "template"],
                "additionalProperties": False,
            },
        },
        "note": {"type": "string", "description": "One or two sentences to the owner: what changed."},
    },
    "required": ["theme", "templates", "steps", "note"],
    "additionalProperties": False,
}


def _envelope(applied: bool, *, reason: str = "", diff: str = "", paths: list[str] | None = None, **more: Any) -> dict:
    return {"applied": applied, "reason": reason, "diff_summary": diff, "edited_paths": list(paths or []), **more}


def _client(reasoning: Any = None) -> Any:
    from services.blueprint.executors import AGENT_MODEL, AnthropicModel
    return AnthropicModel(model=AGENT_MODEL, effort="medium")


def _prompt(doc: dict, change: str) -> tuple[str, str]:
    from services.emails import design as D
    held = D.design_of(doc)
    current = D.normalise(held) if held is not None else D.start_design(doc)
    system = (
        "You change how an application's emails look. You answer with the WHOLE design after the change, "
        "as JSON in the given schema, keeping everything the owner did not ask to change exactly as it is.\n\n"
        "The design has a theme every email shares (colours as #rrggbb, a web-safe font stack, corner radius "
        "in pixels, a header that is a band of the brand colour with the logo, the logo on the card, or none; "
        "filled or outline buttons; a footer) and templates: one per kind of email, each a list of blocks read "
        "top to bottom. Block types: heading, text, note (small muted words), content (the words the email was "
        "sent with — every template that carries a message needs one), button (text + href), code (a code in a "
        "box), image (src, alt, width, optional href), divider, spacer. Words may name {{subject}}, {{code}}, "
        "{{link}}, {{app.name}}, {{app.logo}}, {{recipient.email}}, {{year}}.\n\n"
        "Template keys: the platform's kinds (listed below), `workflow` (every workflow email step that names "
        "no other design), or `custom_<lowercase_name>` for a new design that one or more workflow email steps "
        "use; to make steps use a custom design, list them in `steps` with that key (or `workflow` to go back). "
        "A kind with no template of its own is laid out with the theme and a default layout when themeAll is "
        "true. `on: false` keeps a template but sends that kind as before.\n\n"
        "Never invent workflow steps or kinds that are not listed. Keep block ids stable for blocks you keep; "
        "give new blocks short lowercase ids. Do not write HTML."
    )
    user = (
        f"The owner asks: {change}\n\n"
        f"The application: {(doc.get('application') or {}).get('name') or ''}\n"
        f"Its brand, as an email theme: {json.dumps(D.theme_from_brand(doc))}\n\n"
        f"Kinds of email it sends: {json.dumps([{k: m[k] for k in ('key', 'name', 'about', 'vars')} for m in D.MAIL_KINDS])}\n\n"
        f"Its workflow email steps (where the words come from): {json.dumps(D.email_steps(doc))}\n\n"
        f"The design now: {json.dumps(current)}"
    )
    return system, user


def _said(before: dict | None, after: dict, steps: list[dict], note: str) -> str:
    parts = []
    if note:
        parts.append(note.strip())
    kinds = [t["key"] for t in after.get("templates") or []]
    if not before:
        parts.append("Your emails are now laid out with the designer.")
    if kinds:
        parts.append("Designed kinds: " + ", ".join(kinds) + ".")
    for s in steps:
        parts.append(f"The email step {s['step']} of {s['workflowId']} uses the {s['template']} design.")
    parts.append("You can change any of it by hand in App settings → Emails.")
    return " ".join(parts)


def design_email(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None,
                 client: Any = None, **_: Any) -> dict:
    from services.blueprint.service import BlueprintInvalid
    from services.emails import design as D
    change = (change or "").strip()
    if not change:
        return _envelope(False, reason="Say how the emails should look, or what one of them should say around its words.")
    before_design = D.design_of(svc.doc)
    call = client or _client(reasoning)
    system, user = _prompt(svc.doc, change)
    feedback = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        tell(reasoning, f"Designing the emails: {change}.", "step")
        raw = call(system=system, user=user + (f"\n\nYour previous answer was refused: {feedback}" if feedback else ""),
                   schema=SCHEMA)
        try:
            data = json.loads(str(getattr(raw, "text", raw)))
        except ValueError as exc:
            feedback = f"not JSON: {exc}"
            continue
        steps = [s for s in data.get("steps") or [] if isinstance(s, dict)]
        bad = [s.get("template") for s in steps if s.get("template") != "workflow" and not D.CUSTOM_KEY.match(str(s.get("template") or ""))]
        unknown = [t.get("key") for t in data.get("templates") or [] if isinstance(t, dict) and not D.is_kind(str(t.get("key") or ""))]
        if bad or unknown:
            feedback = f"unknown design keys: {bad + unknown}"
            continue
        snapshot = svc.snapshot()
        doc = D.set_design(svc.doc, {k: data[k] for k in ("themeAll", "theme", "templates") if k in data})
        try:
            for s in steps:
                doc = D.choose_template(doc, str(s["workflowId"]), str(s["step"]), str(s["template"]))
        except (KeyError, ValueError) as exc:
            feedback = f"a step that is not in the application: {exc}"
            continue
        # A step may name only a design that exists (or the shared workflow one).
        designed = {t["key"] for t in (doc.get("emails") or {}).get("templates") or []}
        missing = [s["template"] for s in steps if s["template"] != "workflow" and s["template"] not in designed]
        if missing:
            feedback = f"steps use designs that are not in templates: {missing}"
            continue
        svc.doc = doc
        try:
            svc.validate()
        except BlueprintInvalid as exc:
            svc.doc = snapshot
            feedback = "; ".join(exc.errors[:3])
            continue
        svc.save()
        affected = sorted({str(s["workflowId"]) for s in steps if str(s["workflowId"]).startswith("FLOW-")})
        said = _said(before_design, svc.doc["emails"], steps, str(data.get("note") or ""))
        svc.commit(user_request=change, smith_interpretation=said, before=snapshot, affected=affected)
        files: list[str] = []
        if app_root is not None:
            files += list(D.project_emails(svc.doc, app_root).get("files") or [])
            if steps:
                from services.blueprint.projection import project_workflows
                files += list(project_workflows(svc.doc, app_root).get("files") or [])
        tell(reasoning, said, "step")
        return _envelope(True, diff=said, paths=files)
    return _envelope(False, reason=f"The design could not be made to fit ({feedback}); nothing has changed.")


def run(output_dir: str, verb: str, *, change: str = "", reasoning: Any = None) -> dict:
    from services.blueprint.service import BlueprintService
    if verb not in VERBS:
        return _envelope(False, reason=f"not an email design verb: {verb}")
    try:
        svc = BlueprintService.load(output_dir=output_dir)
    except FileNotFoundError:
        return _envelope(False, reason="this project has no Blueprint yet.")
    app_root = Path(output_dir) / "app"
    try:
        return design_email(svc, output_dir, change=change, app_root=app_root if app_root.is_dir() else None,
                            reasoning=reasoning)
    except Exception as exc:  # noqa: BLE001 — a tool degrades, it does not crash
        logger.warning("[email-design] %s failed", verb, exc_info=True)
        return _envelope(False, reason=f"{type(exc).__name__}: {str(exc)[:300]}")


__all__ = ["VERBS", "SCHEMA", "design_email", "run"]
