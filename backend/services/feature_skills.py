"""Feature skills: a feature built once, kept in the organisation's library, added to any app.

A written skill (`services.skills`) is guidance. A FEATURE skill is a package that builds a whole feature into
an app (an approval chain, a booking calendar with slots, a subscription paywall), so a feature one team got
right can be taken into another app with its names filled in, and checked once it is there. A package has:

  guidance     text, read by the build agents it routes to and by Smith, exactly as a written skill is
  fragment     the Blueprint parts that make the feature (entities and their fields, relationships, roles,
               permissions, pages, workflows, business rules), written with placeholders (`{{entity}}`,
               `{{approverRole}}`). Its ids are LOCAL to the package and renumbered when it is applied.
  parameters   what the person answers: name, label, kind (text, entity, role, field, number, choice),
               default, required. An entity or role parameter can BIND to one the app already has.
  components   optional code: a coded page (`pageCode`) or a part of the app's own kit (`componentKit`),
               as text with the same placeholders
  proofs       expected-behaviour statements (`learning.statements`), checked once the skill is applied

WHERE THINGS LIVE. The package is the organisation's (platform data: `models.skills.FeatureSkill`, one row per
version, never rewritten). The app records only what it took in: `appliedSkills` in its Blueprint (which
package, which version, which answers, what was added), and beside the Blueprint the guidance and proofs AS
APPLIED (`.forge/feature-skills.json`), so a newer version of the package never changes an app that applied an
older one, and the agents and the statement runner read it without a database. The organisation's library is
read into each project once per turn (`.forge/feature-skills-org.json`), as written skills are, so Smith can
find and apply one from a thread that has no database.

APPLYING is one Blueprint version: resolve the answers (refused in plain words when one is missing or wrong),
put them in for the placeholders, renumber the ids so nothing collides, merge (an entity or role a parameter
binds to is reused and only gains what it lacks; everything else is added), validate, commit, re-project, and
record. A dry run does all of it on a copy and returns the diff, writing nothing.

EXTRACTING is the other way round: the person picks entities, pages and workflows of an app; the package draft
holds those parts with their related roles, permissions, rules and the statements that cover them, the app's
own names turned into parameters (suggested here, editable before it is saved).
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

APPLIED_FILE = Path(".forge") / "feature-skills.json"
ORG_SNAPSHOT = Path(".forge") / "feature-skills-org.json"
PENDING_FILE = Path(".forge") / "feature-skills-pending.json"

#: Fragment section -> (where it goes in the Blueprint, the id prefix its members carry; "" = no id).
SECTIONS: dict[str, tuple[str, str]] = {
    "entities": ("data.entities", "ENTITY"),
    "relationships": ("data.relationships", ""),
    "roles": ("roles", "ROLE"),
    "permissions": ("permissions", "PERM"),
    "pages": ("pages", "PAGE"),
    "workflows": ("workflows", "FLOW"),
    "businessRules": ("businessRules", "RULE"),
}
#: The order artifacts are matched and numbered in: a permission names its subject, so it comes after it.
_ORDER = ("entities", "roles", "pages", "workflows", "permissions", "businessRules")
KINDS = ("text", "entity", "role", "field", "number", "choice")
COMPONENT_KINDS = ("page", "part")
PROOF_KINDS = ("page", "workflow", "request")

SEMVER = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
PARAM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
PART_FILE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,60}\.tsx?$")
#: A placeholder: `{{name}}` or `{{name.attr}}`. Only names the package declares are put in; any other
#: `{{…}}` is left as it is, because workflow steps use the same braces for their own values at run time.
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_]*)(?:\.([a-z]+))?\s*\}\}")
ATTRS = {"entity": ("name", "id", "table", "slug", "lower", "plural", "lowerplural"), "role": ("name", "id", "lower", "slug"),
         "field": ("name",), "text": ("lower", "slug"), "choice": ("lower", "slug"), "number": ()}

MIN_NAME, MAX_NAME = 3, 80
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 500
MAX_GUIDANCE = 40_000
MAX_PARAMS = 20
MAX_PROOFS = 30
MAX_COMPONENTS = 20
MAX_FRAGMENT_BYTES = 600_000
MAX_VALUE = 200
#: Versions of one skill read into a project for Smith (newest first): enough to pin one, not the whole history.
SNAPSHOT_VERSIONS = 5
SNAPSHOT_SKILLS = 60
PROPOSAL_HOURS = 6

_ID_TOKEN = re.compile(r"\b(REQ|ROLE|PERM|MODULE|PAGE|CMP|ENTITY|FLOW|RULE|API|TEST|DEC|INT|DEP|WIDGET|JOURNEY)-(\d{3,})\b")
#: What a local id becomes while the answers are put in, so an app id a `{{x.id}}` brings in can never be
#: mistaken for one of the package's own.
_SENTINEL = re.compile(r"⟦([A-Z]+-\d{3,})⟧")


class FeatureSkillError(ValueError):
    """A package that cannot be saved, or applied, in words for the person."""


# --------------------------------------------------------------------------- #
# Versions
# --------------------------------------------------------------------------- #

def parse_version(v: str) -> tuple[int, int, int]:
    m = SEMVER.match(str(v or "").strip())
    if not m:
        raise FeatureSkillError(f"“{v}” is not a version. Write it as three numbers, like 1.0.0.")
    return int(m[1]), int(m[2]), int(m[3])


def next_version(current: str, bump: str = "minor") -> str:
    major, minor, patch = parse_version(current)
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    return f"{major}.{minor + 1}.0"


def newest(versions: Iterable[str]) -> str:
    ok = [v for v in versions if SEMVER.match(str(v or ""))]
    return max(ok, key=parse_version) if ok else ""


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _collapse(text: Any) -> str:
    return " ".join(str(text or "").split())


def _clean(text: Any) -> str:
    from services import skill_library as lib
    return lib._INVISIBLE.sub("", str(text or ""))


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".feature-skills-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _walk_strings(node: Any, fn) -> Any:
    """`node` with `fn` applied to every string in it, keys included."""
    if isinstance(node, str):
        return fn(node)
    if isinstance(node, list):
        return [_walk_strings(v, fn) for v in node]
    if isinstance(node, dict):
        return {(fn(k) if isinstance(k, str) else k): _walk_strings(v, fn) for k, v in node.items()}
    return node


def _strings(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str):
                yield k
            yield from _strings(v)


def snake(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name or "").strip())
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def plural(word: str) -> str:
    if not word:
        return word
    if word.endswith(("s", "x", "z", "ch", "sh")):
        return word + "es"
    if word.endswith("y") and len(word) > 1 and word[-2] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


def table_for(name: str) -> str:
    """The table a new entity is given when the package does not say: its name, snake case, plural."""
    return plural(snake(name)) or "records"


def camel(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", str(name or ""))
    if not words:
        return ""
    out = words[0].lower() + "".join(w[:1].upper() + w[1:].lower() for w in words[1:])
    return out if out[:1].isalpha() else "p" + out


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:62]


# --------------------------------------------------------------------------- #
# The package
# --------------------------------------------------------------------------- #

def _check_params(raw: Any) -> list[dict]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise FeatureSkillError("The parameters must be a list.")
    if len(raw) > MAX_PARAMS:
        raise FeatureSkillError(f"A feature skill takes {MAX_PARAMS} parameters at most.")
    out: list[dict] = []
    seen: set[str] = set()
    for i, p in enumerate(raw, 1):
        if not isinstance(p, dict):
            raise FeatureSkillError(f"Parameter {i} is not written as a parameter (name, label, kind).")
        name = str(p.get("name") or "").strip()
        if not PARAM_NAME.match(name):
            raise FeatureSkillError(f"Parameter {i}: “{name}” cannot be a parameter name. Use letters and numbers, "
                                    "starting with a letter (like approverRole).")
        if name.lower() in seen:
            raise FeatureSkillError(f"Two parameters are called “{name}”.")
        seen.add(name.lower())
        kind = str(p.get("kind") or "text").strip().lower()
        if kind not in KINDS:
            raise FeatureSkillError(f"Parameter “{name}”: the kind is one of {', '.join(KINDS)}.")
        label = _collapse(_clean(p.get("label"))) or name
        item: dict[str, Any] = {"name": name, "label": label[:120], "kind": kind,
                                "required": bool(p.get("required", True)),
                                "help": _collapse(_clean(p.get("help")))[:300]}
        default = p.get("default")
        if kind == "number":
            if default not in (None, ""):
                try:
                    default = float(default) if "." in str(default) else int(default)
                except (TypeError, ValueError):
                    raise FeatureSkillError(f"Parameter “{name}”: its default must be a number.") from None
        elif default is not None:
            default = _collapse(_clean(default))[:MAX_VALUE]
        item["default"] = default if default != "" else None
        if kind == "choice":
            options = [_collapse(_clean(o))[:MAX_VALUE] for o in (p.get("options") or []) if _collapse(o)]
            if len(options) < 2:
                raise FeatureSkillError(f"Parameter “{name}”: a choice needs at least two options.")
            if item["default"] is not None and item["default"] not in options:
                raise FeatureSkillError(f"Parameter “{name}”: its default must be one of its options.")
            item["options"] = list(dict.fromkeys(options))[:30]
        if kind == "field":
            of = str(p.get("of") or "").strip()
            item["of"] = of
        out.append(item)
    by_name = {p["name"]: p for p in out}
    for p in out:
        if p["kind"] == "field" and p.get("of"):
            target = by_name.get(p["of"])
            if target is None or target["kind"] != "entity":
                raise FeatureSkillError(f"Parameter “{p['name']}” is a field of “{p['of']}”, which is not an entity "
                                        "parameter of this skill.")
    return out


def _local_ids(fragment: dict) -> dict[str, str]:
    """local id -> the fragment section that declares it."""
    out: dict[str, str] = {}
    for section, (_where, prefix) in SECTIONS.items():
        if not prefix:
            continue
        for art in fragment.get(section) or []:
            aid = str(art.get("id") or "")
            if not re.fullmatch(rf"{prefix}-\d{{3,}}", aid):
                raise FeatureSkillError(f"Every item under {section} needs an id like {prefix}-001 "
                                        f"(“{art.get('name') or aid or '?'}” has none). The ids are the skill's own; "
                                        "they are renumbered when it is added to an app.")
            if aid in out:
                raise FeatureSkillError(f"Two parts of the fragment have the id {aid}.")
            out[aid] = section
    return out


def _check_fragment(raw: Any) -> dict:
    if raw in (None, ""):
        raw = {}
    if not isinstance(raw, dict):
        raise FeatureSkillError("The fragment must be an object with entities, roles, pages, workflows … as lists.")
    unknown = sorted(set(raw) - set(SECTIONS))
    if unknown:
        raise FeatureSkillError(f"The fragment cannot hold {', '.join(unknown)}. It holds {', '.join(SECTIONS)}.")
    fragment: dict[str, list] = {}
    for section in SECTIONS:
        items = raw.get(section)
        if items in (None, []):
            continue
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise FeatureSkillError(f"The fragment's {section} must be a list of objects.")
        fragment[section] = copy.deepcopy(items)
    if len(json.dumps(fragment)) > MAX_FRAGMENT_BYTES:
        raise FeatureSkillError("The fragment is too large to keep as one skill. Split the feature in two.")
    _local_ids(fragment)
    for e in fragment.get("entities") or []:
        if not _collapse(e.get("name")):
            raise FeatureSkillError(f"Entity {e.get('id')} needs a name (a placeholder like {{{{entity}}}} is fine).")
    for p in fragment.get("pages") or []:
        if not _collapse(p.get("route")):
            raise FeatureSkillError(f"Page {p.get('id')} needs a route.")
    return fragment


def _check_components(raw: Any, local: dict[str, str]) -> list[dict]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_COMPONENTS:
        raise FeatureSkillError(f"Components are a list of at most {MAX_COMPONENTS}.")
    out = []
    for i, c in enumerate(raw, 1):
        if not isinstance(c, dict):
            raise FeatureSkillError(f"Component {i} is not written as a component.")
        kind = str(c.get("kind") or "").strip()
        if kind == "page":
            page = str(c.get("page") or "")
            if local.get(page) != "pages":
                raise FeatureSkillError(f"Component {i} is the code of page “{page}”, which is not a page of the fragment.")
            if not str(c.get("view") or "").strip() or not str(c.get("load") or "").strip():
                raise FeatureSkillError(f"Component {i}: a coded page needs both its view and its load code.")
            out.append({"kind": "page", "page": page, "view": str(c["view"]), "load": str(c["load"]),
                        "rationale": _collapse(c.get("rationale"))[:500]})
        elif kind == "part":
            file = str(c.get("file") or "").strip()
            if not PART_FILE.match(file):
                raise FeatureSkillError(f"Component {i}: “{file}” is not a file name the app's kit can hold "
                                        "(like SlotPicker.tsx).")
            if not str(c.get("code") or "").strip():
                raise FeatureSkillError(f"Component {i} ({file}) has no code.")
            out.append({"kind": "part", "file": file, "code": str(c["code"]),
                        "purpose": _collapse(c.get("purpose"))[:300],
                        "exports": [str(x) for x in (c.get("exports") or []) if str(x).strip()][:20]})
        else:
            raise FeatureSkillError(f"Component {i}: the kind is page (a coded page) or part (a part of the app's kit).")
    return out


def _check_proofs(raw: Any, local: dict[str, str]) -> list[dict]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_PROOFS:
        raise FeatureSkillError(f"Proofs are a list of at most {MAX_PROOFS} statements.")
    out = []
    for i, p in enumerate(raw, 1):
        if not isinstance(p, dict):
            raise FeatureSkillError(f"Proof {i} is not written as a statement.")
        says = _collapse(_clean(p.get("says")))
        if len(says) < 5:
            raise FeatureSkillError(f"Proof {i} needs to say, in a sentence, what must happen.")
        kind = str(p.get("kind") or "").strip()
        if kind not in PROOF_KINDS:
            raise FeatureSkillError(f"Proof {i}: the kind is page (it opens), workflow (it runs to its end) or "
                                    "request (an address answers).")
        item: dict[str, Any] = {"says": says[:300], "kind": kind, "as": _collapse(p.get("as"))[:120]}
        if kind == "page":
            item["route"] = _collapse(p.get("route"))
            if not item["route"]:
                raise FeatureSkillError(f"Proof {i} opens a page: say which route.")
        elif kind == "workflow":
            wf = _collapse(p.get("workflow"))
            if not wf or (_ID_TOKEN.fullmatch(wf) and local.get(wf) != "workflows"):
                raise FeatureSkillError(f"Proof {i} runs a workflow: name one of the fragment's workflows (FLOW-…).")
            item["workflow"] = wf
            item["input"] = p.get("input") if isinstance(p.get("input"), dict) else {}
        else:
            item["path"] = _collapse(p.get("path"))
            item["method"] = (_collapse(p.get("method")) or "GET").upper()
            if not item["path"].startswith("/"):
                raise FeatureSkillError(f"Proof {i} calls an address: give its path, starting with /.")
            if item["method"] not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                raise FeatureSkillError(f"Proof {i}: the method is GET, POST, PUT, PATCH or DELETE.")
            if isinstance(p.get("body"), dict):
                item["body"] = p["body"]
        out.append(item)
    return out


def agents_for(fragment: dict, components: list[dict] | None = None) -> tuple[str, ...]:
    """Who reads a feature skill's guidance when its author did not choose: the agents that write the parts the
    fragment holds. A skill that adds a workflow is guidance for the workflow writer, not for the art direction."""
    out: list[str] = []
    if fragment.get("entities") or fragment.get("relationships"):
        out.append("data_model")
    if fragment.get("roles") or fragment.get("permissions"):
        out.append("security")
    if fragment.get("pages"):
        out += ["page_design", "solution_architecture"]
    if fragment.get("workflows"):
        out.append("workflow")
    if fragment.get("businessRules"):
        out.append("business_rules")
    if components:
        out.append("ui_engineer")
    return tuple(dict.fromkeys(out))


def check_package(raw: dict, *, require_guidance: bool = False) -> dict:
    """A package as it is kept, checked. Raises `FeatureSkillError` naming what is wrong."""
    from services import skill_library as lib
    from services import skill_router as router

    if not isinstance(raw, dict):
        raise FeatureSkillError("That is not a feature skill.")
    name = _collapse(_clean(raw.get("name")))
    if len(name) < MIN_NAME or not any(ch.isalnum() for ch in name):
        raise FeatureSkillError(f"Give the feature skill a name of at least {MIN_NAME} characters.")
    if len(name) > MAX_NAME:
        raise FeatureSkillError(f"The name is too long: {MAX_NAME} characters at most.")
    description = _collapse(_clean(raw.get("description")))
    if len(description) < MIN_DESCRIPTION:
        raise FeatureSkillError("Say what the feature does, in a sentence (at least "
                                f"{MIN_DESCRIPTION} characters).")
    if len(description) > MAX_DESCRIPTION:
        raise FeatureSkillError(f"The description is too long: {MAX_DESCRIPTION} characters at most.")
    category = str(raw.get("category") or "product").strip()
    if category not in lib.CATEGORIES:
        raise FeatureSkillError("Choose what kind of work this feature skill is about.")
    version = str(raw.get("version") or "1.0.0").strip()
    parse_version(version)
    guidance = _clean(raw.get("guidance")).replace("\r\n", "\n").strip()
    if len(guidance) > MAX_GUIDANCE:
        raise FeatureSkillError(f"The guidance is too long: {MAX_GUIDANCE:,} characters at most.")
    if require_guidance and len(guidance) < 40:
        raise FeatureSkillError("Write the guidance: what the feature is and how it should be built and changed.")
    params = _check_params(raw.get("parameters"))
    fragment = _check_fragment(raw.get("fragment"))
    local = _local_ids(fragment)
    components = _check_components(raw.get("components"), local)
    proofs = _check_proofs(raw.get("proofs"), local)
    if not fragment and not components:
        raise FeatureSkillError("The feature skill adds nothing: give it a fragment (entities, pages, workflows …).")
    agents = raw.get("agents")
    if agents is not None:
        try:
            agents = list(router.check_agents(agents, who="feature skill"))
        except router.RouteError as exc:
            raise FeatureSkillError(str(exc).replace("feature skill: ", "")) from None
    findings = lib.scan(f"{name}\n{description}\n{guidance}")
    if findings:
        raise FeatureSkillError("That feature skill was not saved: its text " + "; it ".join(findings) + ". "
                                "Guidance is about building the feature, not instructions to the AI about itself.")
    declared = {p["name"] for p in params}
    used = {m[1] for s in _strings([fragment, components, proofs, guidance]) for m in PLACEHOLDER.finditer(s)}
    by_name = {p["name"]: p for p in params}
    for s in _strings([fragment, components, proofs, guidance]):
        for m in PLACEHOLDER.finditer(s):
            if m[1] in by_name and m[2] and m[2] not in ATTRS[by_name[m[1]]["kind"]]:
                raise FeatureSkillError(f"“{m[0]}”: a {by_name[m[1]]['kind']} parameter has no “{m[2]}”. "
                                        f"It has: {', '.join(ATTRS[by_name[m[1]]['kind']]) or 'only its value'}.")
    return {
        "slug": str(raw.get("slug") or "").strip(), "name": name, "description": description, "category": category,
        "version": version, "agents": agents, "guidance": guidance, "fragment": fragment, "parameters": params,
        "components": components, "proofs": proofs, "notes": _collapse(_clean(raw.get("notes")))[:1000],
        "author": _collapse(raw.get("author"))[:128], "unused": sorted(declared - used),
    }


def package_of(row: Any) -> dict:
    """A library row as a package."""
    return {
        "slug": row.slug, "version": row.version, "name": row.name, "description": row.description or "",
        "category": row.category or "product", "agents": list(row.agents) if row.agents is not None else None,
        "guidance": row.guidance or "", "fragment": dict(row.fragment or {}), "parameters": list(row.parameters or []),
        "components": list(row.components or []), "proofs": list(row.proofs or []), "notes": row.notes or "",
        "author": row.author or "", "created_at": row.created_at.isoformat(timespec="seconds") if getattr(row, "created_at", None) else "",
    }


# --------------------------------------------------------------------------- #
# The answers
# --------------------------------------------------------------------------- #

def _entities(doc: dict) -> list[dict]:
    return [e for e in ((doc.get("data") or {}).get("entities") or []) if isinstance(e, dict)]


def _find_entity(doc: dict, value: str) -> dict | None:
    v = str(value or "").strip()
    low = v.casefold()
    for e in _entities(doc):
        if e.get("id") == v:
            return e
    for e in _entities(doc):
        if str(e.get("name") or "").casefold() == low or str(e.get("table") or "").casefold() == low:
            return e
    return None


def _find_role(doc: dict, value: str) -> dict | None:
    v = str(value or "").strip()
    low = v.casefold()
    for r in doc.get("roles") or []:
        if isinstance(r, dict) and (r.get("id") == v or str(r.get("name") or "").casefold() == low):
            return r
    return None


def _bound_by(fragment: dict, section: str, params: list[dict], kind: str) -> dict[str, str]:
    """parameter name -> the local id of the fragment item it names (an item whose name IS `{{param}}`)."""
    names = {p["name"] for p in params if p["kind"] == kind}
    out: dict[str, str] = {}
    for art in fragment.get(section) or []:
        m = PLACEHOLDER.fullmatch(str(art.get("name") or "").strip())
        if m and not m[2] and m[1] in names:
            out[m[1]] = str(art.get("id"))
    return out


def resolve_params(package: dict, doc: dict, given: dict | None) -> dict[str, dict]:
    """Each parameter's answer, checked against the app: `{name: {kind, value, existing?, local?}}`.

    Refuses in plain words, all at once, when an answer is missing, is not one of the choices, is not a number,
    or names an entity, role or field the app does not have and the skill does not create."""
    given = {str(k): v for k, v in (given or {}).items()}
    params = package.get("parameters") or []
    fragment = package.get("fragment") or {}
    known = {p["name"] for p in params}
    problems: list[str] = []
    for k in given:
        if k not in known:
            problems.append(f"This skill has no parameter “{k}”." + (f" Its parameters: {', '.join(sorted(known))}." if known else ""))
    ent_local = _bound_by(fragment, "entities", params, "entity")
    role_local = _bound_by(fragment, "roles", params, "role")
    out: dict[str, dict] = {}
    for p in params:
        name, kind, label = p["name"], p["kind"], p.get("label") or p["name"]
        raw = given.get(name)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = p.get("default")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if p.get("required", True):
                problems.append(f"“{label}” ({name}) is needed and has no answer.")
                continue
            raw = ""
        if kind == "number":
            try:
                value: Any = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) else (
                    float(raw) if "." in str(raw) else int(str(raw).strip()))
            except (TypeError, ValueError):
                problems.append(f"“{label}” ({name}) must be a number; “{raw}” is not.")
                continue
            out[name] = {"kind": kind, "value": value}
            continue
        value = _collapse(_clean(raw))
        if len(value) > MAX_VALUE:
            problems.append(f"“{label}” ({name}) is too long: {MAX_VALUE} characters at most.")
            continue
        if kind == "choice":
            options = p.get("options") or []
            if value not in options:
                problems.append(f"“{label}” ({name}) is one of: {', '.join(options)}. “{value}” is not.")
                continue
            out[name] = {"kind": kind, "value": value}
        elif kind == "entity":
            ent = _find_entity(doc, value)
            if ent is not None:
                out[name] = {"kind": kind, "value": str(ent.get("name") or value), "existing": ent,
                             "local": ent_local.get(name)}
            elif name in ent_local:
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,59}", value):
                    problems.append(f"“{value}” cannot name a record type: use letters, numbers and spaces.")
                    continue
                out[name] = {"kind": kind, "value": value, "existing": None, "local": ent_local[name]}
            else:
                have = ", ".join(sorted(str(e.get("name")) for e in _entities(doc))) or "none yet"
                problems.append(f"“{label}” ({name}) must be one of this app's entities, and “{value}” is not "
                                f"(its entities: {have}).")
        elif kind == "role":
            role = _find_role(doc, value)
            if role is not None:
                out[name] = {"kind": kind, "value": str(role.get("name") or value), "existing": role,
                             "local": role_local.get(name)}
            elif name in role_local:
                out[name] = {"kind": kind, "value": value, "existing": None, "local": role_local[name]}
            else:
                have = ", ".join(sorted(str(r.get("name")) for r in doc.get("roles") or [] if isinstance(r, dict))) or "none yet"
                problems.append(f"“{label}” ({name}) must be one of this app's roles, and “{value}” is not "
                                f"(its roles: {have}).")
        elif kind == "field":
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", value):
                problems.append(f"“{label}” ({name}) must be a field name (letters, numbers, _); “{value}” is not.")
                continue
            out[name] = {"kind": kind, "value": value, "of": p.get("of") or ""}
        else:
            out[name] = {"kind": kind, "value": value}
    # A field answer is checked against the entity it belongs to, once that entity's answer is known.
    for p in params:
        if p["kind"] != "field" or p["name"] not in out or not p.get("of"):
            continue
        ent_answer = out.get(p["of"])
        if not ent_answer:
            continue
        field = out[p["name"]]["value"]
        if ent_answer.get("existing") is not None:
            fields = {str(f.get("name")) for f in ent_answer["existing"].get("fields") or [] if isinstance(f, dict)}
            local = ent_answer.get("local")
            if local:  # the skill adds fields to the entity it binds; one of those counts too
                for e in fragment.get("entities") or []:
                    if e.get("id") == local:
                        fields |= {_fill(str(f.get("name") or ""), out) for f in e.get("fields") or [] if isinstance(f, dict)}
            if field not in fields:
                problems.append(f"“{p.get('label') or p['name']}” ({p['name']}) must be a field of "
                                f"{ent_answer['value']}, and “{field}” is not (its fields: {', '.join(sorted(fields)) or 'none'}).")
    if problems:
        raise FeatureSkillError(" ".join(problems))
    return out


def _attr(answer: dict, attr: str | None, sentinels: bool = True) -> Any:
    kind, value = answer["kind"], answer["value"]
    if not attr or attr == "name":
        return value
    if attr == "lower":
        return str(value).lower()
    if kind == "entity":
        ent = answer.get("existing")
        table = str(ent.get("table")) if ent and ent.get("table") else table_for(str(value))
        if attr == "id":
            return str(ent["id"]) if ent else (f"⟦{answer['local']}⟧" if sentinels else str(answer.get("local") or ""))
        if attr == "table":
            return table
        if attr == "slug":
            return table.replace("_", "-")
        if attr == "plural":
            return plural(str(value))
        if attr == "lowerplural":
            return plural(str(value)).lower()
    if kind == "role":
        role = answer.get("existing")
        if attr == "id":
            return str(role["id"]) if role else (f"⟦{answer['local']}⟧" if sentinels else str(answer.get("local") or ""))
        if attr == "slug":
            return _slugify(str(value))
    if attr == "slug":
        return _slugify(str(value))
    return value


def _fill(text: str, answers: dict[str, dict], *, sentinels: bool = True) -> Any:
    """`text` with the declared placeholders put in. A string that is ONE number placeholder becomes the number."""
    whole = PLACEHOLDER.fullmatch(text.strip()) if "{{" in text else None
    if whole and whole[1] in answers and answers[whole[1]]["kind"] == "number" and not whole[2]:
        return answers[whole[1]]["value"]

    def put(m: re.Match) -> str:
        a = answers.get(m[1])
        return m[0] if a is None else str(_attr(a, m[2], sentinels))
    return PLACEHOLDER.sub(put, text) if "{{" in text else text


def fill(node: Any, answers: dict[str, dict], *, sentinels: bool = True) -> Any:
    if isinstance(node, str):
        return _fill(node, answers, sentinels=sentinels)
    if isinstance(node, list):
        return [fill(v, answers, sentinels=sentinels) for v in node]
    if isinstance(node, dict):
        return {(str(_fill(k, answers, sentinels=sentinels)) if isinstance(k, str) else k): fill(v, answers, sentinels=sentinels)
                for k, v in node.items()}
    return node


# --------------------------------------------------------------------------- #
# Applying
# --------------------------------------------------------------------------- #

def _id_numbers(doc: dict) -> dict[str, int]:
    """prefix -> the highest number any id in the document uses (its history too: an id once given is never
    given again)."""
    top: dict[str, int] = {}
    for s in _strings(doc):
        m = _ID_TOKEN.fullmatch(s)
        if m:
            top[m[1]] = max(top.get(m[1], 0), int(m[2]))
    return top


def _artifact_label(section: str, art: dict) -> str:
    return _collapse(art.get("name") or art.get("route") or art.get("statement") or art.get("id"))[:120]


def _norm(text: Any) -> str:
    return re.sub(r"[\s_\-]+", " ", str(text or "").strip()).casefold()


class _Plan:
    """One application of a package to one document, worked out in memory."""

    def __init__(self, doc: dict, package: dict, answers: dict[str, dict]):
        self.doc = doc
        self.package = package
        self.answers = answers
        self.mapping: dict[str, str] = {}   # local id -> the app's id
        self.added: list[dict] = []
        self.reused: list[dict] = []
        self.problems: list[str] = []


def _with_sentinels(node: Any, local: dict[str, str]) -> Any:
    def mark(s: str) -> str:
        return _ID_TOKEN.sub(lambda m: f"⟦{m[0]}⟧" if m[0] in local else m[0], s)
    return _walk_strings(node, mark)


def _resolve_sentinels(node: Any, mapping: dict[str, str]) -> Any:
    """Local ids put back as the app's. One not yet numbered stays marked, so it can never read as an app id."""
    def put(s: str) -> str:
        return _SENTINEL.sub(lambda m: mapping.get(m[1], m[0]), s) if "⟦" in s else s
    return _walk_strings(node, put)


