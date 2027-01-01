"""App settings → Permissions: which of an application's roles may do which
action, edited by its owner with no code.

The matrix is the one `permission_matrix` derives and the app projects as
`src/lib/permissions.ts` — the answer its buttons, server routes, workflows and
menu all read. Rows are what can be asked about: each record kind's read,
create, update and delete and the actions beyond them that a workflow step or
a permission names (approve, export…), each process's run, each module and
each page section. Columns are the roles.

A CELL IS DERIVED UNTIL SOMEONE DECIDES IT. Who may act was always worked out
from the pages each role reaches, and that is what a row shows until it is
changed. Changing a record or process row writes a permission that says it is
the decision (`enforced`) and gives it to exactly the roles ticked; "use the
pages again" takes the decision back. A module or a section says who sees it
with its own `roles`, as a section always has.

Roles are added, renamed and deleted here too. A rename keeps the role's id
and its old name (`formerNames`), so a person whose account still holds the
old name keeps the role, and every place the Blueprint names the role by name
is renamed with it. The last administrator role, the role people sign up as
and the only role left cannot be deleted.

Every save is one version of the Blueprint, projected through the same
functions Smith's access change uses; the preview shows it at once, the live
app with its next publish.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: A role's name: what the session carries and every person reads.
MAX_ROLE_NAME = 60
MAX_ROLES = 50
MAX_CELLS = 5_000

#: Keys under which the Blueprint names a role BY NAME (not by id). A rename
#: rewrites an exact match under these and nothing else, so a label that
#: happens to read "Manager" is never touched.
_NAME_KEYS = frozenset({"unscopedRoles", "assigneeRole", "assignee", "role", "roles", "signupRole",
                        "signupRoles", "audience", "approverRole", "escalateTo", "launchRoles"})


class PermissionsRefused(ValueError):
    """What was asked cannot be done, said in words. `status` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_LOCK = threading.Lock()


def _lock(output_dir: str | Path) -> threading.RLock:
    key = str(Path(output_dir).resolve())
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(key, threading.RLock())


def _live(rows: Any) -> list[dict]:
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("status") != "DEPRECATED"]


def _load(output_dir: str | Path | None):
    from services.blueprint.service import BlueprintService
    if not output_dir:
        raise PermissionsRefused("This app has not been built yet.", 409)
    try:
        return BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError as exc:
        raise PermissionsRefused("This app has no Blueprint yet.", 409) from exc


