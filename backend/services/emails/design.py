"""THE APPLICATION'S EMAILS, AS ITS OWNER DESIGNED THEM (Blueprint `emails`).

The words of an email come from where it is sent — a workflow's email step,
or the platform's own message (a sign-in code, an invitation) — and its look
from here: one theme every email shares and, per kind of email, the blocks it
is laid out in. The designer screen, Smith and the build all change it through
this module, so they cannot describe it differently, and the projection writes
it to `src/contracts/email-design.ts`, which the application's `send_email`
lays its mail out with (`templates/runtime/workflows/email-design.ts`).
"""
from __future__ import annotations

import colorsys
import copy
import json
import re
from pathlib import Path
from typing import Any

#: Where the application reads its design. Written on every projection, with
#: `null` when the owner designed nothing, so the import always resolves.
EMAIL_DESIGN_PATH = "src/contracts/email-design.ts"

#: The kinds of email an application sends, in the order the designer lists
#: them. `vars` are what a block of that kind may name besides the subject
#: and the sent words.
MAIL_KINDS: list[dict[str, Any]] = [
    {"key": "workflow", "group": "Workflow emails", "name": "Workflow emails",
     "about": "Every email a workflow sends, unless its email step chooses another design.", "vars": []},
    {"key": "notification", "group": "Workflow emails", "name": "Notifications by email",
     "about": "A notification that is also sent by email.", "vars": ["link"]},
    {"key": "invite", "group": "Accounts", "name": "Invitation",
     "about": "Sent when someone is invited to set up their account.", "vars": ["link"]},
    {"key": "verify_email", "group": "Accounts", "name": "Confirm email address",
     "about": "The code a new person types to confirm their address.", "vars": ["code"]},
    {"key": "sign_in_code", "group": "Sign-in", "name": "Sign-in code",
     "about": "The code sent when signing in needs a second step.", "vars": ["code"]},
    {"key": "magic_link", "group": "Sign-in", "name": "Sign-in link",
     "about": "The link that signs someone in without a password.", "vars": ["link"]},
    {"key": "password_reset", "group": "Sign-in", "name": "Password reset",
     "about": "The code sent to reset a forgotten password.", "vars": ["code"]},
    {"key": "two_step_code", "group": "Sign-in", "name": "Two-step change code",
     "about": "The code that confirms turning two-step sign-in on or off.", "vars": ["code"]},
    {"key": "new_device", "group": "Security alerts", "name": "New device signed in",
     "about": "Tells someone their account was signed in from a new device.", "vars": []},
    {"key": "sign_in_paused", "group": "Security alerts", "name": "Sign-in paused",
     "about": "Tells the chosen roles an account's sign-in was paused after failed attempts.", "vars": []},
]
KIND_KEYS = {k["key"] for k in MAIL_KINDS}
CUSTOM_KEY = re.compile(r"^custom_[a-z0-9_]{1,40}$")
BLOCK_TYPES = ("heading", "text", "content", "button", "code", "image", "divider", "spacer", "note")

DEFAULT_THEME: dict[str, Any] = {
    "brandColor": "#2563eb", "onBrandColor": "#ffffff", "backgroundColor": "#f4f5f7",
    "panelColor": "#ffffff", "textColor": "#1f2937", "mutedColor": "#6b7280",
    "font": "Arial, Helvetica, sans-serif", "radius": 8, "header": "band", "logo": "",
    "buttonStyle": "filled", "footer": "© {{year}} {{app.name}}",
}

#: Ready-made looks the owner can start from (a copy; theirs to change after).
PRESETS: dict[str, dict[str, Any]] = {
    "band": {"header": "band", "buttonStyle": "filled", "radius": 8, "backgroundColor": "#f4f5f7", "panelColor": "#ffffff"},
    "minimal": {"header": "plain", "buttonStyle": "outline", "radius": 4, "backgroundColor": "#ffffff", "panelColor": "#ffffff"},
    "soft": {"header": "plain", "buttonStyle": "filled", "radius": 16, "backgroundColor": "#eef2f7", "panelColor": "#ffffff"},
    "letter": {"header": "none", "buttonStyle": "filled", "radius": 0, "backgroundColor": "#ffffff", "panelColor": "#ffffff",
               "font": "Georgia, 'Times New Roman', serif"},
}


def is_kind(key: str) -> bool:
    return key in KIND_KEYS or bool(CUSTOM_KEY.match(key))


# ── the brand, as an email theme ──────────────────────────────────────────