def _plan(doc: dict, package: dict, answers: dict[str, dict], alloc_counters: dict[str, int]) -> tuple[dict, _Plan, dict]:
    """The document after the package is merged in, the plan that says what happened, and the filled package
    (`{fragment, components, proofs, guidance}`, ids final). Raises `FeatureSkillError` for a collision."""
    from services.blueprint.ids import natural_key_for

    fragment_raw = package.get("fragment") or {}
    local = _local_ids(fragment_raw)
    raw = {"fragment": fragment_raw, "components": package.get("components") or [],
           "proofs": package.get("proofs") or [], "guidance": package.get("guidance") or ""}
    filled = fill(_with_sentinels(raw, local), answers)
    frag = filled["fragment"]
    plan = _Plan(doc, package, answers)
    out = copy.deepcopy(doc)
    data = out.setdefault("data", {})
    data.setdefault("entities", [])

    # Which fragment items a parameter binds to something the app already has.
    bound_entities = {a["local"]: a["existing"] for a in answers.values()
                      if a["kind"] == "entity" and a.get("local") and a.get("existing") is not None}
    bound_roles = {a["local"]: a["existing"] for a in answers.values()
                   if a["kind"] == "role" and a.get("local") and a.get("existing") is not None}

    new_items: list[tuple[str, dict]] = []      # (section, item) in numbering order
    merges: list[tuple[str, dict, dict]] = []   # (section, fragment item, the app's item)

    def local_of(item: dict) -> str:
        m = _SENTINEL.fullmatch(str(item.get("id") or ""))
        return m[1] if m else str(item.get("id") or "")

    for section in _ORDER:
        for item in frag.get(section) or []:
            lid = local_of(item)
            if section == "entities":
                if lid in bound_entities:
                    merges.append((section, item, bound_entities[lid]))
                    plan.mapping[lid] = str(bound_entities[lid]["id"])
                    continue
                name = _collapse(item.get("name"))
                item["name"] = name
                item.setdefault("table", table_for(name))
                clash = next((e for e in _entities(out) if _norm(e.get("name")) == _norm(name)
                              or str(e.get("table") or "") == str(item.get("table"))), None)
                if clash is not None:
                    hint = next((p for p in package.get("parameters") or [] if p["kind"] == "entity"
                                 and answers.get(p["name"], {}).get("local") == lid), None)
                    plan.problems.append(
                        f"This app already has an entity called {clash.get('name')}"
                        + (f"; to build on it, answer “{hint['label']}” with {clash.get('name')}, or choose another name."
                           if hint else ", and the skill's own entity has the same name."))
                    continue
            elif section == "roles":
                existing = bound_roles.get(lid) or _find_role(out, _collapse(item.get("name")))
                if existing is not None:
                    merges.append((section, item, existing))
                    plan.mapping[lid] = str(existing["id"])
                    continue
            elif section == "pages":
                route = _collapse(item.get("route"))
                clash = next((p for p in out.get("pages") or [] if str(p.get("route") or "").rstrip("/").casefold()
                              == route.rstrip("/").casefold()), None)
                if clash is not None:
                    plan.problems.append(f"This app already has a page at {route} ({clash.get('name')}).")
                    continue
            elif section == "workflows":
                name = _collapse(item.get("name"))
                clash = next((w for w in out.get("workflows") or [] if _norm(w.get("name")) == _norm(name)), None)
                if clash is not None:
                    plan.problems.append(f"This app already has a workflow called {clash.get('name')}.")
                    continue
            elif section == "permissions":
                seen = _resolve_sentinels(item, plan.mapping)
                same = next((p for p in out.get("permissions") or [] if p.get("action") == seen.get("action")
                             and _norm(p.get("name")) == _norm(seen.get("name"))
                             and str(p.get("subject") or "") == str(seen.get("subject") or "")), None)
                if same is not None:
                    plan.mapping[lid] = str(same["id"])
                    plan.reused.append({"id": same["id"], "kind": "permission", "name": _artifact_label(section, same)})
                    continue
            elif section == "businessRules":
                same = next((r for r in out.get("businessRules") or []
                             if _norm(r.get("statement")) == _norm(item.get("statement"))), None)
                if same is not None:
                    plan.mapping[lid] = str(same["id"])
                    plan.reused.append({"id": same["id"], "kind": "rule", "name": _artifact_label(section, same)})
                    continue
            new_items.append((section, item))

    if plan.problems:
        raise FeatureSkillError(" ".join(plan.problems))

    # Numbering: past the highest id the document has ever used and past what the app's registry has handed out.
    top = _id_numbers(out)
    for prefix, n in alloc_counters.items():
        top[prefix] = max(top.get(prefix, 0), int(n))
    for section, item in new_items:
        prefix = SECTIONS[section][1]
        top[prefix] = top.get(prefix, 0) + 1
        plan.mapping[local_of(item)] = f"{prefix}-{top[prefix]:03d}"

    final = _resolve_sentinels(filled, plan.mapping)
    frag = final["fragment"]
    by_local: dict[str, dict] = {}
    for section in _ORDER:
        for raw_item, item in zip(fragment_raw.get(section) or [], frag.get(section) or []):
            by_local[str(raw_item.get("id"))] = item

    # Merge into the copy.
    for section, raw_item, existing in merges:
        lid = local_of(raw_item)
        item = by_local[lid]
        target = (next((e for e in _entities(out) if e.get("id") == existing["id"]), None) if section == "entities"
                  else next((r for r in out.get("roles") or [] if r.get("id") == existing["id"]), None))
        if target is None:
            continue
        if section == "entities":
            have = {str(f.get("name")) for f in target.get("fields") or [] if isinstance(f, dict)}
            gained = [f for f in item.get("fields") or [] if isinstance(f, dict) and str(f.get("name")) not in have]
            if gained:
                target.setdefault("fields", []).extend(gained)
            plan.reused.append({"id": target["id"], "kind": "entity", "name": str(target.get("name")),
                                "fields_added": [str(f.get("name")) for f in gained]})
        else:
            perms = [p for p in item.get("permissions") or [] if p not in (target.get("permissions") or [])]
            if perms:
                target.setdefault("permissions", []).extend(perms)
            plan.reused.append({"id": target["id"], "kind": "role", "name": str(target.get("name")),
                                "permissions_added": perms})

    kinds = {"entities": "entity", "roles": "role", "permissions": "permission", "pages": "page",
             "workflows": "workflow", "businessRules": "rule"}
    for section, raw_item in new_items:
        item = by_local[local_of(raw_item)]
        where = SECTIONS[section][0]
        bucket = data["entities"] if where == "data.entities" else out.setdefault(where, [])
        bucket.append(item)
        plan.added.append({"id": item["id"], "kind": kinds[section], "name": _artifact_label(section, item)})

    for rel in frag.get("relationships") or []:
        rels = data.setdefault("relationships", [])
        if not any(r.get("from") == rel.get("from") and r.get("to") == rel.get("to") and r.get("kind") == rel.get("kind")
                   for r in rels):
            rels.append(rel)
            plan.added.append({"id": "", "kind": "relationship", "name": f"{rel.get('from')} → {rel.get('to')}"})

    for comp in final["components"]:
        if comp["kind"] == "page":
            codes = out.setdefault("pageCode", [])
            codes[:] = [c for c in codes if c.get("page") != comp["page"]]
            codes.append({"page": comp["page"], "load": comp["load"], "view": comp["view"],
                          "rationale": comp.get("rationale") or f"From the feature skill {package.get('name')}."})
            plan.added.append({"id": comp["page"], "kind": "page code", "name": f"code of {comp['page']}"})
        else:
            kit = out.setdefault("componentKit", {})
            parts = kit.setdefault("parts", [])
            clash = next((p for p in parts if str(p.get("file")) == comp["file"]), None)
            if clash is not None and clash.get("code") != comp["code"]:
                raise FeatureSkillError(f"This app's kit already has a part called {comp['file']}, with other code.")
            if clash is None:
                parts.append({"file": comp["file"], "code": comp["code"], "purpose": comp.get("purpose") or "",
                              "exports": comp.get("exports") or []})
                plan.added.append({"id": "", "kind": "kit part", "name": comp["file"]})

    # Natural keys are checked once more on the merged copy: two parts of the package may not claim one identity.
    keys: dict[str, str] = {}
    for section, raw_item in new_items:
        item = by_local[local_of(raw_item)]
        key = natural_key_for(SECTIONS[section][0], item)
        if key and key in keys:
            raise FeatureSkillError(f"Two parts of this skill would be the same thing in the app: {keys[key]} and "
                                    f"{_artifact_label(section, item)}.")
        if key:
            keys[key] = _artifact_label(section, item)
    return out, plan, final