def _admins(doc: dict) -> set[str]:
    """The role names that are an administrator's: the one the built-in admin
    account holds, and any role called an administrator."""
    from services.blueprint.account_model import admin_role
    names = {str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    out = {n for n in names if re.search(r"\badmin", n, re.I)}
    one = admin_role(doc)
    if one:
        out.add(one)
    return out


# --------------------------------------------------------------------------- #
# What the owner sees
# --------------------------------------------------------------------------- #

_KIND_GROUP = {"entity": "records", "workflow": "processes", "module": "modules", "section": "sections"}


def _cell(cell: list[str] | None, roles: list[str]) -> dict[str, Any]:
    """A matrix cell as ticks: the roles allowed, and whether a signed-out
    visitor is too (a public page's doing, not the matrix's)."""
    if cell is None:
        return {"allowed": list(roles), "open": True, "public": False}
    allowed = list(roles) if "@signed-in" in cell else [r for r in roles if r in cell]
    return {"allowed": allowed, "open": False, "public": "*" in cell}


def view_of(doc: dict) -> dict[str, Any]:
    from services.blueprint.account_model import signup_roles
    from services.blueprint.permission_matrix import permission_matrix

    matrix = permission_matrix(doc)
    names = list(matrix["roles"])
    admins, signup = _admins(doc), set(signup_roles(doc))
    roles = [{"id": str(r.get("id")), "name": str(r.get("name")), "description": str(r.get("description") or ""),
              "admin": str(r.get("name")) in admins, "signup": str(r.get("name")) in signup}
             for r in _live(doc.get("roles")) if r.get("id") and r.get("name")]
    groups: dict[str, list[dict]] = {"records": [], "processes": [], "modules": [], "sections": []}
    for s in matrix["subjects"]:
        rows = [{"action": a, **_cell(cell, names), "decided": a in s["decided"]} for a, cell in s["actions"].items()]
        entry = {"subject": s["key"], "id": s["id"], "kind": s["kind"], "label": s["label"], "actions": rows}
        if s["kind"] == "section":
            entry["page"] = s["page"]
        groups[_KIND_GROUP[s["kind"]]].append(entry)
    return {"roles": roles, **groups, "limits": {"roles": MAX_ROLES, "name": MAX_ROLE_NAME}}


def view(output_dir: str | Path) -> dict[str, Any]:
    return view_of(_load(output_dir).doc)


# --------------------------------------------------------------------------- #
# Roles
# --------------------------------------------------------------------------- #

def _tidy_name(raw: Any) -> str:
    name = " ".join(str(raw or "").split())
    if not name:
        raise PermissionsRefused("A role needs a name.")
    if len(name) > MAX_ROLE_NAME:
        raise PermissionsRefused(f"A role's name is at most {MAX_ROLE_NAME} characters.")
    if name in ("*", "@signed-in") or name.startswith("@"):
        raise PermissionsRefused(f"{name!r} cannot be a role's name.")
    return name


def _rename_refs(node: Any, old: str, new: str) -> Any:
    """Every place the Blueprint names the role by name, under the keys that
    hold role names (`_NAME_KEYS`), and `initialRoute`'s keys."""
    if isinstance(node, list):
        return [_rename_refs(v, old, new) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k == "initialRoute" and isinstance(v, dict):
            out[k] = {(new if str(rk).lower() == old.lower() else rk): rv for rk, rv in v.items()}
        elif k in _NAME_KEYS and isinstance(v, str):
            out[k] = new if v == old else v
        elif k in _NAME_KEYS and isinstance(v, list):
            out[k] = [new if x == old else _rename_refs(x, old, new) for x in v]
        else:
            out[k] = _rename_refs(v, old, new)
    return out


def _strip_role_id(doc: dict, rid: str) -> None:
    """A deleted role's id leaves every list of who a page, section or module is for."""
    for p in doc.get("pages") or []:
        if not isinstance(p, dict):
            continue
        if rid in (p.get("users") or []):
            p["users"] = [u for u in p["users"] if u != rid]
        for sec in p.get("sections") or []:
            if isinstance(sec, dict) and rid in (sec.get("roles") or []):
                sec["roles"] = [r for r in sec["roles"] if r != rid]
    for m in doc.get("modules") or []:
        if isinstance(m, dict) and rid in (m.get("roles") or []):
            m["roles"] = [r for r in m["roles"] if r != rid]


def _carry_id(svc: Any, rid: str, old: str, new: str) -> None:
    """THE SAME ROLE, RENAMED. A role's id follows its name in the registry; a
    rename carries the id to the new name, or the next write of the role by
    name would mint a second one beside it."""
    from services.blueprint.ids import IdAllocator, role_key
    try:
        with IdAllocator.session(output_dir=svc.output_dir) as alloc:
            if alloc.lookup(role_key(old)) == rid and not alloc.lookup(role_key(new)):
                alloc.rebind(old_key=role_key(old), new_key=role_key(new))
    except Exception:  # noqa: BLE001 — the role is still renamed under its id
        logger.warning("[permissions] could not carry %s's id to its new name", rid)


def _apply_roles(svc: Any, asked: list[dict] | None, said: list[str]) -> None:
    """Add, rename and delete roles so the live roles are `asked` (in order of
    the request). `None` leaves the roles as they are."""
    from services.blueprint.account_model import signup_roles
    from services.blueprint.ids import role_key

    if asked is None:
        return
    doc = svc.doc
    live = {str(r.get("id")): r for r in _live(doc.get("roles")) if r.get("id")}
    if len(asked) > MAX_ROLES:
        raise PermissionsRefused(f"An app has at most {MAX_ROLES} roles.")
    if not asked:
        raise PermissionsRefused("An app needs at least one role.")
    seen: set[str] = set()
    plan: list[tuple[dict | None, str]] = []
    for entry in asked:
        name = _tidy_name(entry.get("name"))
        if name.lower() in seen:
            raise PermissionsRefused(f"Two roles are called {name!r}; each role needs its own name.")
        seen.add(name.lower())
        rid = str(entry.get("id") or "")
        if rid and rid not in live:
            raise PermissionsRefused(f"{rid} is not a role of this app (it may have been deleted meanwhile).", 409)
        plan.append((live.get(rid) if rid else None, name))

    kept = {str(r["id"]) for r, _ in plan if r is not None}
    gone = [r for rid, r in live.items() if rid not in kept]
    admins, signup = _admins(doc), set(signup_roles(doc))
    remaining = {name for _, name in plan}
    for r in gone:
        name = str(r.get("name"))
        if name in signup:
            raise PermissionsRefused(f"People sign up as {name}, so it cannot be deleted. Change who signs up as "
                                     "which role first.")
        if name in admins and not any(n in admins or re.search(r"\badmin", n, re.I)
                                      for n in remaining if n != name):
            raise PermissionsRefused(f"{name} is the app's last administrator role, so it cannot be deleted: "
                                     "nobody could run the app's back office.")
    # Renames first, so a deleted role's name may be given to another.
    for role, name in plan:
        if role is None or role.get("name") == name:
            continue
        old = str(role.get("name"))
        clash = next((r for r in _live(doc.get("roles")) if r is not role and str(r.get("name")).lower() == name.lower()
                      and str(r.get("id")) in kept), None)
        if clash is not None:
            raise PermissionsRefused(f"There is already a role called {name}.")
        former = [n for n in (role.get("formerNames") or []) if n != name]
        role["formerNames"] = list(dict.fromkeys([*former, old]))
        role["name"] = name
        _carry_id(svc, str(role.get("id")), old, name)
        for key in list(doc):
            if key not in ("roles", "changeHistory"):
                doc[key] = _rename_refs(doc[key], old, name)
        said.append(f"{old} is now called {name}.")
    for r in gone:
        r["status"] = "DEPRECATED"
        _strip_role_id(doc, str(r.get("id")))
        said.append(f"{r.get('name')} was deleted.")
    for role, name in plan:
        if role is not None:
            continue
        svc.upsert("roles", {"name": name, "description": "", "permissions": []}, natural_key=role_key(name))
        said.append(f"{name} was added.")


# --------------------------------------------------------------------------- #
# Cells
# --------------------------------------------------------------------------- #

def _set_holders(doc: dict, perm_ids: set[str], holders: set[str]) -> None:
    for r in _live(doc.get("roles")):
        have = [p for p in (r.get("permissions") or []) if p not in perm_ids]
        if str(r.get("name")) in holders:
            have += sorted(perm_ids)
        r["permissions"] = list(dict.fromkeys(have))


def _decide(svc: Any, subject: dict, action: str, holders: set[str] | None) -> bool:
    """Write the decision for one record or process action; `None` takes it back.
    True when the Blueprint changed."""
    from services.blueprint.ids import permission_key
    from services.blueprint.permission_matrix import norm_action

    doc = svc.doc
    sid = subject["id"]
    mine = [p for p in _live(doc.get("permissions"))
            if p.get("enforced") is True and norm_action(p.get("action")) == action
            and str(p.get("subject") or "") == sid]
    if holders is None:
        for p in mine:
            p["enforced"] = False
        return bool(mine)
    if not mine:
        name = f"{subject['label']}: {action.replace('_', ' ')}"
        body = {"name": name, "subject": sid, "action": action, "enforced": True}
        mine = [svc.upsert("permissions", body, natural_key=permission_key(sid, action, name))]
        # An upsert may have found a note with the same name: it is the decision now.
        mine[0]["enforced"] = True
    _set_holders(doc, {str(p["id"]) for p in mine}, holders)
    return True


def _role_ids(doc: dict, names: set[str]) -> list[str]:
    return [str(r.get("id")) for r in _live(doc.get("roles")) if str(r.get("name")) in names]


def _apply_cells(svc: Any, cells: list[dict], said: list[str]) -> int:
    from services.blueprint.permission_matrix import RECORD_ACTIONS, norm_action, permission_matrix

    if len(cells) > MAX_CELLS:
        raise PermissionsRefused(f"At most {MAX_CELLS} changes can be saved at once.")
    doc = svc.doc
    matrix = permission_matrix(doc)
    subjects = {s["key"]: s for s in matrix["subjects"]}
    roles = list(matrix["roles"])
    changed = 0
    for cell in cells:
        key = str(cell.get("subject") or "")
        s = subjects.get(key)
        if s is None:
            raise PermissionsRefused(f"{key!r} is not something this app's permissions cover.")
        action = norm_action(cell.get("action"))
        if not action:
            raise PermissionsRefused(f"A change to {s['label']} names no action.")
        if s["kind"] in ("module", "section") and action != "view":
            raise PermissionsRefused(f"{s['label']} is only shown or not shown; it has no {action!r}.")
        if s["kind"] == "entity" and action not in s["actions"] and not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", action):
            raise PermissionsRefused(f"{action!r} is not an action name (lower-case words, like export or assign).")
        if s["kind"] == "workflow" and action in RECORD_ACTIONS:
            raise PermissionsRefused(f"{s['label']} is a process: it is run (execute), not {action}.")
        if cell.get("reset"):
            if s["kind"] in ("entity", "workflow"):
                if _decide(svc, s, action, None):
                    changed += 1
                    said.append(f"{s['label']} — {action}: back to what the pages allow.")
                continue
            holders: set[str] = set(roles)
        else:
            unknown = [str(n) for n in cell.get("roles") or [] if str(n) not in roles]
            if unknown:
                raise PermissionsRefused(f"{', '.join(unknown)} is not a role of this app.")
            holders = {str(n) for n in cell.get("roles") or []}
        if s["kind"] in ("module", "section"):
            if not holders:
                raise PermissionsRefused(f"{s['label']} has to be shown to at least one role.")
            ids = [] if holders == set(roles) else _role_ids(doc, holders)
            target = _module(doc, s["id"]) if s["kind"] == "module" else _section(doc, s)
            if target is None:
                raise PermissionsRefused(f"{s['label']} is no longer part of this app.", 409)
            if sorted(target.get("roles") or []) != sorted(ids):
                target["roles"] = ids
                changed += 1
                said.append(f"{s['label']}: shown to {', '.join(sorted(holders)) if ids else 'every role'}.")
            continue
        before = s["actions"].get(action)
        now = set(roles) if before is None else (set(roles) if "@signed-in" in before else set(before) & set(roles))
        if holders == now and action not in s["decided"]:
            continue
        if _decide(svc, s, action, holders):
            changed += 1
            said.append(f"{s['label']} — {action.replace('_', ' ')}: "
                        f"{', '.join(sorted(holders)) if holders else 'no role'}.")
    return changed


def _module(doc: dict, mid: str) -> dict | None:
    return next((m for m in _live(doc.get("modules")) if str(m.get("id")) == mid), None)


def _section(doc: dict, s: dict) -> dict | None:
    page = next((p for p in _live(doc.get("pages")) if str(p.get("id")) == s["page"]["id"]), None)
    if page is None:
        return None
    return next((sec for sec in page.get("sections") or []
                 if isinstance(sec, dict) and str(sec.get("key")) == s["section"]), None)


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #

def _project(svc: Any, output_dir: str | Path) -> list[str]:
    """The same projections Smith's access change writes: the gates, the
    matrix (`permissions.ts`, beside the entity access), the launch roles, the
    pages' code and the menu — a module's roles decide what the rail lists —
    and the seed accounts, one per role."""
    root = Path(output_dir) / "app"
    if not root.is_dir():
        return []
    from services.smith.access_change import _project as project_access
    return project_access(svc, str(root))


def save(output_dir: str | Path, *, roles: list[dict] | None = None, cells: list[dict] | None = None,
         asked: str = "App settings → Permissions") -> dict[str, Any]:
    """Roles as `roles` says (None: unchanged), then each cell of `cells`
    ({subject, action, roles: [names]} or {subject, action, reset: true}):
    one version of the Blueprint, projected."""
    from services.blueprint.service import BlueprintInvalid

    with _lock(output_dir):
        svc = _load(output_dir)
        before = svc.snapshot()
        said: list[str] = []
        _apply_roles(svc, roles, said)
        changed = _apply_cells(svc, cells or [], said)
        if not said and not changed:
            return {"said": "Nothing changed.", "edited_paths": [], **view_of(svc.doc)}
        try:
            svc.validate()
        except BlueprintInvalid as exc:
            raise PermissionsRefused(f"These permissions do not fit the Blueprint: {exc}") from exc
        text = " ".join(said)
        record = svc.commit(user_request=asked, smith_interpretation=text, before=before, affected=[])
        files = _project(svc, output_dir)
        return {"said": text, "version": int(record.get("version") or 0), "edited_paths": files, **view_of(svc.doc)}


__all__ = ["PermissionsRefused", "save", "view", "view_of"]
