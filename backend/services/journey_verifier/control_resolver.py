"""Which control on a written screen starts a journey step, found in the screen's own code.

A journey is written from the Blueprint, and the Blueprint names each action ("Edit task", "Move task", "Update profile"). The
screens are written by a model that is free to word its buttons: it wrote "Open <task>", "Move to…" and "Save changes", and the
journeys failed on names, not behaviour (taskMate phone app, 2026-11-27). A test built from the code alone could never catch a
screen that forgot an action; a test built from the Blueprint alone fails on wording. So the Blueprint still says WHAT is done,
and the code says WHICH CONTROL does it:

  1. The step's own label is on the screen as a control: keep it.
  2. A control that runs the step's workflow outright (a WorkflowButton, a button whose handler runs it, or an inline form's
     submit) and there is exactly one: its label.
  3. Otherwise one small model call (Haiku, low effort) picks among the controls the screen shows. Its answer is checked
     against those controls: a label that is not one of them is thrown away and the step keeps the Blueprint's.

What a screen shows is what is NOT inside a sheet, dialog or modal (the contents of those do not exist until something opens
them, and the control that opens them is what a journey presses). An answer is kept in `.forge/verify/controls.json`, keyed by the
screen's code, so the same screen is never asked about twice.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

HAIKU = "claude-haiku-5-5"
#: What a person presses. `WorkflowButton` is the kit's button that runs a workflow.
_PRESSABLE = ("Button", "button", "TouchableOpacity", "Pressable", "WorkflowButton")
#: What hides its contents until something opens it. A native sheet or modal is one element, opened by a state flag somewhere else:
#: the whole element goes. A web dialog, popover or drawer may hold its own TRIGGER (the button that opens it) inside the element:
#: then only its `...Content` goes (below), and the trigger stays, because it is what a journey presses.
_OVERLAYS = ("Sheet", "Modal", "Dialog", "Drawer", "Popover", "AlertDialog")
_OVERLAY_CONTENT = ("SheetContent", "ModalContent", "DialogContent", "DrawerContent", "PopoverContent", "AlertDialogContent",
                    "DropdownMenuContent")

#: A hook for a stand-in model (a test, a rehearsal): called as ask(system, user) -> text. Left None, the real small model.
_ASKER: Callable[[str, str], str] | None = None


def set_asker(fn: Callable[[str, str], str] | None) -> None:
    global _ASKER
    _ASKER = fn


# ── reading the code ─────────────────────────────────────────────────────────

def _balanced_end(code: str, start: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """Index just after the bracket that closes the one at `start` (strings are skipped); len(code) when it never closes."""
    depth, i, n = 0, start, len(code)
    quote = ""
    while i < n:
        c = code[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "\"'`":
            quote = c
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _tag_end(code: str, start: int) -> int:
    """Index of the `>` that ends the opening tag that begins at `start` (braces and strings inside attributes are skipped)."""
    i, n, depth, quote = start, len(code), 0, ""
    while i < n:
        c = code[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "\"'" and depth == 0:
            quote = c
        elif c == "`":
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == ">" and depth == 0 and code[i - 1] != "=":
            return i
        i += 1
    return n


def _remove_element(out: str, start: int, end: int, name: str) -> tuple[str, int]:
    """`out` without the element that opens at `start` (its opening tag ends at `end`); and where the text now continues."""
    if out[end - 1:end + 1] == "/>" or out[end - 1] == "/":
        return out[:start] + out[end + 1:], start
    close = out.find("</" + name + ">", end)
    stop = (close + len(name) + 3) if close >= 0 else len(out)
    return out[:start] + out[stop:], start


def hide_overlays(code: str) -> str:
    """The code without what sits inside a sheet, dialog or modal: what the screen shows before anything is opened.

    A web dialog is usually `<Dialog><DialogTrigger><Button>Add</Button></DialogTrigger><DialogContent>…</DialogContent></Dialog>`: taking the
    whole `<Dialog>` took the button that opens it, the one control a journey presses. An element that holds its own trigger is kept and
    only its content is removed."""
    out = code
    for name in _OVERLAYS:
        pattern = re.compile(r"<" + name + r"\b")
        pos = 0
        while True:
            m = pattern.search(out, pos)
            if not m:
                break
            end = _tag_end(out, m.start())
            close = out.find("</" + name + ">", end)
            inner = out[end + 1:close] if close >= 0 else out[end + 1:]
            if re.search(r"<\w*Trigger\b", inner):
                pos = end + 1                      # its trigger opens it: it stays, and its content is taken out below
                continue
            out, pos = _remove_element(out, m.start(), end, name)
    for name in _OVERLAY_CONTENT:
        pattern = re.compile(r"<" + name + r"\b")
        while True:
            m = pattern.search(out)
            if not m:
                break
            out, _ = _remove_element(out, m.start(), _tag_end(out, m.start()), name)
    return out


def _static(text: str) -> str:
    """The part of a label that never changes ("Open ${task.title}" is "Open"): what a journey can look for."""
    text = re.split(r"\$\{|\{", text, 1)[0]
    return re.sub(r"\s+", " ", text).strip()


def _words_inside(inner: str) -> str:
    """The visible words of a control's content: tags and `{expressions}` taken out, the static start of a template kept."""
    s = inner
    while True:                                   # {expression} out, balanced
        i = s.find("{")
        if i < 0:
            break
        end = _balanced_end(s, i)
        body = s[i + 1:end - 1].strip()
        lit = re.fullmatch(r"[\"'`](.*)[\"'`]", body, re.S)            # {"Move to…"} / {`Open ${x}`} keep their text
        s = s[:i] + (_static(lit.group(1)) + " " if lit else " ") + s[end:]
    s = re.sub(r"<[^>]*>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class Control:
    __slots__ = ("tag", "label", "attrs", "inner")

    def __init__(self, tag: str, label: str, attrs: str, inner: str):
        self.tag, self.label, self.attrs, self.inner = tag, label, attrs, inner


def controls_in(code: str) -> list[Control]:
    """Every pressable with a name a person (or a test) can find it by: its aria-label, else the words inside it."""
    found: list[Control] = []
    for m in re.finditer(r"<(" + "|".join(_PRESSABLE) + r")\b", code):
        tag = m.group(1)
        end = _tag_end(code, m.start())
        attrs = code[m.start():end + 1]
        inner = ""
        if not attrs.rstrip(">").endswith("/"):
            close = code.find("</" + tag + ">", end)
            inner = code[end + 1:close] if close >= 0 else ""
        aria = re.search(r"(?:aria-label|accessibilityLabel)=(?:\"([^\"]*)\"|\{\s*[\"'`]([^\"'`]*)[\"'`]\s*\})", attrs)
        label = _static(next((g for g in (aria.groups() if aria else ()) if g), "")) or _words_inside(inner)
        if len(label) >= 2 and re.search(r"\w", label):
            found.append(Control(tag, label, attrs, inner))
    return found


def _form_submits(code: str) -> list[tuple[str, str]]:
    """(workflow key, submit label) of every inline WorkflowForm: its submit button is what a person presses to run it."""
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"<WorkflowForm\b", code):
        attrs = code[m.start():_tag_end(code, m.start()) + 1]
        key = re.search(r"workflow=\{\s*workflows\.(\w+)", attrs)
        label = re.search(r"submitLabel=\"([^\"]+)\"", attrs)
        if key:
            out.append((key.group(1), label.group(1) if label else ""))
    return out