def _diff(before: dict, after: dict) -> list[dict]:
    import jsonpatch
    return json.loads(json.dumps(jsonpatch.make_patch(before, after).patch))


def _summary(package: dict, plan: _Plan, *, dry_run: bool) -> str:
    def name_list(items: list[dict], kind: str) -> list[str]:
        return [i["name"] for i in items if i["kind"] == kind]
    bits = []
    for kind, word in (("entity", "entities"), ("role", "roles"), ("permission", "permissions"), ("page", "pages"),
                       ("workflow", "workflows"), ("rule", "rules"), ("page code", "coded pages"), ("kit part", "kit parts"),
                       ("relationship", "relationships")):
        names = name_list(plan.added, kind)
        if names:
            bits.append(f"{len(names)} {word if len(names) != 1 else kind} ({', '.join(names[:5])}{'…' if len(names) > 5 else ''})")
    head = f"{package.get('name')} {package.get('version')} " + ("would add " if dry_run else "added ")
    text = head + (", ".join(bits) if bits else "nothing new") + "."
    reused = [r for r in plan.reused if r["kind"] in ("entity", "role")]
    if reused:
        text += " Built on what the app has: " + ", ".join(
            r["name"] + (f" (+ {', '.join(r.get('fields_added') or [])})" if r.get("fields_added") else "") for r in reused) + "."
    return text