def _hex_of(value: str | None) -> str | None:
    """A colour the design states (hex, or an `h s% l%` triplet) as #rrggbb."""
    if not value:
        return None
    s = str(value).strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s.lower()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", s):
        return "#" + "".join(c * 2 for c in s[1:]).lower()
    m = re.fullmatch(r"(?:hsl\()?\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%\s*\)?", s)
    if m:
        h, sat, light = float(m.group(1)) / 360, float(m.group(2)) / 100, float(m.group(3)) / 100
        r, g, b = colorsys.hls_to_rgb(h, light, sat)
        return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))
    return None


def theme_from_brand(doc: dict) -> dict[str, Any]:
    """The application's own colours, font and logo, as an email theme."""
    from services.blueprint import projection
    theme = dict(DEFAULT_THEME)
    try:
        pal = projection.resolved_palette(doc)
    except Exception:  # noqa: BLE001 — a palette that cannot be read leaves the defaults
        pal = {}
    for key, token in (("brandColor", "primary"), ("onBrandColor", "primary-foreground"),
                       ("textColor", "foreground"), ("mutedColor", "muted-foreground")):
        hx = _hex_of(pal.get(token))
        if hx:
            theme[key] = hx
    # The colour exactly as the design states it, where it states one (the
    # palette's HSL round trip moves a hex by a shade).
    colors = (doc.get("designSystem") or {}).get("colors") or {}
    stated = _hex_of(projection._resolve_role(colors, ["primary"]) if isinstance(colors, dict) else None)
    if stated and str(projection._resolve_role(colors, ["primary"]) or "").startswith("#"):
        theme["brandColor"] = stated
    radius = str(((doc.get("designSystem") or {}).get("radius")) or "")
    m = re.search(r"([\d.]+)\s*(px|rem)?", radius)
    if m:
        px = float(m.group(1)) * (16 if m.group(2) == "rem" else 1)
        theme["radius"] = max(0, min(24, round(px)))
    mark = projection.brand_mark(doc)
    if mark.get("logoSrc"):
        theme["logo"] = "{{app.logo}}"
    return theme


# ── reading and writing the design ────────────────────────────────────────

def design_of(doc: dict) -> dict[str, Any] | None:
    """The design as the Blueprint holds it, or None when nothing is designed."""
    d = doc.get("emails")
    return d if isinstance(d, dict) else None


def _clean_block(b: Any, n: int) -> dict[str, Any] | None:
    if not isinstance(b, dict) or b.get("type") not in BLOCK_TYPES:
        return None
    out: dict[str, Any] = {"id": re.sub(r"[^a-z0-9_-]", "", str(b.get("id") or f"b{n}").lower())[:40] or f"b{n}",
                           "type": b["type"]}
    for k, cap in (("text", 4000), ("href", 2000), ("src", 2000), ("alt", 200)):
        if isinstance(b.get(k), str) and b[k] != "":
            out[k] = b[k][:cap]
    if isinstance(b.get("width"), (int, float)):
        out["width"] = int(max(16, min(600, b["width"])))
    if b.get("align") in ("left", "center", "right"):
        out["align"] = b["align"]
    if b.get("size") in ("small", "medium", "large"):
        out["size"] = b["size"]
    return out


def normalise(design: dict) -> dict[str, Any]:
    """The design in the Blueprint's shape: unknown keys and kinds dropped,
    ids made unique, values clipped to what the contract allows."""
    theme = dict(DEFAULT_THEME)
    for k, v in ((design or {}).get("theme") or {}).items():
        if k in DEFAULT_THEME and v is not None:
            theme[k] = v
    if theme.get("header") not in ("band", "plain", "none"):
        theme["header"] = "band"
    if theme.get("buttonStyle") not in ("filled", "outline"):
        theme["buttonStyle"] = "filled"
    try:
        theme["radius"] = int(max(0, min(24, int(theme.get("radius") or 0))))
    except (TypeError, ValueError):
        theme["radius"] = DEFAULT_THEME["radius"]
    for k in ("brandColor", "onBrandColor", "backgroundColor", "panelColor", "textColor", "mutedColor"):
        theme[k] = str(theme[k])[:32]
    theme["font"], theme["logo"], theme["footer"] = str(theme["font"])[:200], str(theme["logo"])[:2000], str(theme["footer"])[:1000]
    templates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for t in (design or {}).get("templates") or []:
        if not isinstance(t, dict) or not is_kind(str(t.get("key") or "")) or t["key"] in seen:
            continue
        seen.add(t["key"])
        blocks, ids = [], set()
        for n, b in enumerate(t.get("blocks") or []):
            cb = _clean_block(b, n)
            if not cb:
                continue
            while cb["id"] in ids:
                cb["id"] = (cb["id"] + "_" + str(n))[:40]
            ids.add(cb["id"])
            blocks.append(cb)
        out: dict[str, Any] = {"key": t["key"], "on": t.get("on") is not False, "blocks": blocks[:40]}
        for k, cap in (("name", 120), ("subject", 300), ("preheader", 300)):
            if isinstance(t.get(k), str) and t[k].strip():
                out[k] = t[k][:cap]
        templates.append(out)
    return {"themeAll": (design or {}).get("themeAll") is not False, "theme": theme, "templates": templates[:60]}


