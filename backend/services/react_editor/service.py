"""Open, edit and restore a coded page — the document engine of the editor.

A page is opened at a revision (the hash of its two sources). A transaction
names the revision it was made against; one made against an older revision is
refused with the current one, never merged silently (SYS-001). The change is
applied by the source adapter, checked by the compiler unless it is a kind of
change that cannot break a type (text, classes), and only then written — as a
new `pageCode` row through the Blueprint, which versions it, and as the page's
files under the app, which the dev server picks up. Every accepted revision is
kept in the page's own history with its sources, so "restore the last working
version" is a lookup, not a rebuild.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
from services.blueprint.app_sdk import code_page_dir, page_keys, project_code_pages, workflow_keys
from services.blueprint.service import BlueprintService
from services.react_editor import adapter, diagnostics
from services.react_editor import files as screen_files
from services.react_editor.adapter import AdapterError, revision_of
from services.react_editor.registry import registry

logger = logging.getLogger(__name__)

#: Operations that cannot change a type: the compiler is not asked.
_TYPE_SAFE_OPS = frozenset({"setText", "setClasses"})

#: One lock per project directory — two applies to the same page serialise
#: here, so the revision check is decisive rather than racy.
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock(root: Path) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(root), threading.RLock())


class EditorError(Exception):
    """A refusal the router turns into an HTTP status; ``detail`` is for the person."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.extra}


@dataclass(frozen=True)
class Project:
    root: Path
    app_root: Path

    @property
    def editor_dir(self) -> Path:
        return self.root / ".forge" / "editor"


def locate(output_dir: str | Path) -> Project:
    root = Path(output_dir)
    for candidate in (root / "app", root):
        if (candidate / "package.json").is_file():
            return Project(root=root, app_root=candidate)
    return Project(root=root, app_root=root / "app")


def load_blueprint(project: Project) -> BlueprintService:
    try:
        return BlueprintService.load(output_dir=project.root)
    except FileNotFoundError as exc:
        raise EditorError(404, "no-blueprint", "This project has no application to edit yet — build it first.") from exc


def _live(rows: Any) -> list[dict]:
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("status") != "DEPRECATED"]


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def pages(doc: dict) -> dict[str, Any]:
    from services.react_editor import phone
    coded = {str(r.get("page")) for r in _live(doc.get("pageCode"))}
    screens = phone.screen_pages(doc)
    nav = doc.get("navigation") or {}
    entry = str(nav.get("initialPage") or nav.get("entryPage") or "")
    out = []
    for p in _live(doc.get("pages")):
        pid = str(p.get("id"))
        out.append({
            "id": pid, "name": p.get("name"), "route": p.get("route"),
            "purpose": p.get("purpose") or "", "pattern": p.get("pattern"),
            "access": p.get("access") or "authenticated",
            "coded": pid in coded,
            # A phone screen is written for this page: the Editor's phone side lists it.
            "phone": pid in screens,
            "module": p.get("module"),
            "navigatesTo": [str(x) for x in (p.get("navigatesTo") or [])],
        })
    if not entry:
        initial = nav.get("initialRoute")
        route = initial.get("default") if isinstance(initial, dict) else initial
        entry = next((p["id"] for p in out if route and p["route"] == route), "")
    if not entry:
        entry = next((p["id"] for p in out if p["route"] == "/"), out[0]["id"] if out else "")
    from services.react_editor.pages import navigation
    return {"entryPage": entry, "pages": out, "navigation": navigation(doc), "surfaces": phone.surfaces(doc)}


def _page(doc: dict, page_id: str) -> dict:
    for p in _live(doc.get("pages")):
        if str(p.get("id")) == page_id:
            return p
    raise EditorError(404, "no-page", "That page is not part of this application any more.")


def _row(doc: dict, page_id: str) -> dict | None:
    return next((r for r in _live(doc.get("pageCode")) if str(r.get("page")) == page_id), None)