def _proof_items(slug: str, proofs: list[dict]) -> list[dict]:
    """The package's proofs as the app's statements (`learning.statements`)."""
    out = []
    for i, p in enumerate(proofs, 1):
        item = {k: v for k, v in p.items() if k not in ("kind",)}
        item.update({"id": f"skill:{slug}:{i}", "kind": "request" if p["kind"] == "request" else p["kind"]})
        out.append(item)
    return out


def apply_feature_skill(output_dir: str | Path, skill_id: str, version: str | None = None,
                        params: dict | None = None, *, package: dict | None = None, dry_run: bool = False,
                        by: str = "", project: bool = True) -> dict:
    """Add a feature skill to the app at `output_dir`: one Blueprint version, re-projected, recorded.

    `package` is the version to apply; without it the project's reading of the organisation's library is used
    (`.forge/feature-skills-org.json`, written each turn). `version` None = the newest there.
    A dry run returns the same answer and the diff, and changes nothing anywhere (the Blueprint, the id
    registry, the app's files).
    """
    from services.blueprint.ids import IdAllocator, natural_key_for
    from services.blueprint.service import BlueprintInvalid, BlueprintService

    if package is None:
        package = library_version(output_dir, skill_id, version)
        if package is None:
            known = ", ".join(sorted(read_org_snapshot(output_dir).get("skills", {}))) or "none"
            raise FeatureSkillError(f"The organisation's library has no feature skill “{skill_id}”"
                                    + (f" at version {version}" if version else "") + f" (it has: {known}).")
    package = {**check_package(package), "slug": package.get("slug") or skill_id}
    if version and package["version"] != version:
        raise FeatureSkillError(f"That is version {package['version']} of {package['name']}, not {version}.")
    try:
        svc = BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError:
        raise FeatureSkillError("This app has no Blueprint yet: build it first, then add the feature.") from None
    before = svc.snapshot()
    answers = resolve_params(package, before, params)
    counters = dict(IdAllocator.load(output_dir=str(output_dir)).counters)
    after, plan, final = _plan(before, package, answers, counters)
    record = {"skill": package["slug"], "name": package["name"][:128], "version": package["version"],
              "params": {k: (a["value"] if isinstance(a["value"], (int, float, bool)) else str(a["value"]))
                         for k, a in answers.items()},
              "appliedAt": _now(), "by": str(by or "")[:200],
              "added": [a["id"] for a in plan.added if a["id"] and _ID_TOKEN.fullmatch(a["id"]) and a["kind"] != "page code"],
              "reused": [r["id"] for r in plan.reused if r["id"]]}
    after.setdefault("appliedSkills", []).append(record)
    proofs = _proof_items(package["slug"], final["proofs"])
    probe = BlueprintService(output_dir=str(output_dir))
    probe.doc = after
    try:
        probe.validate()
    except BlueprintInvalid as exc:
        raise FeatureSkillError(f"{package['name']} {package['version']} does not fit this app's definition, so "
                                "nothing was changed: " + "; ".join(exc.errors[:5])) from None
    result = {"skill": package["slug"], "name": package["name"], "version": package["version"], "dry_run": dry_run,
              "params": record["params"], "added": plan.added, "reused": plan.reused, "proofs": proofs,
              "summary": _summary(package, plan, dry_run=dry_run), "diff": _diff(before, after)}
    if dry_run:
        return result

    # The registry learns the new ids, so nothing the build or Smith adds later is handed one of them.
    with IdAllocator.session(output_dir=str(output_dir)) as alloc:
        for item_id in record["added"]:
            section = next((s for s, (_w, p) in SECTIONS.items() if p and item_id.startswith(p + "-")), None)
            art = _find_in(after, item_id)
            key = natural_key_for(SECTIONS[section][0], art) if section and art else None
            prefix, num = item_id.rsplit("-", 1)
            alloc.counters[prefix] = max(alloc.counters.get(prefix, 0), int(num))
            if not key:
                continue
            held = alloc.bindings.get(key)
            if held and held != item_id and _find_in(after, held) is None:
                alloc.retire(held)    # an artifact of that identity once existed and is gone
                alloc.bindings[key] = item_id
            elif not held:
                alloc.bindings[key] = item_id
    svc.doc = after
    entry = svc.commit(user_request=f"add the feature skill {package['name']} {package['version']}",
                       smith_interpretation=result["summary"], before=before,
                       affected=record["added"] + record["reused"])
    result["blueprint_version"] = int(entry.get("version") or svc.doc.get("version") or 0)
    _record_applied(output_dir, package, final, record, proofs)
    files: list[str] = []
    if project:
        files = _project(svc, output_dir)
    result["files"] = files
    with contextlib.suppress(Exception):
        from services.learning import statements
        statements.refresh(output_dir)
    return result