def runs_workflow(code: str, key: str, name: str = "") -> list[str]:
    """The labels of the controls that run workflow `key` when pressed: a WorkflowButton for it, a button whose handler runs it, or
    an inline form's submit. `code` is the screen as it is shown (overlays hidden)."""
    labels: list[str] = []
    ctrls = controls_in(code)
    for c in ctrls:
        if c.tag == "WorkflowButton" and re.search(r"workflow=\{\s*workflows\." + re.escape(key) + r"\b", c.attrs):
            labels.append(c.label)
    for var in re.findall(r"(\w+)\s*=\s*useWorkflow\(\s*workflows\." + re.escape(key) + r"\b", code):
        handlers = set()
        for run in re.finditer(r"\b" + re.escape(var) + r"\.run\(", code):
            before = code[max(0, run.start() - 700):run.start()]
            h = list(re.finditer(r"(?:function\s+(\w+)\s*\(|const\s+(\w+)\s*=\s*(?:async\s*)?\()", before))
            if h:
                handlers.add(next(g for g in h[-1].groups() if g))
        for c in ctrls:
            on = re.search(r"on(?:Click|Press)=\{", c.attrs)
            if not on:
                continue
            expr = c.attrs[on.end() - 1:_balanced_end(c.attrs, on.end() - 1)]
            if re.search(r"\b" + re.escape(var) + r"\.run\(", expr) or any(re.search(r"\b" + re.escape(h) + r"\b", expr) for h in handlers):
                labels.append(c.label)
    for k, submit in _form_submits(code):
        if k == key:
            labels.append(submit or name)
    return sorted(set(x for x in labels if x))


# ── the model's part ─────────────────────────────────────────────────────────

_SYSTEM = (
    "You match a test step to a control on a screen. You are given what the step does and the controls the screen shows when it "
    "opens (their visible or accessible names). Pick the ONE control a person presses to start that step: the one that does it, or "
    "opens what does it. Reply with JSON {\"label\": \"<exactly one of the names listed>\"}, or {\"label\": \"\"} when none fits. "
    "Never invent a name."
)