def _page_refs(doc: dict) -> list[dict]:
    keys = page_keys(doc)
    return [{"id": str(p.get("id")), "key": keys.get(str(p.get("id"))), "name": p.get("name"),
             "route": p.get("route"), "params": _route_params(str(p.get("route") or ""))}
            for p in _live(doc.get("pages"))]


def _route_params(route: str) -> list[str]:
    import re
    return re.findall(r"\[([^\]]+)\]", route)


def _workflow_refs(doc: dict) -> list[dict]:
    keys = workflow_keys(doc)
    ents = {str(e.get("id")): e for e in _live((doc.get("data") or {}).get("entities"))}
    out = []
    for w in _live(doc.get("workflows")):
        # An input rarely repeats its field's enum values — the workflow step
        # that writes them already names the entity. When an input shares its
        # name with a field there, that field's own enum values are its real
        # options, so a status input still gets a dropdown instead of a blank
        # text box asking someone to type "In Progress" correctly by hand.
        target_entity_id = next((s.get("entity") for s in (w.get("steps") or [])
                                 if isinstance(s, dict) and s.get("entity")), None)
        target_entity = ents.get(str(target_entity_id or ""))
        target_fields = {f.get("name"): f for f in (target_entity.get("fields") or [])
                         if isinstance(f, dict)} if target_entity else {}
        inputs = []
        for inp in w.get("inputs") or []:
            if not isinstance(inp, dict) or not inp.get("name"):
                continue
            ent = ents.get(str(inp.get("entity") or ""))
            options = list(inp.get("enumValues") or inp.get("options") or [])
            if not options:
                field = target_fields.get(inp.get("name"))
                if isinstance(field, dict):
                    options = list(field.get("enumValues") or [])
            inputs.append({"name": inp.get("name"), "kind": inp.get("kind") or "field",
                           "type": inp.get("type") or ("string" if inp.get("kind") == "record" else "string"),
                           "required": bool(inp.get("required", True)),
                           "description": inp.get("description") or "",
                           "entity": ent.get("name") if ent else None,
                           "options": options})
        out.append({"id": str(w.get("id")), "key": keys.get(str(w.get("id"))), "name": w.get("name"),
                    "description": w.get("description") or "", "inputs": inputs,
                    "launchedFrom": [str(x) for x in (w.get("launchedFrom") or [])]})
    return out


def _entity_refs(doc: dict) -> list[dict]:
    from services.blueprint.app_sdk import pascal
    out = []
    for e in _live((doc.get("data") or {}).get("entities")):
        fields = [{"name": f.get("name"), "type": f.get("type") or "string", "required": bool(f.get("required")),
                   "label": f.get("label") or _humanise(str(f.get("name") or "")),
                   "options": list(f.get("enumValues") or []),
                   **{k: f[k] for k in ("min", "max", "examples") if f.get(k) is not None}}
                  for f in (e.get("fields") or []) if isinstance(f, dict) and f.get("name")]
        out.append({"id": str(e.get("id")), "name": e.get("name"), "typeName": pascal(str(e.get("name") or e.get("id"))),
                    "table": e.get("table"), "fields": fields, "account": bool(e.get("account"))})
    return out


def _entities_for_samples(doc: dict) -> list[dict]:
    return [{"name": e["name"], "account": e.get("account", False),
             "fields": [{"name": f["name"], "type": f["type"], "enumValues": f["options"],
                         **{k: f[k] for k in ("min", "max", "examples", "required") if k in f}} for f in e["fields"]]}
            for e in _entity_refs(doc)]


def _widget_refs(doc: dict) -> list[dict]:
    from services.react_editor.widgets import refs
    return refs(doc)


def _humanise(name: str) -> str:
    import re
    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", name.strip())
    spaced = re.sub(r"[_\-]+", " ", spaced)
    return " ".join(w[:1].upper() + w[1:] for w in spaced.split())


def _theme(doc: dict) -> dict:
    ds = doc.get("designSystem") or {}
    return {k: ds.get(k) for k in ("palette", "typography", "radius", "density", "register") if ds.get(k)}