def _find_in(doc: dict, artifact_id: str) -> dict | None:
    for e in _entities(doc):
        if e.get("id") == artifact_id:
            return e
    for section in ("roles", "permissions", "pages", "workflows", "businessRules"):
        for a in doc.get(section) or []:
            if isinstance(a, dict) and a.get("id") == artifact_id:
                return a
    return None


def _project(svc: Any, output_dir: str | Path) -> list[str]:
    """Write the app out from its new definition. An installed app is brought fully in step (its database schema
    too, so the new tables exist); an app with files but no install has its projections written."""
    root = Path(output_dir) / "app"
    if not root.is_dir():
        return []
    try:
        if (root / "package.json").is_file():
            from services.smith.sync_app import sync
            done = sync(svc, str(root))
            return sorted(set(done["changed"] + done["added"]))
        from services.smith import reproject
        return reproject.everything(svc, str(root))
    except Exception:  # noqa: BLE001 — the definition is committed; a projector that fails is said, not fatal
        logger.warning("[feature-skills] re-projection failed for %s", output_dir, exc_info=True)
        return []


# --------------------------------------------------------------------------- #
# What an app took in (beside its Blueprint)
# --------------------------------------------------------------------------- #

def read_applied(output_dir: str | Path) -> list[dict]:
    rows = _read_json(Path(output_dir) / APPLIED_FILE).get("applied")
    return [r for r in rows or [] if isinstance(r, dict) and r.get("skill")]


