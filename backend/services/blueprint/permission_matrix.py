"""The permission matrix: which of an application's roles may do which action
on which record kind, process, module and page section — one answer, read by
the app's buttons, its server routes, its workflows and its menu.

WHO MAY ACT WAS ANSWERED IN FOUR PLACES, NONE OF THEM THE PERMISSIONS. The
data route asked `ENTITY_ACCESS` (derived from the pages each role reaches),
the execute route asked `LAUNCH_ROLES` (derived from the pages a workflow is
launched from), the menu asked the page's own restriction, and a section's
`roles` were baked into the page's code by its writer. The Blueprint's
`permissions` were authored beside all of that and enforced nowhere. A button
for an action the role could not do was shown, pressed, and refused.

So the derived answers stay what they are — every running app depends on
them — and a permission that says it is the decision (`enforced`) replaces the
derived answer for its subject and action. Modules and sections say who sees
them with their own `roles`, as a page section always has. This module puts
all of it in one table (`permission_matrix`) and projects it as
`src/lib/permissions.ts`: the matrix as data plus `can`, `canSee` and
`mayRun`, pure functions the server and the browser both import.

A cell is a list of role NAMES (the session carries the name), or `None` when
nothing restricts it. Two markers keep what the derivation already meant:
"*" admits a signed-out visitor (a public page) and "@signed-in" admits anyone
signed in (a page open to every role).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

#: The four things the data route does to a record kind.
RECORD_ACTIONS: tuple[str, ...] = ("read", "create", "update", "delete")
#: What a person does to a process, a module and a section.
RUN, VIEW = "execute", "view"
PUBLIC, SIGNED_IN = "*", "@signed-in"
#: A step that waits for a person: its action is that person's, not the launcher's.
_HUMAN_STEPS = frozenset({"user_task", "approval", "assignment", "task_pool"})

PERMISSIONS_FILE = "src/lib/permissions.ts"


def _live(rows: Any) -> list[dict]:
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("status") != "DEPRECATED"]


def norm_action(raw: Any) -> str:
    """An action as the matrix spells it: lower case, words joined by `_`."""
    return re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())


def role_names(doc: dict) -> dict[str, str]:
    """Live role id -> name."""
    return {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles"))
            if r.get("id") and r.get("name")}


def _entities(doc: dict) -> dict[str, dict]:
    return {str(e.get("id")): e for e in (doc.get("data") or {}).get("entities") or []
            if isinstance(e, dict) and e.get("id")}


def entity_slug(entity: dict) -> str:
    """The key the data route and `ENTITY_ACCESS` know an entity by."""
    return str(entity.get("table") or str(entity.get("name") or "").lower())


def _subject_id(doc: dict, raw: Any) -> str:
    """A permission's subject as an artifact id; an entity named by its name
    (as older permissions sometimes are) is read as that entity."""
    text = str(raw or "").strip()
    if not text:
        return ""
    by_name = {str(e.get("name")): eid for eid, e in _entities(doc).items()}
    return by_name.get(text, text)


def decisions(doc: dict) -> dict[tuple[str, str], set[str]]:
    """(subject id, action) -> the role names holding an enforced permission
    for it. A subject and action with no enforced permission is absent: the
    derived answer stands there."""
    roles = _live(doc.get("roles"))
    out: dict[tuple[str, str], set[str]] = {}
    for perm in _live(doc.get("permissions")):
        if perm.get("enforced") is not True:
            continue
        subject = _subject_id(doc, perm.get("subject") or perm.get("entity"))
        action = norm_action(perm.get("action"))
        if not subject or not action:
            continue
        holders = {str(r.get("name")) for r in roles
                   if r.get("name") and perm.get("id") in (r.get("permissions") or [])}
        out.setdefault((subject, action), set()).update(holders)
    return out


def decide_record_access(doc: dict, derived: dict[str, dict[str, list[str]]]) -> dict[str, dict[str, list[str]]]:
    """`entity_access` with the decided cells applied: a decided action of a
    record kind gets its own key (`read`, `create`, `update`, `delete`) beside
    the derived `read`/`write`, which the data route reads first.

    A SIGNED-OUT VISITOR KEEPS WHAT A PUBLIC PAGE GAVE THEM to read and to
    create — a public listing, a public sign-up form — because a decision is
    about the signed-in roles the matrix lists; it never lets a visitor update
    or delete. An entity no page declared was open to every signed-in role;
    given a decision, its other actions say so by naming every role."""
    decided = decisions(doc)
    if not decided:
        return derived
    everyone = sorted(set(role_names(doc).values()))
    out = {k: dict(v) for k, v in derived.items()}
    for eid, entity in _entities(doc).items():
        cells = {a: decided[(eid, a)] for a in RECORD_ACTIONS if (eid, a) in decided}
        if not cells:
            continue
        slug = entity_slug(entity)
        row = out.get(slug) or {"read": list(everyone), "write": list(everyone)}
        for action, holders in cells.items():
            was = set(row["read"] if action == "read" else row["write"])
            keep = {PUBLIC} if action in ("read", "create") and PUBLIC in was else set()
            row[action] = sorted(set(holders) | keep)
        out[slug] = row
    return out


def decide_launch_roles(doc: dict, derived: dict[str, list[str] | None]) -> dict[str, list[str] | None]:
    """`launch_roles` with a decided `execute` applied: the holders, plus "*"
    where a public page launches the process (a visitor is not a role)."""
    decided = decisions(doc)
    if not decided:
        return derived
    out = dict(derived)
    for wid in list(out):
        holders = decided.get((wid, RUN))
        if holders is None:
            continue
        keep = {PUBLIC} if PUBLIC in (out[wid] or []) else set()
        out[wid] = sorted(set(holders) | keep)
    return out


# --------------------------------------------------------------------------- #
# Modules and sections
# --------------------------------------------------------------------------- #

def module_viewers(doc: dict) -> dict[str, list[str]]:
    """Module id -> the role names it is shown to, for a module that names
    any. An id that names no live role narrows nothing (as a section's)."""
    names = role_names(doc)
    out: dict[str, list[str]] = {}
    for m in _live(doc.get("modules")):
        who = sorted({names[str(r)] for r in m.get("roles") or [] if str(r) in names})
        if m.get("id") and who:
            out[str(m["id"])] = who
    return out


def page_module_roles(doc: dict, page: dict) -> list[str] | None:
    """The roles a page's module admits, or None when its module (or the lack
    of one) restricts nothing."""
    mid = str(page.get("module") or "")
    if not mid:
        return None
    return module_viewers(doc).get(mid)


def page_roles_with_module(doc: dict, page: dict, own: list[str] | None) -> list[str] | None:
    """Who may open a page once its module's say is counted: its own
    restriction (`own`, None for any signed-in role) narrowed to the module's
    roles. Where the two share no role the administrator's stands, as for a
    restricted page that names nobody — never an empty list, which every gate
    reads as "open"."""
    module = page_module_roles(doc, page)
    if module is None:
        return own
    if own is None:
        return module
    both = sorted(set(own) & set(module))
    if both:
        return both
    from services.blueprint.account_model import admin_role
    admin = admin_role(doc)
    return [admin] if admin else sorted(own)


def section_key(route: str, key: str) -> str:
    return f"{route}#{key}"


# --------------------------------------------------------------------------- #
# Steps that name an action
# --------------------------------------------------------------------------- #

def _workflow_slug(w: dict) -> str:
    from services.blueprint.projection import _workflow_slug as slug
    return slug(w)


def step_guard(doc: dict, workflow: dict, step: dict) -> dict[str, str] | None:
    """What a step that names an action is checked against when it runs:
    `{action, subject}`, the subject being the key `can` reads (the entity's
    slug, else the workflow's id). None for a step that names no action."""
    action = norm_action(step.get("action"))
    if not action:
        return None
    entity = _entities(doc).get(str(step.get("entity") or ""))
    subject = entity_slug(entity) if entity else str(workflow.get("id") or _workflow_slug(workflow))
    return {"action": action, "subject": subject}


def launcher_guards(doc: dict, workflow: dict) -> list[tuple[str, str]]:
    """The guarded steps the person who STARTS a process performs: every step
    reachable from the start without passing a step that waits for someone
    else. A button is offered only to a role that may do all of them; the
    steps after a wait are the task's, and are asked of whoever completes it."""
    steps = {str(s.get("key")): s for s in workflow.get("steps") or [] if isinstance(s, dict) and s.get("key")}
    if not steps:
        return []
    starts = [s for s in steps.values() if s.get("type") in ("start", "trigger")]
    frontier = [str(t) for s in starts for t in (s.get("next") or [])] or [next(iter(steps))]
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    while frontier:
        key = frontier.pop(0)
        if key in seen or key not in steps:
            continue
        seen.add(key)
        step = steps[key]
        if step.get("type") in _HUMAN_STEPS:
            continue
        guard = step_guard(doc, workflow, step)
        if guard and (guard["action"], guard["subject"]) not in out:
            out.append((guard["action"], guard["subject"]))
        frontier += [str(t) for t in step.get("next") or []]
    return out


# --------------------------------------------------------------------------- #
# The matrix
# --------------------------------------------------------------------------- #

def permission_matrix(doc: dict) -> dict[str, Any]:
    """Every subject the application can be asked about, with who may do each
    of its actions and whether that is decided or derived.

    `subjects[]`: {kind: entity|workflow|module|section, id, key, label,
    aliases, actions: {action: [role names] | None}, decided: [actions],
    and for a section its page}. `roles`: the role names, in order."""
    from services.blueprint.projection import entity_access, launch_roles
    from services.blueprint.screen_parts import section_audience

    decided = decisions(doc)
    names = role_names(doc)
    access = entity_access(doc)
    launch = launch_roles(doc)
    entities = _entities(doc)
    workflows = [w for w in _live(doc.get("workflows")) if w.get("id")]

    # The actions beyond CRUD each subject is asked about: the ones a step
    # performs and the ones a permission names, decided or not.
    extra: dict[str, list[str]] = {}

    def note(subject: str, action: str) -> None:
        if action and action not in RECORD_ACTIONS and action not in extra.setdefault(subject, []):
            extra[subject].append(action)

    for w in workflows:
        for s in w.get("steps") or []:
            if isinstance(s, dict) and norm_action(s.get("action")):
                sid = str(s.get("entity") or "") if str(s.get("entity") or "") in entities else str(w["id"])
                note(sid, norm_action(s.get("action")))
    for perm in _live(doc.get("permissions")):
        note(_subject_id(doc, perm.get("subject") or perm.get("entity")), norm_action(perm.get("action")))

    subjects: list[dict[str, Any]] = []
    for eid, e in entities.items():
        slug = entity_slug(e)
        row = access.get(slug)
        actions: dict[str, list[str] | None] = {}
        for a in RECORD_ACTIONS:
            actions[a] = None if row is None else list(row.get(a, row["read"] if a == "read" else row["write"]))
        for a in extra.get(eid, []):
            actions[a] = sorted(decided[(eid, a)]) if (eid, a) in decided else None
        subjects.append({
            "kind": "entity", "id": eid, "key": slug, "label": str(e.get("name") or slug),
            "aliases": sorted({eid, str(e.get("name") or ""), str(e.get("name") or "").lower(),
                               str(e.get("table") or ""), slug} - {""}),
            "actions": actions,
            "decided": [a for a in actions if (eid, a) in decided],
        })
    for w in workflows:
        wid = str(w["id"])
        actions = {RUN: launch.get(wid)}
        for a in extra.get(wid, []):
            if a != RUN:
                actions[a] = sorted(decided[(wid, a)]) if (wid, a) in decided else None
        subjects.append({
            "kind": "workflow", "id": wid, "key": wid, "label": str(w.get("name") or wid),
            "aliases": sorted({wid, _workflow_slug(w)} - {""}),
            "actions": actions,
            "decided": [a for a in actions if (wid, a) in decided],
        })
    viewers = module_viewers(doc)
    for m in _live(doc.get("modules")):
        if not m.get("id"):
            continue
        mid = str(m["id"])
        subjects.append({
            "kind": "module", "id": mid, "key": mid, "label": str(m.get("name") or mid),
            "aliases": sorted({mid, str(m.get("name") or "")} - {""}),
            "actions": {VIEW: viewers.get(mid)},
            "decided": [VIEW] if mid in viewers else [],
        })
    for p in _live(doc.get("pages")):
        route = str(p.get("route") or "")
        for sec in p.get("sections") or []:
            if not (isinstance(sec, dict) and sec.get("key") and route):
                continue
            key = section_key(route, str(sec["key"]))
            who = section_audience(doc, sec) or None
            subjects.append({
                "kind": "section", "id": key, "key": key,
                "label": str(sec.get("label") or sec["key"]),
                "page": {"id": str(p.get("id") or ""), "route": route, "name": str(p.get("name") or route)},
                "section": str(sec["key"]),
                "aliases": sorted({key, section_key(str(p.get("id") or ""), str(sec["key"]))} - {""}),
                "actions": {VIEW: who},
                "decided": [VIEW] if who else [],
            })
    former: dict[str, str] = {}
    for r in _live(doc.get("roles")):
        for old in r.get("formerNames") or []:
            if r.get("name") and str(old) not in names.values():
                former[str(old)] = str(r["name"])
    guards = {str(w["id"]): launcher_guards(doc, w) for w in workflows}
    slugs = {str(w["id"]): _workflow_slug(w) for w in workflows}
    return {"roles": list(names.values()), "formerNames": former, "subjects": subjects,
            "launchGuards": {k: v for k, v in guards.items() if v}, "workflowSlugs": slugs}


# --------------------------------------------------------------------------- #
# src/lib/permissions.ts
# --------------------------------------------------------------------------- #

_FUNCTIONS = r'''
/** Who is asking: a role name, or nothing for a signed-out visitor. */
export type Who = string | null | undefined;
/** What `canSee` is asked about: a module (id or name), or a page's section. */
export type Seen = string | { module: string } | { page: string; section: string };

/** A list's own entry, never what every object inherits: a role, subject or
 *  action named like `constructor` or `toString` is looked up as a name. */
function own<T>(list: Record<string, T> | null | undefined, key: string): T | undefined {
  return list != null && Object.prototype.hasOwnProperty.call(list, key) ? list[key] : undefined;
}

/** An account still holding a role's former name holds the role. */
export function roleOf(role: Who): string {
  const r = String(role ?? "");
  return own(FORMER_NAMES, r) ?? r;
}

/** The key a subject is filed under, by any name it goes by — or null. */
export function subjectKey(subject: string): string | null {
  const s = String(subject ?? "");
  return own(SUBJECTS, s) ?? own(SUBJECTS, s.toLowerCase()) ?? null;
}

function admits(list: string[] | null | undefined, role: Who, signedIn: boolean): boolean {
  if (list == null) return true;
  if (list.includes("*")) return true;
  if (!signedIn) return false;
  if (list.includes("@signed-in")) return true;
  return list.includes(roleOf(role));
}

/**
 * May this role do `action` on `subject` (a record kind, a process)? A
 * subject or action nothing restricts is open, as the routes treat it. A
 * signed-out visitor is told yes only where a public page let them.
 */
export function can(role: Who, action: string, subject: string, opts: { signedIn?: boolean } = {}): boolean {
  const key = subjectKey(subject);
  if (!key) return true;
  const cell = own(own(MATRIX, key), String(action ?? "").trim().toLowerCase());
  return admits(cell, role, opts.signedIn ?? Boolean(role));
}

/** Is this module, or this section of a page, shown to the role? */
export function canSee(role: Who, what: Seen, opts: { signedIn?: boolean } = {}): boolean {
  const name = typeof what === "string" ? what
    : "module" in what ? what.module
    : `${what.page}#${what.section}`;
  return can(role, "view", name, opts);
}

/**
 * May this role start the process: launch it, and do every guarded step it
 * performs before the process waits for someone else? What a button asks
 * before it is drawn.
 */
export function mayRun(role: Who, workflow: string, opts: { signedIn?: boolean } = {}): boolean {
  const key = own(WORKFLOWS, String(workflow ?? "")) ?? String(workflow ?? "");
  const signedIn = opts.signedIn ?? Boolean(role);
  if (!admits(own(own(MATRIX, key), "execute"), role, signedIn)) return false;
  return (own(LAUNCH_GUARDS, key) ?? []).every(([action, subject]) => can(role, action, subject, { signedIn }));
}
'''


def render_permissions_module(matrix: dict[str, Any]) -> str:
    cells: dict[str, dict[str, list[str] | None]] = {}
    subjects: dict[str, str] = {}
    for s in matrix.get("subjects") or []:
        cells[s["key"]] = s["actions"]
        for alias in s.get("aliases") or []:
            subjects.setdefault(alias, s["key"])
            subjects.setdefault(alias.lower(), s["key"])
    # A process is looked up on its own: its slug can be a record kind's
    # table name ("orders"), and `mayRun` must not read the record's row.
    workflows = {wid: wid for wid in (matrix.get("workflowSlugs") or {})}
    workflows.update({slug: wid for wid, slug in (matrix.get("workflowSlugs") or {}).items() if slug})
    guards = {k: [list(g) for g in v] for k, v in (matrix.get("launchGuards") or {}).items()}
    return "".join([
        "// Generated from the Living Blueprint (permission_matrix). Edit the Blueprint —\n",
        "// App settings → Permissions, or ask Smith — not this file.\n",
        "//\n",
        "// Who may do which action on which record kind, process, module and page\n",
        "// section. A cell lists role names; null means nothing restricts it; \"*\"\n",
        "// admits a signed-out visitor and \"@signed-in\" anyone signed in. Pure data and\n",
        "// pure functions, so the server routes and the browser read the same answer.\n",
        "\n",
        f"export const ROLES: string[] = {json.dumps(matrix.get('roles') or [])};\n",
        "\n",
        "/** A role's former name -> the role it now is. */\n",
        f"export const FORMER_NAMES: Record<string, string> = {json.dumps(matrix.get('formerNames') or {}, indent=2, sort_keys=True)};\n",
        "\n",
        "/** subject key -> action -> who may. */\n",
        "export const MATRIX: Record<string, Record<string, string[] | null>> = ",
        json.dumps(cells, indent=2, sort_keys=True), ";\n",
        "\n",
        "/** Every name a subject goes by (id, name, table, slug) -> its key. */\n",
        "export const SUBJECTS: Record<string, string> = ",
        json.dumps(subjects, indent=2, sort_keys=True), ";\n",
        "\n",
        "/** A process's id and slug -> its key. */\n",
        "export const WORKFLOWS: Record<string, string> = ",
        json.dumps(workflows, indent=2, sort_keys=True), ";\n",
        "\n",
        "/** process -> the guarded steps the person starting it performs: [action, subject]. */\n",
        "export const LAUNCH_GUARDS: Record<string, Array<[string, string]>> = ",
        json.dumps(guards, indent=2, sort_keys=True), ";\n",
        _FUNCTIONS,
    ])


def project_permissions(doc: dict, app_root: str | Path) -> dict[str, Any]:
    """Write ``src/lib/permissions.ts``."""
    matrix = permission_matrix(doc)
    path = Path(app_root) / PERMISSIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_permissions_module(matrix), "utf-8")
    return {"files": [PERMISSIONS_FILE], "subjects": len(matrix["subjects"])}


__all__ = [
    "PERMISSIONS_FILE", "RECORD_ACTIONS", "decisions", "decide_launch_roles", "decide_record_access",
    "launcher_guards", "module_viewers", "norm_action", "page_roles_with_module", "permission_matrix",
    "project_permissions", "render_permissions_module", "step_guard",
]