# ---------------------------------------------------------------------------
# History — every accepted revision, with its sources
# ---------------------------------------------------------------------------

def _history_path(project: Project, page_id: str) -> Path:
    return project.editor_dir / "pages" / f"{page_id}.jsonl"


def history(project: Project, page_id: str, *, with_sources: bool = False) -> list[dict]:
    path = _history_path(project, page_id)
    if not path.exists():
        return []
    out = []
    for line in path.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not with_sources:
            entry = {k: v for k, v in entry.items() if k not in ("view", "load", "parts")}
        out.append(entry)
    return out


def _record(project: Project, page_id: str, *, revision: str, parent: str | None, label: str,
            kind: str, view: str, load: str, version: int | None, parts: dict[str, str] | None = None) -> dict:
    path = _history_path(project, page_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"revision": revision, "parent": parent, "label": label, "kind": kind,
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "version": version,
             "view": view, "load": load, **({"parts": parts} if parts else {})}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return {k: v for k, v in entry.items() if k not in ("view", "load", "parts")}


def _ensure_baseline(project: Project, page_id: str, view: str, load: str, version: int | None,
                     parts: dict[str, str] | None = None) -> None:
    rev = revision_of(view, load, parts)
    if any(e.get("revision") == rev for e in history(project, page_id)):
        return
    _record(project, page_id, revision=rev, parent=None, label="Built by Forge", kind="baseline",
            view=view, load=load, version=version, parts=parts)


# ---------------------------------------------------------------------------
# Open
# ---------------------------------------------------------------------------

def _annotate_app_copy(project: Project, doc: dict, page: dict, view: str,
                       parts: dict[str, str] | None = None) -> None:
    """The running app's copy of view.tsx carries data-fid; the Blueprint's never does.
    A split screen's parts carry them too, prefixed with the part's key."""
    try:
        annotated = adapter.annotate(view, app_root=project.app_root)
        annotated_parts = {k: screen_files.annotate_part(k, c, app_root=project.app_root)
                           for k, c in (parts or {}).items()}
    except AdapterError as exc:
        logger.warning("[react_editor] could not annotate %s: %s", page.get("id"), exc)
        return
    target = project.app_root / code_page_dir(page) / "view.tsx"
    if target.parent.is_dir() and (not target.exists() or target.read_text(encoding="utf-8") != annotated):
        target.write_text(annotated, encoding="utf-8")
    for key, code in annotated_parts.items():
        part = target.parent / "parts" / f"{key}.tsx"
        part.parent.mkdir(parents=True, exist_ok=True)
        if not part.exists() or part.read_text(encoding="utf-8") != code:
            part.write_text(code, encoding="utf-8")


def _state(svc: BlueprintService, project: Project, page_id: str) -> tuple[dict, dict | None, str, str, str]:
    doc = svc.doc
    page = _page(doc, page_id)
    row = _row(doc, page_id)
    view = str(row.get("view") or "") if row else ""
    load = str(row.get("load") or "") if row else ""
    return page, row, view, load, revision_of(view, load, screen_files.parts_of(row))


# ---------------------------------------------------------------------------
# Drafts — edits held back until the person saves
# ---------------------------------------------------------------------------
#
# An edit in the editor lands on a draft of the page, not on the Blueprint:
# the person changes as much as they like, sees it on the canvas, and Save
# writes it all as one revision — one history entry, one type-check, one
# rebuild of the running app. The draft is a file beside the page's history,
# so closing the editor loses nothing; it names the revision it was made on,
# and a draft made on an older version is left alone rather than applied.

def _draft_path(project: Project, page_id: str) -> Path:
    return project.editor_dir / "drafts" / f"{page_id}.json"