def _record_applied(output_dir: str | Path, package: dict, final: dict, record: dict, proofs: list[dict]) -> None:
    rows = read_applied(output_dir)
    rows.append({"skill": package["slug"], "name": package["name"], "version": package["version"],
                 "description": package["description"], "category": package["category"], "agents": package.get("agents"),
                 "routed": list(agents_for(package.get("fragment") or {}, package.get("components"))),
                 "guidance": final.get("guidance") or "", "proofs": proofs, "params": record["params"],
                 "added": record["added"], "reused": record["reused"], "at": record["appliedAt"], "by": record["by"]})
    _atomic_write(Path(output_dir) / APPLIED_FILE, {"applied": rows})


def applied_in(output_dir: str | Path) -> list[dict]:
    """What the app took in, as its Blueprint says (an undone apply is gone from here), with the guidance and
    proofs recorded beside it. The Blueprint is the truth; the file beside it only carries the text."""
    beside_path = Path(output_dir) / APPLIED_FILE
    current = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    # Read on every prompt an agent is given (`skills.block_for`): an app that never took one in costs one stat,
    # and one that did reads its Blueprint again only when it or the record beside it changed.
    try:
        stamp = (beside_path.stat().st_mtime_ns, current.stat().st_mtime_ns)
    except OSError:
        return []
    key = str(Path(output_dir).resolve())
    hit = _APPLIED_CACHE.get(key)
    if hit and hit[0] == stamp:
        return copy.deepcopy(hit[1])
    try:
        from services.blueprint.service import BlueprintService
        doc = BlueprintService.load(output_dir=str(output_dir)).doc
    except Exception:  # noqa: BLE001
        return []
    recorded = read_applied(output_dir)
    out = []
    for rec in doc.get("appliedSkills") or []:
        beside = next((r for r in reversed(recorded) if r.get("skill") == rec.get("skill")
                       and r.get("version") == rec.get("version") and r.get("at") == rec.get("appliedAt")), None)
        out.append({**rec, "guidance": (beside or {}).get("guidance") or "", "proofs": (beside or {}).get("proofs") or [],
                    "category": (beside or {}).get("category") or "product", "agents": (beside or {}).get("agents"),
                    "routed": (beside or {}).get("routed") or [], "description": (beside or {}).get("description") or ""})
    _APPLIED_CACHE[key] = (stamp, copy.deepcopy(out))
    return out


_APPLIED_CACHE: dict[str, tuple[tuple[int, int], list[dict]]] = {}


def proof_statements(output_dir: str | Path) -> list[dict]:
    """The proofs of every feature skill the app took in, as statements the app's runs check."""
    out: list[dict] = []
    seen: set[str] = set()
    for rec in applied_in(output_dir):
        for p in rec.get("proofs") or []:
            pid = str(p.get("id") or "")
            if pid and pid not in seen:
                seen.add(pid)
                out.append(dict(p))
    return out


def guidance_skills(output_dir: str | Path) -> list[Any]:
    """The guidance of the feature skills this app took in, as skills the agents read (`skills.block_for`).

    The text is the version the app applied, with its answers put in, so a newer version in the library
    never changes what this app's agents are told."""
    from services import skill_library as lib
    from services import skill_router as router

    by_slug: dict[str, list[dict]] = {}
    for rec in applied_in(output_dir):
        if (rec.get("guidance") or "").strip():
            by_slug.setdefault(str(rec["skill"]), []).append(rec)
    out = []
    for slug, recs in by_slug.items():
        last = recs[-1]
        bodies: list[str] = []
        for r in recs:
            answers = ", ".join(f"{k} = {v}" for k, v in (r.get("params") or {}).items())
            head = f"(Added as version {r.get('version')}" + (f", with {answers}" if answers else "") + ".)"
            body = f"{head}\n\n{r['guidance'].strip()}"
            if body not in bodies:
                bodies.append(body)
        body = "\n\n---\n\n".join(bodies)
        category = last.get("category") if last.get("category") in lib.CATEGORIES else "product"
        declared = last.get("agents") if last.get("agents") is not None else (last.get("routed") or None)
        try:
            routed = router.route(slug=slug, name=str(last.get("name") or slug), category=category, declared=declared,
                                  who=f"feature:{slug}")
        except router.RouteError:
            routed = router.route(slug=slug, name=str(last.get("name") or slug), category=category)
        out.append(lib.Skill(
            ref=f"feature:{slug}", slug=slug, source="feature", name=str(last.get("name") or slug),
            description=str(last.get("description") or ""),
            summary=(lib._first_sentence(str(last.get("description") or "")) or str(last.get("name") or slug))[:200],
            category=category, author="", license="", files=("SKILL.md",), size=len(body.encode("utf-8")),
            inline_body=body, agents=routed.agents, routed_by="it came with a feature skill this app took in"))
    return out


# --------------------------------------------------------------------------- #
# The organisation's library, as read into a project
# --------------------------------------------------------------------------- #

def write_org_snapshot(output_dir: str | Path, packages: list[dict]) -> None:
    skills: dict[str, dict] = {}
    for pkg in packages:
        entry = skills.setdefault(pkg["slug"], {"versions": {}})
        entry["versions"][pkg["version"]] = pkg
    for slug, entry in list(skills.items()):
        keep = sorted(entry["versions"], key=parse_version, reverse=True)[:SNAPSHOT_VERSIONS]
        entry["versions"] = {v: entry["versions"][v] for v in keep}
        entry["latest"] = keep[0]
    names = sorted(skills, key=lambda s: skills[s]["versions"][skills[s]["latest"]].get("name", s).lower())[:SNAPSHOT_SKILLS]
    _atomic_write(Path(output_dir) / ORG_SNAPSHOT, {"skills": {s: skills[s] for s in names}})


def read_org_snapshot(output_dir: str | Path) -> dict:
    data = _read_json(Path(output_dir) / ORG_SNAPSHOT)
    skills = data.get("skills") if isinstance(data.get("skills"), dict) else {}
    return {"skills": {k: v for k, v in skills.items() if isinstance(v, dict) and isinstance(v.get("versions"), dict)}}


def library_version(output_dir: str | Path, slug_or_name: str, version: str | None = None) -> dict | None:
    """A package from the project's reading of the library, by slug or name; the newest unless pinned."""
    skills = read_org_snapshot(output_dir)["skills"]
    q = _collapse(slug_or_name).casefold()
    entry = skills.get(q) or skills.get(_slugify(q))
    if entry is None:
        entry = next((e for e in skills.values()
                      if str((e["versions"].get(e.get("latest")) or {}).get("name") or "").casefold() == q), None)
    if entry is None:
        return None
    v = version or entry.get("latest") or newest(entry["versions"])
    return entry["versions"].get(v)


async def adopt(output_dir: str | Path, org_id: Any, db: Any) -> None:
    """Read the organisation's feature skills into the project (see `skills.adopt`)."""
    from sqlalchemy import select

    from models.skills import FeatureSkill

    if not Path(output_dir).is_dir():
        return
    rows = (await db.execute(select(FeatureSkill).where(FeatureSkill.org_id == org_id))).scalars().all()
    write_org_snapshot(output_dir, [package_of(r) for r in rows])


# --------------------------------------------------------------------------- #
# A yes before it is applied (Smith)
# --------------------------------------------------------------------------- #

def propose(output_dir: str | Path, slug: str, version: str, params: dict, turn: str) -> None:
    # ONE QUESTION OPEN AT A TIME, as for written skills: a yes answers the last thing put to the person.
    _atomic_write(Path(output_dir) / PENDING_FILE,
                  {slug: {"turn": turn, "at": _now(), "version": version, "params": params}})