def set_design(doc: dict, design: dict | None) -> dict:
    """The Blueprint with this design (None removes it). Returns a new doc."""
    out = copy.deepcopy(doc)
    if design is None:
        out.pop("emails", None)
    else:
        out["emails"] = normalise(design)
    return out


def start_design(doc: dict) -> dict[str, Any]:
    """The design an application starts with when its owner first opens the
    designer: its own brand, every kind laid out by default."""
    return normalise({"themeAll": True, "theme": theme_from_brand(doc), "templates": []})


# ── where the words come from: the workflows' email steps ────────────────

def email_steps(doc: dict) -> list[dict[str, Any]]:
    """Every workflow step that sends an email, with the design it uses."""
    out = []
    for wf in doc.get("workflows") or []:
        for st in wf.get("steps") or []:
            cfg = st.get("config") or {}
            action = str(cfg.get("actionType") or cfg.get("action") or st.get("type") or "")
            if action != "send_email" and str(st.get("type")) != "send_email":
                continue
            chosen = str(cfg.get("template") or "")
            out.append({
                "workflowId": wf.get("id"), "workflow": wf.get("name") or wf.get("id"),
                "step": st.get("key"), "stepName": st.get("name") or st.get("key"),
                "subject": str(cfg.get("subject") or cfg.get("title") or ""),
                "template": chosen if CUSTOM_KEY.match(chosen) else "workflow",
            })
    return out


def choose_template(doc: dict, workflow_id: str, step_key: str, template: str) -> dict:
    """The Blueprint with one email step laid out in `template` (`workflow`
    = the default design for workflow emails)."""
    if template != "workflow" and not CUSTOM_KEY.match(template):
        raise ValueError(f"'{template}' is not a design an email step can use")
    out = copy.deepcopy(doc)
    for wf in out.get("workflows") or []:
        if wf.get("id") != workflow_id:
            continue
        for st in wf.get("steps") or []:
            if st.get("key") == step_key:
                cfg = st.setdefault("config", {})
                if template == "workflow":
                    cfg.pop("template", None)
                else:
                    cfg["template"] = template
                return out
    raise KeyError(f"no step {step_key} in {workflow_id}")


# ── the projection ─────────────────────────────────────────────────────────

def project_emails(doc: dict, app_root: str | Path) -> dict[str, Any]:
    """Write ``src/contracts/email-design.ts`` from the Blueprint — on every
    projection, `null` when nothing is designed, so `send_email`'s import of
    it always resolves and an application without a design sends as before."""
    from services.blueprint import projection
    design = design_of(doc)
    body = "null" if design is None else json.dumps(normalise(design), indent=2, ensure_ascii=False)
    mark = projection.brand_mark(doc)
    app = {"name": str((doc.get("application") or {}).get("name") or ""),
           "logo": str(mark.get("logoSrc") or "")}
    out = Path(app_root) / EMAIL_DESIGN_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    text = (
        "// Written from the Living Blueprint (`emails`) on every projection — edit\n"
        "// the design in Forge's email designer or through Smith, not this file.\n"
        "import type { EmailDesign } from \"@/lib/workflows/email-design\";\n\n"
        f"export const EMAIL_DESIGN: EmailDesign | null = {body};\n\n"
        f"export const EMAIL_APP: {{ name: string; logo: string }} = {json.dumps(app, ensure_ascii=False)};\n")
    # Written only when it says something new: a running preview recompiles on every write.
    if not (out.is_file() and out.read_text("utf-8") == text):
        out.write_text(text, "utf-8")
        return {"files": [EMAIL_DESIGN_PATH], "designed": design is not None}
    return {"files": [], "designed": design is not None}