def _default_ask(system: str, user: str) -> str:
    """The small model: Haiku at low effort, a few hundred tokens. Anything that goes wrong is an exception the caller turns into 'no answer'."""
    from services.blueprint.executors import AnthropicModel
    # Room to think as well as to answer: a reasoning model (Kimi k2.6) spent all 300 tokens deliberating and gave no answer. The answer is
    # a dozen tokens, so the room costs nothing when it is not used.
    client = AnthropicModel(model=HAIKU, effort="low", max_tokens=2000)
    schema = {"type": "object", "additionalProperties": False, "required": ["label"],
              "properties": {"label": {"type": "string"}}}
    reply = client(system=system, user=user, schema=schema)
    return str(getattr(reply, "text", reply))


def _ask_which(step_words: str, workflow_name: str, purpose: str, candidates: list[str]) -> str | None:
    user = (f"The step: {step_words}\nThe action it runs: {workflow_name}" + (f" — {purpose}" if purpose else "")
            + "\n\nThe controls the screen shows:\n" + "\n".join(f"- {c}" for c in candidates))
    ask = _ASKER or _default_ask
    try:
        text = ask(_SYSTEM, user)
        data = json.loads(text) if text.strip().startswith("{") else json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        return str(data.get("label") or "").strip()
    except Exception as exc:  # noqa: BLE001 — no answer: the step keeps the Blueprint's name
        logger.info("[control_resolver] the small model gave no answer: %s", str(exc)[:160])
        return None          # None: it could not be asked (no credit, no network). "" is an answer: none of them fits


# ── the resolver ─────────────────────────────────────────────────────────────

def _screen_code(doc: dict, page_id: str, target: str) -> str:
    if target == "native":
        rows = [r for r in doc.get("nativeCode") or [] if str(r.get("page")) == page_id and r.get("status") != "DEPRECATED"]
        return str(rows[0].get("screen") or "") if rows else ""
    rows = [r for r in doc.get("pageCode") or [] if str(r.get("page")) == page_id and r.get("status") != "DEPRECATED"]
    if not rows:
        return ""
    r = rows[0]
    return "\n".join([str(r.get("view") or ""), *[str(v) for v in (r.get("parts") or {}).values()]])


def _cache_read(path: Path | None) -> dict[str, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
    except (OSError, ValueError):
        return {}


def resolve_controls(doc: dict, journeys: list, target: str = "web", *, cache_path: Path | None = None) -> dict[str, list]:
    """Rewrite each journey's button press to the name its screen's code gives that control. Returns what was done:
    {"kept": [...], "code": [...], "model": [...], "unresolved": [...]} (one line each)."""
    from services.blueprint.app_sdk import workflow_keys

    keys = workflow_keys(doc)
    wfs = {str(w.get("id")): w for w in doc.get("workflows") or [] if isinstance(w, dict)}
    cache = _cache_read(cache_path)
    dirty = False
    report: dict[str, list] = {"kept": [], "code": [], "model": [], "unresolved": []}
    for journey in journeys:
        for step in journey.steps:
            loc = step.locator
            if step.kind != "click" or not loc or loc.role != "button" or not loc.label or not step.workflow or not step.page:
                continue
            code = _screen_code(doc, str(step.page), target)
            if not code:
                continue
            shown = hide_overlays(code)
            names = [c.label for c in controls_in(shown)] + [s for _, s in _form_submits(shown) if s]
            tag = f"{journey.slug}: “{loc.label}”"
            if any(n.casefold() == loc.label.casefold() for n in names):
                report["kept"].append(tag)
                continue
            wf = wfs.get(str(step.workflow)) or {}
            key = keys.get(str(step.workflow))
            direct = runs_workflow(shown, key, str(wf.get("name") or "")) if key else []
            if len(direct) == 1:
                report["code"].append(f"{tag} → “{direct[0]}”")
                loc.label = direct[0]
                continue
            candidates = sorted(set(names))
            if not candidates:
                report["unresolved"].append(tag)
                continue
            ck = hashlib.sha1("|".join([str(step.page), code, str(step.workflow), loc.label, str(step.name)]).encode()).hexdigest()
            if ck in cache:
                said = cache[ck]
            else:
                said = _ask_which(str(step.name or loc.label), str(wf.get("name") or ""), str(wf.get("purpose") or ""), candidates)
                if said is None:
                    # The model could not be asked (no credit, no network): that is not an answer, and a screen must not be left
                    # "unresolved for ever" because one call failed. It is asked again next time.
                    report["unresolved"].append(tag)
                    continue
                if said and not any(said.casefold() == c.casefold() for c in candidates):
                    said = ""                                   # not one of the screen's controls: thrown away
                cache[ck] = said
                dirty = True
            if said:
                report["model"].append(f"{tag} → “{said}”")
                loc.label = said
                # What the model picks OPENS what does the work (a menu, a sheet): pressing it sends nothing to the app, so it is
                # pressed once. "Press until the app answers" pressed it again, onto the open menu's backdrop (taskMate, 2026-11-27).
                step.confirms = False
            else:
                report["unresolved"].append(tag)
    if dirty and cache_path:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, indent=1), encoding="utf-8")
        except OSError:
            pass
    if any(report.values()):
        logger.info("[control_resolver] %s", {k: v for k, v in report.items() if v})
    return report