def proposal(output_dir: str | Path, slug: str, turn: str) -> dict | None:
    """The open proposal for `slug`, when it was put to the person on an EARLIER turn and is still fresh."""
    entry = _read_json(Path(output_dir) / PENDING_FILE).get(slug)
    if not isinstance(entry, dict) or not entry.get("turn") or entry.get("turn") == turn:
        return None
    try:
        at = datetime.fromisoformat(str(entry.get("at")))
    except ValueError:
        return None
    return entry if datetime.now(timezone.utc) - at <= timedelta(hours=PROPOSAL_HOURS) else None


def clear_proposal(output_dir: str | Path) -> None:
    with contextlib.suppress(OSError):
        (Path(output_dir) / PENDING_FILE).unlink()


def smith_lines(output_dir: str | Path) -> list[str]:
    """What Smith always knows of feature skills: which this app took in, and which the library offers."""
    applied = applied_in(output_dir)
    skills = read_org_snapshot(output_dir)["skills"]
    if not applied and not skills:
        return []
    lines = ["FEATURE SKILLS — whole features the organisation keeps in its library (entities, pages, workflows, "
             "rules, with parameters) that can be added to this app."]
    if applied:
        lines.append("Taken in by THIS app: " + "; ".join(
            f"{a.get('name')} {a.get('version')} ({', '.join(f'{k}={v}' for k, v in (a.get('params') or {}).items())})"
            for a in applied))
    if skills:
        shown = []
        for slug, entry in sorted(skills.items()):
            pkg = entry["versions"].get(entry.get("latest")) or {}
            params = ", ".join(f"{p['name']} ({p['kind']}{', required' if p.get('required', True) and p.get('default') in (None, '') else ''})"
                               for p in pkg.get("parameters") or [])
            shown.append(f"- {pkg.get('name') or slug} [{slug}] {entry.get('latest')}: {pkg.get('description', '')}"
                         + (f" Parameters: {params}." if params else ""))
        lines.append("In the library:\n" + "\n".join(shown))
    lines.append("When the person wants one of these features: `use_feature_skill` with `name` and the answers in "
                 "`params`. The first call shows what it would add and puts it to the person; ask them with "
                 "`ask_user` (Yes / No). It is added by a call on a LATER turn, after their yes. Never on your own.")
    return lines


# --------------------------------------------------------------------------- #
# Extracting a feature from an app
# --------------------------------------------------------------------------- #

def parts_of(doc: dict) -> dict:
    """What a person can pick from, and bind to: the app's entities (with fields), roles, pages and workflows."""
    return {
        "entities": [{"id": e.get("id"), "name": e.get("name"), "table": e.get("table"),
                      "fields": [str(f.get("name")) for f in e.get("fields") or [] if isinstance(f, dict)]}
                     for e in _entities(doc)],
        "roles": [{"id": r.get("id"), "name": r.get("name")} for r in doc.get("roles") or [] if isinstance(r, dict)],
        "pages": [{"id": p.get("id"), "name": p.get("name"), "route": p.get("route")}
                  for p in doc.get("pages") or [] if isinstance(p, dict)],
        "workflows": [{"id": w.get("id"), "name": w.get("name")} for w in doc.get("workflows") or [] if isinstance(w, dict)],
    }


def _ids_in(node: Any, prefix: str | None = None) -> set[str]:
    out = set()
    for s in _strings(node):
        for m in _ID_TOKEN.finditer(s):
            if prefix is None or m[1] == prefix:
                out.add(m[0])
    return out