def read_draft(project: Project, page_id: str, revision: str) -> dict | None:
    """The page's draft when it was made on `revision`; None otherwise."""
    p = _draft_path(project, page_id)
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text("utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if d.get("base") != revision:
        return None
    parts = {str(k): str(v) for k, v in (d.get("parts") or {}).items()}
    return {"view": str(d.get("view") or ""), "load": str(d.get("load") or ""), "parts": parts, "base": revision,
            "revision": revision_of(str(d.get("view") or ""), str(d.get("load") or ""), parts)}


def _write_draft(project: Project, page_id: str, base: str, view: str, load: str,
                 parts: dict[str, str] | None = None) -> None:
    p = _draft_path(project, page_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"base": base, "view": view, "load": load, **({"parts": parts} if parts else {}),
                             "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), "utf-8")


def discard_draft(project: Project, page_id: str) -> dict[str, Any]:
    p = _draft_path(project, page_id)
    had = p.exists()
    p.unlink(missing_ok=True)
    return {"discarded": had}


def draft_apply(project: Project, page_id: str, *, base_revision: str, ops: list[dict[str, Any]] | None = None,
                source: dict[str, str] | None = None) -> dict[str, Any]:
    """Ops (or a whole source) onto the page's draft: written to the draft, never to the Blueprint.
    Returns the model and source of the draft, the committed revision it sits on, and the draft's own."""
    if not ops and source is None:
        raise EditorError(400, "empty", "Nothing to change.")
    svc = load_blueprint(project)
    with _lock(project.root):
        page, row, view, load, revision = _state(svc, project, page_id)
        if row is None:
            raise EditorError(409, "not-coded", "This page has no designed code to edit yet.")
        if base_revision != revision:
            raise EditorError(409, "stale", "The page changed since you last loaded it — your change was not "
                                            "applied. Reload to see the latest version and try again.",
                              current=revision)
        parts = screen_files.parts_of(row)
        cur = read_draft(project, page_id, revision)
        start_view, start_load, start_parts = (cur["view"], cur["load"], cur["parts"] or parts) if cur \
            else (view, load, parts)
        try:
            if source is not None:
                new_view, new_load = str(source.get("view", start_view)), str(source.get("load", start_load))
                new_parts = {**start_parts, **{str(k): str(v) for k, v in (source.get("parts") or {}).items()}}
            else:
                new_view, new_load, new_parts = screen_files.patch_all(
                    start_view, start_load, start_parts, list(ops or []), app_root=project.app_root)
        except AdapterError as exc:
            raise EditorError(422, exc.code, str(exc), line=exc.line)
        dirty = not (new_view == view and new_load == load and new_parts == parts)
        if dirty:
            _write_draft(project, page_id, revision, new_view, new_load, new_parts)
        else:
            _draft_path(project, page_id).unlink(missing_ok=True)
        try:
            model = screen_files.merged_model(new_view, new_load, new_parts, app_root=project.app_root)
        except AdapterError as exc:
            raise EditorError(422, exc.code, str(exc), line=exc.line)
        return {"revision": revision, "draftRevision": revision_of(new_view, new_load, new_parts), "dirty": dirty,
                "unchanged": new_view == start_view and new_load == start_load and new_parts == start_parts,
                "model": model, "source": {"view": new_view, "load": new_load,
                                           **({"parts": new_parts} if new_parts else {})}}


def open_page(project: Project, page_id: str, *, annotate: bool = True) -> dict[str, Any]:
    svc = load_blueprint(project)
    with _lock(project.root):
        page, row, view, load, revision = _state(svc, project, page_id)
        doc = svc.doc
        if row is None:
            return {"page": {"id": page_id, "name": page.get("name"), "route": page.get("route"),
                             "purpose": page.get("purpose") or ""},
                    "coded": False, "revision": revision, "model": None, "source": None,
                    "reason": "This page was laid out automatically and has no designed code yet. "
                              "Ask Smith to design it, then it can be edited here.",
                    "registry": registry(), "pages": _page_refs(doc), "workflows": _workflow_refs(doc),
                    "entities": _entity_refs(doc), "theme": _theme(doc), "history": []}
        parts = screen_files.parts_of(row)
        _ensure_baseline(project, page_id, view, load, doc.get("version"), parts)
        try:
            model = screen_files.merged_model(view, load, parts, app_root=project.app_root)
        except AdapterError as exc:
            raise EditorError(422, exc.code, str(exc), line=exc.line)
        if annotate:
            _annotate_app_copy(project, doc, page, view, parts)
        # Unsaved edits, when there are any, are what the person sees and edits.
        draft = read_draft(project, page_id, revision)
        if draft:
            try:
                model = screen_files.merged_model(draft["view"], draft["load"], draft["parts"] or parts,
                                                  app_root=project.app_root)
                view, load, parts = draft["view"], draft["load"], draft["parts"] or parts
            except AdapterError:
                draft = None
        return {
            "draft": {"revision": draft["revision"], "base": revision} if draft else None,
            "page": {"id": page_id, "name": page.get("name"), "route": page.get("route"),
                     "purpose": page.get("purpose") or "", "access": page.get("access") or "authenticated",
                     "file": f"{code_page_dir(page)}/view.tsx",
                     # A split screen's files, for the code view to show each.
                     "parts": sorted(parts)},
            "coded": True,
            "revision": revision,
            "model": model,
            "source": {"view": view, "load": load, **({"parts": parts} if parts else {})},
            "registry": registry(),
            "pages": _page_refs(doc),
            "workflows": _workflow_refs(doc),
            "entities": _entity_refs(doc),
            "roles": [str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")],
            "widgets": _widget_refs(doc),
            "samples": adapter.samples(_entities_for_samples(doc), app_root=project.app_root),
            "theme": _theme(doc),
            "history": history(project, page_id)[-30:],
            "toolchain": {"typecheck": (project.app_root / "node_modules/.bin/tsc").exists()},
        }


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def _check(doc: dict, project: Project, page_id: str, view: str, load: str,
           parts: dict[str, str] | None = None) -> list[dict]:
    """The compiler and the page rules, as findings. Raises when there is no compiler."""
    from services.blueprint.ui_engineer import _static_findings, typecheck
    raw = [f"view.tsx(1,1): error RULE: {m}" if not m.startswith(("view.tsx", "load.ts")) else m
           for m in _static_findings(load, view)]
    for key, code in (parts or {}).items():
        raw += [f"parts/{key}.tsx(1,1): error RULE: {m.split(':', 1)[1].strip()}"
                for m in _static_findings("", code) if m.startswith("view.tsx")]
    try:
        raw += typecheck(doc, project.app_root, page_id, load, view, parts=parts or None)
    except RuntimeError as exc:
        raise EditorError(503, "no-compiler",
                          "The application is not installed on this machine yet, so changes cannot be "
                          "checked before they are saved. Run the build once, then edit.") from exc
    return diagnostics.findings(raw)


def _write(svc: BlueprintService, project: Project, page: dict, row: dict, view: str, load: str,
           *, label: str, parts: dict[str, str] | None = None) -> int | None:
    page_id = str(page.get("id"))
    # A SPLIT SCREEN'S PARTS ARE WRITTEN WITH IT. The row is replaced whole: a
    # save that wrote only load and view took the parts out of the Blueprint,
    # the projection removed their files, and the frame stopped compiling.
    body = {"page": page_id, "load": load, "view": view, **({"parts": parts} if parts else {}),
            "rationale": str(row.get("rationale") or ""),
            "requirements": list(row.get("requirements") or page.get("requirements") or [])}
    with svc.lock:
        apply_agent_result(svc, AgentResult(task_id=f"TASK-editor-{page_id}-{revision_of(view, load, parts)}",
                                            agent="ui_engineer", confidence=1.0,
                                            proposals=[ArtifactProposal(section="pageCode", natural_key=page_id, body=body)]),
                           commit=True, user_request=label)
        project_code_pages(svc.doc, project.app_root)
    _annotate_app_copy(project, svc.doc, page, view, parts)
    return svc.doc.get("version")


def apply(project: Project, page_id: str, *, base_revision: str, ops: list[dict[str, Any]],
          label: str = "Edit", kind: str = "edit", source: dict[str, str] | None = None,
          check: bool | None = None) -> dict[str, Any]:
    """One transaction: ops against `base_revision` (or a whole `source`), checked, written.

    Returns the new revision and model. Raises EditorError 409 when the page
    has moved on, 422 with findings when the result does not compile.
    """
    if not ops and source is None:
        raise EditorError(400, "empty", "Nothing to change.")
    svc = load_blueprint(project)
    with _lock(project.root):
        page, row, view, load, revision = _state(svc, project, page_id)
        if row is None:
            raise EditorError(409, "not-coded", "This page has no designed code to edit yet.")
        if base_revision != revision:
            raise EditorError(409, "stale", "The page changed since you last loaded it — your change was not "
                                            "applied. Reload to see the latest version and try again.",
                              current=revision)
        parts = screen_files.parts_of(row)
        try:
            if source is not None:
                new_view, new_load = str(source.get("view", view)), str(source.get("load", load))
                new_parts = {**parts, **{str(k): str(v) for k, v in (source.get("parts") or {}).items()}}
            else:
                # An op names its file by its ids (`coupons:r0.2` is a part's);
                # `load` ops extend what the page reads.
                new_view, new_load, new_parts = screen_files.patch_all(view, load, parts, list(ops),
                                                                       app_root=project.app_root)
        except AdapterError as exc:
            raise EditorError(422, exc.code, str(exc), line=exc.line)
        both = {"parts": new_parts} if new_parts else {}
        if new_view == view and new_load == load and new_parts == parts:
            _draft_path(project, page_id).unlink(missing_ok=True)
            model = screen_files.merged_model(view, load, parts, app_root=project.app_root)
            return {"revision": revision, "model": model, "source": {"view": view, "load": load, **both},
                    "checked": False, "unchanged": True, "version": svc.doc.get("version")}
        must_check = check if check is not None else not (
            source is None and all(op.get("op") in _TYPE_SAFE_OPS and op.get("file") != "load" for op in ops))
        found: list[dict] = []
        if must_check:
            found = _check(svc.doc, project, page_id, new_view, new_load, new_parts)
            if found:
                raise EditorError(422, "does-not-compile",
                                  "That change would break the page, so it was not saved.", findings=found)
        version = _write(svc, project, page, row, new_view, new_load, label=label, parts=new_parts)
        _draft_path(project, page_id).unlink(missing_ok=True)
        new_rev = revision_of(new_view, new_load, new_parts)
        entry = _record(project, page_id, revision=new_rev, parent=revision, label=label, kind=kind,
                        view=new_view, load=new_load, version=version, parts=new_parts)
        model = screen_files.merged_model(new_view, new_load, new_parts, app_root=project.app_root)
        return {"revision": new_rev, "model": model, "source": {"view": new_view, "load": new_load, **both},
                "checked": must_check, "unchanged": False, "version": version, "history": entry}


def restore(project: Project, page_id: str, *, revision: str, expected: str) -> dict[str, Any]:
    """Bring back a revision from the page's history — it compiled when it was
    recorded, so it is written without asking the compiler again."""
    entries = [e for e in history(project, page_id, with_sources=True) if e.get("revision") == revision]
    if not entries:
        raise EditorError(404, "no-revision", "That version is not in this page's history.")
    entry = entries[-1]
    return apply(project, page_id, base_revision=expected, ops=[],
                 source={"view": entry["view"], "load": entry["load"], **({"parts": entry["parts"]} if entry.get("parts") else {})},
                 label=f"Restored “{entry.get('label') or revision}”", kind="restore", check=False)


def check_page(project: Project, page_id: str) -> dict[str, Any]:
    """The compiler's view of the page as it is — for the readiness check."""
    svc = load_blueprint(project)
    page, row, view, load, revision = _state(svc, project, page_id)
    if row is None:
        return {"revision": revision, "findings": [], "checked": False}
    try:
        found = _check(svc.doc, project, page_id, view, load, screen_files.parts_of(row))
    except EditorError as exc:
        return {"revision": revision, "findings": [], "checked": False, "reason": str(exc)}
    return {"revision": revision, "findings": found, "checked": True}