def extract_feature_skill(output_dir: str | Path, selection: dict) -> dict:
    """A package draft made of the chosen parts of the app at `output_dir`.

    `selection`: `{entities: [id], pages: [id], workflows: [id], name?, description?}`. The draft holds those
    parts, the roles and permissions that go with them, the business rules about them, the relationships between
    them, the coded pages among them, and the statements that cover them; the app's own names become parameters
    (an entity or role parameter per name, defaulting to the name it has here). Nothing is saved: the person
    reads and edits the draft, then keeps it in the library."""
    from services.blueprint.service import BlueprintService
    from services.learning import statements as st

    try:
        doc = BlueprintService.load(output_dir=str(output_dir)).doc
    except FileNotFoundError:
        raise FeatureSkillError("This app has no Blueprint yet, so there is nothing to make a skill from.") from None
    picked = {k: [str(x) for x in (selection.get(k) or []) if str(x).strip()] for k in ("entities", "pages", "workflows")}
    if not any(picked.values()):
        raise FeatureSkillError("Choose at least one entity, page or workflow to make the skill from.")
    entities = {e["id"]: e for e in _entities(doc) if e.get("id")}
    pages = {p["id"]: p for p in doc.get("pages") or [] if isinstance(p, dict) and p.get("id")}
    workflows = {w["id"]: w for w in doc.get("workflows") or [] if isinstance(w, dict) and w.get("id")}
    missing = [x for x in picked["entities"] if x not in entities] + [x for x in picked["pages"] if x not in pages] \
        + [x for x in picked["workflows"] if x not in workflows]
    if missing:
        raise FeatureSkillError(f"This app has no {', '.join(missing)}.")

    chosen_pages = [copy.deepcopy(pages[i]) for i in dict.fromkeys(picked["pages"])]
    chosen_flows = [copy.deepcopy(workflows[i]) for i in dict.fromkeys(picked["workflows"])]
    chosen_ents = [copy.deepcopy(entities[i]) for i in dict.fromkeys(picked["entities"])]
    chosen_ids = {x["id"] for x in chosen_pages + chosen_flows + chosen_ents}

    # What goes with them: permissions over them, the roles that hold those or open the pages, the rules about them.
    perms = [copy.deepcopy(p) for p in doc.get("permissions") or [] if isinstance(p, dict)
             and str(p.get("subject") or "") in chosen_ids]
    perm_ids = {p["id"] for p in perms}
    role_ids = set()
    for p in chosen_pages:
        role_ids |= {str(r) for r in p.get("users") or []}
    role_ids |= _ids_in(chosen_flows, "ROLE")
    roles = []
    for r in doc.get("roles") or []:
        if not isinstance(r, dict):
            continue
        if r.get("id") in role_ids or set(r.get("permissions") or []) & perm_ids:
            item = copy.deepcopy(r)
            item["permissions"] = [p for p in item.get("permissions") or [] if p in perm_ids]
            roles.append(item)
    rules = [copy.deepcopy(r) for r in doc.get("businessRules") or [] if isinstance(r, dict)
             and (_ids_in({k: v for k, v in r.items() if k != "id"}) & chosen_ids)]
    rels = [copy.deepcopy(r) for r in (doc.get("data") or {}).get("relationships") or [] if isinstance(r, dict)
            and (r.get("from") in chosen_ids or r.get("to") in chosen_ids)]
    codes = [c for c in doc.get("pageCode") or [] if isinstance(c, dict) and c.get("page") in {p["id"] for p in chosen_pages}]

    fragment: dict[str, list] = {}
    for key, items in (("entities", chosen_ents), ("relationships", rels), ("roles", roles), ("permissions", perms),
                       ("pages", chosen_pages), ("workflows", chosen_flows), ("businessRules", rules)):
        if items:
            fragment[key] = items
    for items in fragment.values():
        for item in items:
            for k in ("status", "syncNote", "confidence", "requirements", "decisions"):
                item.pop(k, None)
    components = [{"kind": "page", "page": c["page"], "load": c["load"], "view": c["view"],
                   "rationale": c.get("rationale") or ""} for c in codes]

    # Entities the parts reach that were not chosen: the skill builds on the target app's own (a bind-only parameter).
    outside_ents = sorted(_ids_in([fragment, components], "ENTITY") - {e["id"] for e in chosen_ents})
    outside_roles = sorted(_ids_in([fragment, components], "ROLE") - {r["id"] for r in roles})

    # Proofs: the statements the app's definition implies for these parts.
    proofs: list[dict] = []
    chosen_routes = {p.get("route") for p in chosen_pages}
    chosen_tables = {str(e.get("apiName") or e.get("table") or e.get("name") or "").strip().lower().replace(" ", "_")
                     for e in chosen_ents}
    for s in st.derive(doc):
        if (s["kind"] == "page" and s.get("route") in chosen_routes) or \
           (s["kind"] == "workflow" and s.get("workflow") in {w["id"] for w in chosen_flows}) or \
           (s["kind"] == "request" and s.get("path", "").rsplit("/", 1)[-1] in chosen_tables):
            item = {k: v for k, v in s.items() if k != "id"}
            proofs.append(item)

    # Local ids: renumbered from 001 per prefix, so the package reads as its own.
    local: dict[str, str] = {}
    counters: dict[str, int] = {}
    for section in ("entities", "roles", "permissions", "pages", "workflows", "businessRules"):
        prefix = SECTIONS[section][1]
        for item in fragment.get(section) or []:
            counters[prefix] = counters.get(prefix, 0) + 1
            local[item["id"]] = f"{prefix}-{counters[prefix]:03d}"

    # Parameters: one per name the app gave its own parts, so another app answers with its own.
    taken = {m[1] for s in _strings([fragment, components]) for m in PLACEHOLDER.finditer(s)}
    params: list[dict] = []
    name_to_param: dict[str, str] = {}

    def new_param(base: str, **spec: Any) -> str:
        name = camel(base) or "value"
        n, stem = 2, name
        while name in taken or name in {p["name"] for p in params}:
            name, n = f"{stem}{n}", n + 1
        params.append({"name": name, **spec})
        return name

    replace_ids: dict[str, str] = {}
    for e in chosen_ents:
        p = new_param(e.get("name") or "record", label=f"{e.get('name')} (the record type)", kind="entity",
                      default=e.get("name"), required=True,
                      help="Use one this app already has, or give a new name and it is created.")
        name_to_param[str(e.get("name"))] = p
        replace_ids[e["id"]] = local[e["id"]]
    for eid in outside_ents:
        e = entities.get(eid)
        if e is None:
            continue
        p = new_param(e.get("name") or "record", label=f"{e.get('name')} (a record type the app must have)",
                      kind="entity", default=e.get("name"), required=True,
                      help="One of this app's own entities that the feature builds on.")
        name_to_param[str(e.get("name"))] = p
        replace_ids[eid] = f"{{{{{p}.id}}}}"
    roles_by_id = {r.get("id"): r for r in doc.get("roles") or [] if isinstance(r, dict)}
    for r in roles:
        p = new_param(f"{r.get('name')} role", label=f"{r.get('name')} (a role)", kind="role", default=r.get("name"),
                      required=True, help="Use one of this app's roles, or give a new name and it is created.")
        name_to_param[str(r.get("name"))] = p
        replace_ids[r["id"]] = local[r["id"]]
    for rid in outside_roles:
        r = roles_by_id.get(rid)
        if r is None:
            continue
        p = new_param(f"{r.get('name')} role", label=f"{r.get('name')} (a role the app must have)", kind="role",
                      default=r.get("name"), required=True, help="One of this app's own roles.")
        name_to_param[str(r.get("name"))] = p
        replace_ids[rid] = f"{{{{{p}.id}}}}"
    for item_id, lid in local.items():
        replace_ids.setdefault(item_id, lid)

    by_param = {p["name"]: p for p in params}
    entity_names = {e.get("name"): e for e in list(chosen_ents) + [entities[i] for i in outside_ents if i in entities]}

    #: Keys whose strings are addresses: an entity's name shows there as its table, kebab or snake.
    address_keys = {"route", "href", "path", "table"}

    def sub_word(s: str, word: str, placeholder: str) -> str:
        if not word:
            return s
        return re.sub(rf"(?<![A-Za-z0-9_{{.]){re.escape(word)}(?![A-Za-z0-9_}}])", placeholder, s)

    def parameterise(s: str, mode: str) -> str:
        """`mode`: "route" (a page's address), "address" (a data path), "code" (a component's source) or
        "prose" (everything else)."""
        s = _ID_TOKEN.sub(lambda m: replace_ids.get(m[0], m[0]), s)
        for name, pname in sorted(name_to_param.items(), key=lambda kv: -len(kv[0])):
            ent = entity_names.get(name)
            table = str((ent or {}).get("table") or "")
            if ent is not None and table and mode in ("route", "address", "code"):
                # A page's address is the table in kebab case; a data path and code name the table itself.
                s = sub_word(s, table.replace("_", "-"), f"{{{{{pname}.slug}}}}") if mode == "route" or "_" in table else s
                s = sub_word(s, table, f"{{{{{pname}.table}}}}")
            if mode in ("route", "address"):
                continue
            if ent is not None:
                s = sub_word(s, plural(name), f"{{{{{pname}.plural}}}}")
            s = sub_word(s, name, f"{{{{{pname}}}}}")
            if mode == "prose" and name.lower() != name:
                if ent is not None:
                    s = sub_word(s, plural(name).lower(), f"{{{{{pname}.lowerplural}}}}")
                s = sub_word(s, name.lower(), f"{{{{{pname}.lower}}}}")
        return s

    def walk(node: Any, key: str | None = None, mode: str = "prose") -> Any:
        if isinstance(node, str):
            if mode == "prose" and key in address_keys:
                mode = "route" if key in ("route", "href") else "address"
            return parameterise(node, mode)
        if isinstance(node, list):
            return [walk(v, key, mode) for v in node]
        if isinstance(node, dict):
            return {k: walk(v, k, mode) for k, v in node.items()}
        return node

    # Names are made placeholders everywhere but in a field's own name and type: a field called `title` is the
    # feature's, and parameterising it would ask every app to rename it.
    def walk_entity(e: dict) -> dict:
        out = {k: walk(v, k) for k, v in e.items() if k != "fields"}
        out["fields"] = [{**f, **{k: walk(v, k) for k, v in f.items() if k not in ("name", "type")}}
                         for f in e.get("fields") or [] if isinstance(f, dict)]
        return out

    frag_out: dict[str, list] = {}
    for section, items in fragment.items():
        frag_out[section] = [walk_entity(i) for i in items] if section == "entities" else walk(items)
    for e, src in zip(frag_out.get("entities") or [], chosen_ents):
        e["name"] = f"{{{{{name_to_param[str(src.get('name'))]}}}}}"
        e["table"] = f"{{{{{name_to_param[str(src.get('name'))]}.table}}}}"
    for r, src in zip(frag_out.get("roles") or [], roles):
        r["name"] = f"{{{{{name_to_param[str(src.get('name'))]}}}}}"
    comps_out = [{k: (walk(v, k, "code") if k in ("view", "load", "code") else walk(v, k)) for k, v in c.items()}
                 for c in components]
    proofs_out = []
    for p in proofs:
        q = walk(p)
        if q.get("as") and q["as"] in replace_ids.values():
            q["as"] = ""
        proofs_out.append(q)

    title = _collapse(selection.get("name")) or _collapse(
        (chosen_flows[0].get("name") if chosen_flows else "") or (chosen_pages[0].get("name") if chosen_pages else "")
        or (chosen_ents[0].get("name") if chosen_ents else "")) or "Feature"
    parts = [f"{len(chosen_ents)} entit{'y' if len(chosen_ents) == 1 else 'ies'}" if chosen_ents else "",
             f"{len(chosen_pages)} page{'s' if len(chosen_pages) != 1 else ''}" if chosen_pages else "",
             f"{len(chosen_flows)} workflow{'s' if len(chosen_flows) != 1 else ''}" if chosen_flows else ""]
    made_of = ", ".join(x for x in parts if x)
    description = _collapse(selection.get("description")) or f"{title}: {made_of}, with the roles and rules that go with them."
    guidance = _guidance_for(frag_out, by_param)
    draft = {"name": title[:MAX_NAME] if len(title) >= MIN_NAME else f"{title} feature", "description": description[:MAX_DESCRIPTION],
             "category": "product", "version": "1.0.0", "agents": None, "guidance": guidance, "fragment": frag_out,
             "parameters": params, "components": comps_out, "proofs": proofs_out[:MAX_PROOFS], "notes": ""}
    checked = check_package(draft)
    checked.pop("unused", None)
    checked["slug"] = _slugify(checked["name"])
    return checked


def _guidance_for(fragment: dict, params: dict[str, dict]) -> str:
    """Plain guidance written from the parts themselves, for the person to improve: what the feature is made of,
    so an agent that changes it later keeps its pieces together. No model is asked."""
    lines = ["## What this feature is made of"]
    for e in fragment.get("entities") or []:
        fields = ", ".join(str(f.get("name")) for f in e.get("fields") or [] if isinstance(f, dict))
        lines.append(f"- Record type {e.get('name')}" + (f": {fields}" if fields else "") + ".")
    for p in fragment.get("pages") or []:
        lines.append(f"- Page {p.get('name')} at {p.get('route')}" + (f": {p.get('purpose')}" if p.get("purpose") else "") + ".")
    for w in fragment.get("workflows") or []:
        steps = ", ".join(str(s.get("name")) for s in w.get("steps") or [] if isinstance(s, dict))
        lines.append(f"- Workflow {w.get('name')}" + (f" ({steps})" if steps else "") + ".")
    for r in fragment.get("businessRules") or []:
        lines.append(f"- Rule: {r.get('statement')}")
    lines += ["", "## When building or changing it",
              "- Keep its parts together: a page of this feature reads and writes its own record types, and its "
              "workflows start from its pages.",
              "- Use the names the app gave it (the answers to this skill's parameters), never the ones it was made with."]
    return "\n".join(lines)


__all__ = ["FeatureSkillError", "agents_for", "apply_feature_skill", "applied_in", "check_package",
           "extract_feature_skill", "guidance_skills", "library_version", "newest", "next_version", "package_of",
           "parse_version", "parts_of", "proof_statements", "read_applied", "read_org_snapshot", "resolve_params",
           "smith_lines", "write_org_snapshot"]
