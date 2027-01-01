"""Who signs in, and what they must have done first — read off the Blueprint.

Tool Share (036farqu) had every piece and none of the connections: a template
signup that created a login and nothing else, a public "Create Profile" page
that created a Member belonging to nobody, a KYC form whose `memberId` no
login could fill, and "KYC approval required for listing and borrowing"
written as prose that nothing enforced. The build never knew which entity was
the person behind a login, so it could not connect them.

Everything here is derived, never authored:

* THE ACCOUNT ENTITY — the one entity marked `account: true`. Each row IS a
  login: its id is the login's id, so `$user.id` names the person's row in
  every workflow and every foreign key. Signup creates it with the login.
* THE AUTH PAGES — `/login` and `/signup`, as pages of pattern `auth`, so the
  UI engineer writes them like any other page and the editor lists them.
* PREREQUISITES — a business rule of kind `prerequisite` gates workflows; the
  workflow projection puts the check at the front of each (`guard`), and a
  new account is sent to the page where it is done.
"""
from __future__ import annotations

import time

import json
import re
from pathlib import Path
from typing import Any

from services.blueprint.geo_types import LOCATION_TYPES

#: The two auth pages every application with a sign-in has.
AUTH_PAGES: tuple[dict[str, str], ...] = (
    {"auth": "login", "route": "/login", "name": "Sign in",
     "purpose": "Let a person with an account sign in and continue where they left off."},
    {"auth": "signup", "route": "/signup", "name": "Create account",
     "purpose": "Let a new person create their account — their login and, where the application "
                "keeps one, their own record — and start using the application."},
)

#: Columns signup never asks a person for: the platform fills them.
_SYSTEM = {"id", "createdAt", "updatedAt", "created_at", "updated_at", "deletedAt"}
#: Field types a person types into a signup form.
_KIND = {
    "string": "text", "text": "textarea", "email": "email", "phone": "tel", "tel": "tel",
    "url": "url", "integer": "number", "number": "number", "decimal": "number", "float": "number",
    "boolean": "checkbox", "date": "date", "enum": "select",
}


def _live(rows: Any) -> list[dict]:
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("status") != "DEPRECATED"]


def account_entity(doc: dict) -> dict | None:
    """The entity each login IS, or None."""
    return next((e for e in _live((doc.get("data") or {}).get("entities")) if e.get("account")), None)


def login_record(doc: dict) -> dict | None:
    """The record type a signed-in person's row is read from: the account
    entity, else the one that extends the platform's `users` table. Refund And
    Chargeback's `User` carried no account flag and was still the session's row."""
    from services.blueprint.projection import to_snake
    return account_entity(doc) or next(
        (e for e in _live((doc.get("data") or {}).get("entities"))
         if str(e.get("table") or to_snake(str(e.get("name") or ""))) == "users"), None)


#: Field types that hold several values (a list of ids), not one.
_MANY_TYPES = frozenset({"json", "jsonb", "array", "list", "string[]", "text[]", "uuid[]"})


def scope_reach(doc: dict) -> list[dict]:
    """The login's own fields that decide which records a person reaches, each
    with the table its values point into: `[{column, table, many}]`.

    Read off the ownership rules, nothing else. A rule scoped by workspace with
    an `actorColumn` on the login says: a person reaches a row when the row's
    `column` is in (or equals) their `actorColumn`. Its values are therefore
    rows of the table `column` points at. Sample people and the test logins are
    given those, so each role sees sample records when the app is tried —
    Refund And Chargeback's role logins held no properties, saw no cases, and
    twelve screens went untried (pah7lhfz, 2026-10-21)."""
    from services.blueprint.projection import _link_target, to_snake
    login = login_record(doc)
    if login is None:
        return []
    login_fields = {str(f.get("name")): f for f in login.get("fields") or [] if isinstance(f, dict)}
    ents = [e for e in _live((doc.get("data") or {}).get("entities")) if isinstance(e, dict)]
    by_id = {str(e.get("id")): e for e in ents}
    out: list[dict] = []
    seen: set[str] = set()
    for rule in ((doc.get("security") or {}).get("ownershipRules") or []):
        if not isinstance(rule, dict) or str(rule.get("scope") or "") != "workspace" or rule.get("kind") == "attribution":
            continue
        actor = str(rule.get("actorColumn") or "")
        if actor not in login_fields or actor in seen:
            continue
        name = re.sub(r"[^a-z0-9]", "", str(rule.get("entity") or "").lower())
        ent = next((e for e in ents if name in {re.sub(r"[^a-z0-9]", "", str(e.get(k) or "").lower()) + x
                                                for k in ("name", "table") for x in ("", "s", "es")}
                    or str(e.get("id")) == str(rule.get("entity"))), None)
        field = next((f for f in (ent or {}).get("fields") or [] if f.get("name") == rule.get("column")), None)
        if field is None:
            continue
        target = str(field.get("references") or _link_target(doc, ent, field) or "")
        parent = by_id.get(target)
        if parent is None:
            continue
        seen.add(actor)
        out.append({"column": actor,
                    "table": str(parent.get("table") or to_snake(str(parent.get("name") or ""))),
                    "many": str(login_fields[actor].get("type") or "").lower() in _MANY_TYPES})
    return out


def signup_roles(doc: dict) -> list[str]:
    """Every role a self-registering person may choose, by name: the declared
    `security.signupRoles`, else the one `signup_role`. A role named at signup
    that is not here is refused — anyone could post "DITANS Operations" and
    hold it (2026-10-31)."""
    roles = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    declared = [roles[str(rid)] for rid in ((doc.get("security") or {}).get("signupRoles") or [])
                if str(rid) in roles]
    if declared:
        return list(dict.fromkeys(declared))
    one = signup_role(doc)
    return [one] if one else []


def account_keepers(doc: dict) -> list[str] | None:
    """The roles that keep other people's accounts, by name: the declared
    `security.accountKeepers`, with any role a person may take at signup left
    out. None when the Blueprint does not say — the app then reads the roles an
    ownership rule on accounts exempts."""
    declared = (doc.get("security") or {}).get("accountKeepers")
    if declared is None:
        return None
    roles = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    open_ = set(signup_roles(doc))
    return list(dict.fromkeys(roles[str(rid)] for rid in declared if str(rid) in roles and roles[str(rid)] not in open_))


def keepers_refused(doc: dict) -> list[str]:
    """Why `security.accountKeepers` cannot stand, in words: a keeper a person
    could become by signing up, or a role the application does not have."""
    declared = (doc.get("security") or {}).get("accountKeepers") or []
    roles = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    open_ = set(signup_roles(doc))
    said: list[str] = []
    for rid in declared:
        name = roles.get(str(rid))
        if name is None:
            said.append(f"security.accountKeepers names {rid}, which is not one of the application's roles.")
        elif name in open_:
            said.append(f"security.accountKeepers names {name}, a role anyone can take at signup: "
                        "anyone could then change other people's accounts. Name a role that is only given.")
    return said


def account_roles(doc: dict) -> list[str] | None:
    """The roles, by name, whose login is a row of the account entity:
    `security.accountRoles`, else None — every role has one. A declared list
    that names no live role is the same as none declared."""
    roles = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    declared = [roles[str(rid)] for rid in ((doc.get("security") or {}).get("accountRoles") or [])
                if str(rid) in roles]
    return list(dict.fromkeys(declared)) or None


def signup_role(doc: dict) -> str | None:
    """The role a self-registered person gets: `security.signupRole`, else the
    application's only role, else — with the administrator's role set aside —
    the one role left. F&B had Admin and Customer and no `signupRole`: a
    person who signed up held no role at all, landed on the public home and
    saw none of the Customer's menu (2026-10-02). Two or more roles besides
    the administrator's stay undecided: that is a choice, not a default."""
    roles = _live(doc.get("roles"))
    rid = str(((doc.get("security") or {}).get("signupRole")) or "")
    if rid:
        hit = next((r for r in roles if str(r.get("id")) == rid), None)
        if hit and hit.get("name"):
            return str(hit["name"])
    if len(roles) == 1 and roles[0].get("name"):
        return str(roles[0].get("name"))
    admin = admin_role(doc)
    others = [r for r in roles if r.get("name") and str(r.get("name")) != admin]
    if not admin or len(others) != 1:
        return None
    # ONLY WHEN THE DEFINITION SAYS WHICH IS THE ADMINISTRATOR: a page
    # restricted to that role which the other cannot open. Two roles nothing
    # tells apart (a Member and a Moderator with the same screens) are a
    # choice, and `admin_role`'s tie-break must not make it.
    admin_id = next((str(r.get("id")) for r in roles if str(r.get("name")) == admin), "")
    other_id = str(others[0].get("id"))
    marked = any(str(p.get("access") or "") == "role_restricted"
                 and admin_id in [str(u) for u in p.get("users") or []]
                 and other_id not in [str(u) for u in p.get("users") or []]
                 for p in _live(doc.get("pages")))
    return str(others[0].get("name")) if marked else None


def demo_email(role: str) -> str:
    """The demo login the seed makes for a role — `seedRoleLogins` in
    templates/runtime/seed.ts derives it the same way.

    NEVER THE ADMINISTRATOR'S ADDRESS. A role named "Admin" that is not the
    built-in administrator's came out as admin@example.com — the seeded
    admin's own address — so it got no login of its own and the test-logins
    table listed one account under two roles (wz7a99ir, 2026-10-04)."""
    import re as _re

    from services.smith.accounts import SEEDED_ADMIN
    local = _re.sub(r"[^a-z0-9]+", ".", role.lower()).strip(".") or "user"
    email = f"{local}@example.com"
    return f"{local}.role@example.com" if email == SEEDED_ADMIN else email


def demo_logins(doc: dict) -> list[tuple[str, str]]:
    """(email, role) for every way into a freshly seeded application: the
    administrator first, then one demo person per other role."""
    from services.smith.accounts import SEEDED_ADMIN
    admin = admin_role(doc)
    out = [(SEEDED_ADMIN, admin or "Admin")]
    for r in _live(doc.get("roles")):
        name = str(r.get("name") or "")
        if name and name != admin:
            out.append((demo_email(name), name))
    return out


def admin_role(doc: dict) -> str | None:
    """The role the built-in admin account holds: the one that opens the
    back office — the pages the Blueprint restricts to named roles
    (`access: role_restricted`), then the pages no other role opens, then all
    it opens. The admin was seeded with the sign-up role, so 0l133sp2's
    admin@example.com was a Member, and the verification queue and every
    notification to "Admin" were somebody else's."""
    roles = _live(doc.get("roles"))
    if not roles:
        return None
    # THE ROLE PEOPLE GIVE THEMSELVES IS NOT THE BACK OFFICE'S. Anyone who
    # signs up holds it, so it is never the administrator's while another
    # role exists. F&B's admin pages named no role and the customer pages
    # named Customer; the ranking below then made admin@example.com a
    # Customer, and the admin never saw an admin menu (wz7a99ir, 2026-10-04).
    # EVERY ROLE PEOPLE MAY CHOOSE AT SIGNUP, not only the default one: DITANS
    # lets anyone sign up as a Candidate, an Organisation Admin (an employer's
    # own admin) or an Agency User. The ranking made admin@example.com an
    # Organisation Admin, which the DITANS staff pages refuse, so the built-in
    # admin could not approve an organisation (2026-12-18). Read from the
    # declaration itself: `signup_role` asks this function.
    sec = doc.get("security") or {}
    signup = {str(sec.get("signupRole") or "")} | {str(x) for x in (sec.get("signupRoles") or [])}
    signup.discard("")
    if signup and len(roles) > 1:
        others = [r for r in roles if str(r.get("id")) not in signup and str(r.get("name")) not in signup]
        roles = others or roles
    pages = [p for p in _live(doc.get("pages")) if str(p.get("pattern") or "") != "auth"]

    def opens(rid: str) -> list[dict]:
        return [p for p in pages if not p.get("users") or rid in [str(u) for u in p.get("users")]]

    # WHERE PEOPLE CHOOSE AMONG SEVERAL SIGN-UP ROLES, THEY ARE THE PLATFORM'S
    # CUSTOMERS, and the back office is what none of them reaches. With the
    # sign-up roles set aside, DITANS ranked Recruiter first: an employer's
    # staff, whose pages its Organisation Admin opens too. The pages only the
    # platform's own people open count first.
    # ONE SIGN-UP ROLE MAY BE THE OPERATOR ITSELF. FitTrackr's gym owner signs
    # up and runs the gym; the pages it does not open are the Member's own
    # portal, and counting those first made a gym's customer the built-in
    # admin (qpqhdugb, 2026-12-18). There the ranking stays as it was.
    signup_ids = {str(r.get("id")) for r in _live(doc.get("roles"))
                  if str(r.get("id")) in signup or str(r.get("name")) in signup}
    if len(signup_ids) < 2:
        signup_ids = set()

    def beyond_signup(page: dict) -> bool:
        users = [str(u) for u in page.get("users") or []]
        return bool(signup_ids) and bool(users) and not (set(users) & signup_ids)

    def rank(role: dict) -> tuple[int, int, int, int]:
        rid = str(role.get("id"))
        mine = opens(rid)
        restricted = sum(1 for p in mine if str(p.get("access") or "") == "role_restricted")
        back_office = sum(1 for p in mine if str(p.get("access") or "") == "role_restricted" and beyond_signup(p))
        only = sum(1 for p in mine if [str(u) for u in p.get("users") or []] == [rid])
        return back_office, restricted, only, len(mine)

    # A ROLE CALLED ADMIN IS THE BACK OFFICE. The ranking tied Vendor (four
    # restricted pages) with Admin (four restricted pages) and took the first,
    # so the seeded administrator was a Vendor and the role named Admin had
    # no login at all (rwt6ef5p, 2026-10-11).
    named = [r for r in roles if str(r.get("name") or "").strip().lower() in ("admin", "administrator")]
    if named:
        return str(named[0].get("name"))
    best = max(roles, key=rank)
    return str(best.get("name")) if best.get("name") else None


def _humanise(name: str) -> str:
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).replace("_", " ").split()
    return " ".join(words).capitalize() if words else name


def _written_by_workflows(doc: dict, entity_id: str) -> dict[str, dict]:
    """`{field: {"decided": values a process writes, "typed": bool}}`.

    A field a process DECIDES is the application's, not a question at signup:
    0l133sp2 asked a new neighbour for their "Kyc status" and "Kyc verified
    at" — the two things the verification workflow decides — beside "Password
    hash", which is the login's.

    A field a workflow writes FROM AN INPUT (`{{displayName}}`) is still the
    person's: "Update Member Profile" saves the display name they typed, and
    reading that as "the system decides it" took the name and the bio off the
    signup form.
    """
    out: dict[str, dict] = {}
    for wf in doc.get("workflows") or []:
        if not isinstance(wf, dict) or wf.get("status") == "DEPRECATED":
            continue
        for step in wf.get("steps") or []:
            if not isinstance(step, dict):
                continue
            config = step.get("config") or {}
            if str(config.get("actionType") or "") not in ("db_update", "db_insert"):
                continue
            if str(step.get("entity") or config.get("entity") or "") != entity_id:
                continue
            for field, value in (config.get("values") or {}).items():
                written = out.setdefault(str(field), {"decided": set(), "typed": False})
                if isinstance(value, str) and "{{" in value:
                    # Only a bare input (`{{displayName}}`) is the person's own
                    # value passed through. A formula (`{{totalRides + 1}}`) or a
                    # step's output (`{{find_driver.totalRides}}`) is worked out by
                    # the process: the person did not type it.
                    inner = value.strip()[2:-2].strip() if value.strip().startswith("{{") and value.strip().endswith("}}") else ""
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner):
                        written["typed"] = True
                    else:
                        written["decided"].add(value)
                elif isinstance(value, str) and value.startswith("$"):
                    written["decided"].add(value)    # $now, $user.id — the runtime's
                elif isinstance(value, str) and value:
                    written["decided"].add(value)    # a state the process names
                elif isinstance(value, (bool, int, float)):
                    # A number or a flag the process sets — "onboardingCompleted:
                    # true", "budgetStartDate: 1" — is as decided as a state name.
                    written["decided"].add(str(value))
    return out


def role_field(doc: dict) -> str | None:
    """The account record's own copy of the person's role: a choice whose
    values are the application's roles. The login carries the role, and a
    self-registering person gets the signup role — so the form never asks
    for it. CARES's sign-up form offered every role, from Front Desk Agent to
    Administrator, and a new account's staff record said Front Office Manager
    while its login was a Front Desk Agent (kkb5mzo3, Test, 2026-11-23)."""
    ent = account_entity(doc)
    if ent is None:
        return None
    names = {str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    for f in ent.get("fields") or []:
        values = [str(v) for v in (f or {}).get("enumValues") or []]
        shared = set(values) & names
        if len(shared) >= 2 and len(shared) >= 0.8 * len(values):
            return str(f.get("name") or "") or None
    return None


#: Fields the PLATFORM keeps about a person, never the person: how others rate
#: them, how many things they have done, when they were last seen, and what a
#: reviewer wrote about them. Asked at signup, a new driver could award
#: themselves five stars and a thousand rides.
_PLATFORM_COMPUTED = re.compile(
    r"^(rating|averageRating|avgRating|score|reputation|totalRides|totalOrders|totalEarnings|totalTrips|"
    r"completedRides|lastActiveAt|lastSeenAt|lastLoginAt|onlineSince)$"
    r"|^(verification|admin|internal|review|moderation|approval)\w*Notes?$", re.I)


def _system_owned(written: dict[str, dict], name: str) -> bool:
    """A field only ever written by a process, never from what someone typed —
    or one the platform keeps about the person (see `_PLATFORM_COMPUTED`)."""
    if _PLATFORM_COMPUTED.search(name):
        return True
    entry = written.get(name)
    return bool(entry) and not entry["typed"] and bool(entry["decided"])


def account_initial(doc: dict) -> dict[str, Any]:
    """What the application fills in for the fields it does not ask about.

    A required field the person never types still has to hold something. For
    a state a workflow moves through, the record starts in the state no
    workflow writes — `unverified`, when the workflows only ever set pending,
    verified and rejected — else the first value the field allows.
    """
    ent = account_entity(doc)
    if ent is None:
        return {}
    written = _written_by_workflows(doc, str(ent.get("id") or ""))
    out: dict[str, Any] = {}
    role_name, signup = role_field(doc), signup_role(doc)
    for f in ent.get("fields") or []:
        name = str((f or {}).get("name") or "")
        if not name or name in _SYSTEM or f.get("primaryKey"):
            continue
        if name == role_name and signup:
            out[name] = signup      # the record says the role the login is given
            continue
        if not f.get("required"):
            continue
        if not _system_owned(written, name) and not _is_credential(name):
            continue          # the person is asked for it, so they supply it
        values = [str(v) for v in f.get("enumValues") or []]
        if values:
            decided = written.get(name, {}).get("decided") or set()
            unwritten = [v for v in values if v not in decided]
            # When every value is written by some process (online AND offline),
            # a new record starts in the one that means "not yet": offline,
            # pending, new. Taking the first listed made every new driver
            # start ONLINE before anyone had approved them.
            at_rest = [v for v in values if re.match(r"^(offline|off_?duty|inactive|unavailable|pending|new|draft|unverified|closed|idle)", v, re.I)]
            out[name] = unwritten[0] if unwritten else (at_rest[0] if at_rest else values[0])
        elif _is_credential(name):
            # An older Blueprint put a credential on the account entity (new
            # ones are refused). The column is NOT NULL and the person must
            # never be asked for it, so the row carries a value nobody can
            # sign in with — the login itself lives in the platform's table.
            out[name] = UNUSABLE_CREDENTIAL
        else:
            # A REQUIRED FIELD A PROCESS OWNS STARTS EMPTY, OF ITS KIND. Not
            # asked for (the process sets it) and not given here, the column
            # was NOT NULL and the signup route refused every new account as
            # missing it. The value is the kind's nothing: the process fills it.
            out[name] = _empty_of(str(f.get("type") or "string").lower())
    return out


def _empty_of(ftype: str) -> Any:
    """The starting value of a field a process will fill: the kind's nothing."""
    if ftype in ("integer", "number", "decimal", "float"):
        return 0
    if ftype == "boolean":
        return False
    if ftype in ("date", "timestamp", "datetime"):
        return time.strftime("%Y-%m-%d", time.gmtime())
    return ""


def server_written(app_root: str | Path | None, entity_name: str | None) -> set[str]:
    """The account entity's fields only the server writes, as the app lists
    them in `src/lib/server-written.ts` (`SERVER_WRITTEN`, per table, names
    matched loosely as the runtime matches them: Candidate, candidate,
    candidates). Empty when the app lists none or has no file."""
    if not app_root or not entity_name:
        return set()
    path = Path(app_root) / "src" / "lib" / "server-written.ts"
    try:
        text = path.read_text("utf-8")
    except OSError:
        return set()
    start = text.find("SERVER_WRITTEN")
    if start < 0:
        return set()
    open_at = text.find("{", text.find("=", start))
    depth, end = 0, -1
    for i in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            end = i
            break
    body = text[open_at:end] if open_at >= 0 and end > 0 else ""
    canon = lambda n: re.sub(r"[^a-z0-9]", "", str(n).lower())  # noqa: E731
    base = canon(entity_name)
    asked = {base, base + "s", base.removesuffix("s")}
    out: set[str] = set()
    for table, cols in re.findall(r"""["']?([A-Za-z_][\w]*)["']?\s*:\s*\[([^\]]*)\]""", body):
        if canon(table) in asked or canon(table).removesuffix("s") in asked:
            out.update(a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', cols))
    return out


def account_fields(doc: dict, server_only: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """What signup asks for the person's own record: the account entity's
    fields a person types — not system columns, not references to other
    records (those are made later), not files or vectors, and never a field
    only the server writes (`server_only`, from the app's server-written.ts)."""
    ent = account_entity(doc)
    if ent is None:
        return []
    # WHAT A PERSON TYPES, AND NOTHING ELSE. Their login holds their password,
    # and a field a workflow sets is that process's to set — asked at signup
    # they read as nonsense ("Password hash", "Kyc status", "Kyc verified
    # at"), and answering them would let a new account claim it was already
    # verified. New apps cannot declare a credential on the account entity at
    # all; this is what keeps one off the form when an older Blueprint has it.
    written = _written_by_workflows(doc, str(ent.get("id") or ""))
    out = []
    # THE ROLE IS THE LOGIN'S: a person never picks their own (role_field).
    role_name = role_field(doc) if signup_role(doc) else None
    for f in ent.get("fields") or []:
        name = str(f.get("name") or "")
        ftype = str(f.get("type") or "string").lower()
        if not name or name in _SYSTEM or f.get("primaryKey") or f.get("references") or name == role_name:
            continue
        if _is_credential(name) or _system_owned(written, name):
            continue
        # WHAT ONLY THE SERVER WRITES IS NEVER ASKED. A phone code's secret,
        # its attempts and the time the number was proved are written by the
        # code route and its process; listed here, a sign-up could set them
        # (DITANS, 2026-12-01: a re-projection would have offered seven).
        if name in server_only or name.removesuffix("_encrypted") in server_only:
            continue
        if ftype in ("vector", "image", "file", "json", "jsonb", "uuid") or "[]" in ftype \
                or ftype in LOCATION_TYPES:
            continue
        kind = "email" if "email" in name.lower() and ftype == "string" else _KIND.get(ftype, "text")
        if kind == "text" and re.search(r"phone|mobile|tel$", name, re.I):
            kind = "tel"
        # A STRING THAT ALLOWS ONLY ITS VALUES IS A CHOICE. DITANS's Candidate
        # `plan` (Free, Premium, Pro) was a text box, and the seed, finding no
        # values, gave each demo login "Default Candidate (demo)" as its plan
        # (wzml1sa6, 2026-12-02).
        if kind in ("text", "textarea") and f.get("enumValues"):
            kind = "select"
        spec: dict[str, Any] = {"name": name, "label": _humanise(name), "kind": kind,
                                "required": bool(f.get("required"))}
        if kind == "select":
            spec["options"] = [{"label": _humanise(str(v)), "value": str(v)} for v in f.get("enumValues") or []]
        out.append(spec)
    # What is required first, as a person fills a form top to bottom.
    return sorted(out, key=lambda s: not s["required"])


#: Written into a credential column an older Blueprint declared on the account
#: entity, so the row inserts and nobody can authenticate with it.
UNUSABLE_CREDENTIAL = "@unusable"


def _is_credential(name: str) -> bool:
    from services.blueprint.projection import _is_credential_field

    return _is_credential_field(name)


def prerequisites(doc: dict) -> list[dict]:
    return [r for r in _live(doc.get("businessRules")) if r.get("kind") == "prerequisite"]


def _route_of(doc: dict, page_id: str | None) -> str | None:
    page = next((p for p in _live(doc.get("pages")) if str(p.get("id")) == str(page_id or "")), None)
    route = str((page or {}).get("route") or "")
    return route if route and "[" not in route else None


def landing_by_role(doc: dict) -> dict[str, str]:
    """Where each kind of user lands, by the role's NAME (what the session
    carries): the Blueprint's `navigation.initialRoute`, whose keys may name a
    role or give its id. F&B's said `{"ROLE-001": "/admin/categories"}`; only
    names were matched, the map came out empty, and an administrator who
    signed in landed on the customers' menu (2026-10-01). `default`,
    `authenticated` and any key that is no role are not a person's landing."""
    roles = [r for r in doc.get("roles") or [] if isinstance(r, dict) and r.get("name")]
    by_key = {str(r.get("name")).strip().lower(): str(r.get("name")) for r in roles}
    by_key.update({str(r.get("id")).strip().lower(): str(r.get("name")) for r in roles if r.get("id")})
    declared = (doc.get("navigation") or {}).get("initialRoute")
    out: dict[str, str] = {}
    for key, route in (declared.items() if isinstance(declared, dict) else ()):
        name = by_key.get(str(key).strip().lower())
        if name and isinstance(route, str) and route.startswith("/") and "[" not in route:
            out[name] = route
    # A ROLE THE NAVIGATION NAMES NO LANDING FOR ARRIVES AT ITS OWN DOOR: the
    # page its author marked `entry` among the pages only that audience may
    # open. The navigation is authored before any page exists, so it could not
    # name one; ToroCommerce's never did, its landing map was empty, and the
    # administrator signed in to the shop front every time — while
    # /admin/products said `entry: true` (forge-v3, 2026-10-07).
    from services.blueprint.projection import restricted_roles
    for page in _live(doc.get("pages")):
        route = str(page.get("route") or "")
        if not page.get("entry") or str(page.get("access") or "") != "role_restricted" \
                or not route.startswith("/") or "[" in route:
            continue
        for name in restricted_roles(doc, page):
            out.setdefault(str(name), route)
    return out


def roles_without_a_door(doc: dict) -> list[str]:
    """Roles that have pages only they may open and nowhere to land: no
    navigation landing and no `entry` page among their own. Such a role signs
    in to whatever the default is — another audience's screens."""
    from services.blueprint.projection import restricted_roles
    landed = landing_by_role(doc)
    own: dict[str, list[str]] = {}
    for page in _live(doc.get("pages")):
        if str(page.get("access") or "") == "role_restricted":
            for name in restricted_roles(doc, page):
                own.setdefault(str(name), []).append(str(page.get("route") or page.get("id")))
    return sorted(name for name in own if name not in landed)


def home_route(doc: dict) -> str:
    init = (doc.get("navigation") or {}).get("initialRoute") or {}
    if isinstance(init, dict):
        return str(init.get("authenticated") or init.get("default") or "/")
    return str(init or "/")


def after_signup_route(doc: dict) -> str:
    """Where a new account goes first: the page that satisfies the first
    prerequisite, else home."""
    for rule in prerequisites(doc):
        route = _route_of(doc, rule.get("page"))
        if route:
            return route
    return home_route(doc)


# ---------------------------------------------------------------------------
# The auth pages
# ---------------------------------------------------------------------------

def has_sign_in(doc: dict) -> bool:
    sec = doc.get("security") if isinstance(doc.get("security"), dict) else {}
    si = sec.get("signIn") if isinstance(sec.get("signIn"), dict) else {}
    if si.get("magicLink") or si.get("sso"):
        return True
    if str(sec.get("authentication") or "email_password") == "none":
        return False
    return not _nothing_to_open(doc)


def _nothing_to_open(doc: dict) -> bool:
    """A sign-in would open nothing: every page is public, nobody has a role, and no entity is an account. The plan still says
    `email_password` (the default Smith writes), so the application got a login gate, an Account tab and no way to create an account
    (FocusFlow, a no-accounts brief, 2026-10-22). Such an application has no sign-in."""
    sec = doc.get("security") if isinstance(doc.get("security"), dict) else {}
    pages = [p for p in _live(doc.get("pages")) if not is_auth_page(p)]
    return (bool(pages) and all(str(p.get("access") or "authenticated") == "public" for p in pages)
            and not _live(doc.get("roles")) and not sec.get("rbac") and not sec.get("protectedRoutes")
            and account_entity(doc) is None)


def passwords_on(doc: dict) -> bool:
    """People hold passwords here: the default; off when `signIn.password` is
    false (a magic link or an identity provider is the only way in)."""
    sec = doc.get("security") if isinstance(doc.get("security"), dict) else {}
    si = sec.get("signIn") if isinstance(sec.get("signIn"), dict) else {}
    return si.get("password") is not False


def auth_page_bodies(doc: dict) -> list[dict]:
    """The `/login` and `/signup` page contracts an application with sign-in
    has and does not have yet. No `/signup` where nobody holds a password:
    a person arrives by link or through their organisation's provider."""
    if not has_sign_in(doc):
        return []
    have = {str(p.get("route")) for p in _live(doc.get("pages"))}
    return [{"name": a["name"], "route": a["route"], "purpose": a["purpose"], "pattern": "auth",
             "auth": a["auth"], "access": "public"}
            for a in AUTH_PAGES if a["route"] not in have and (a["auth"] != "signup" or passwords_on(doc))]


def is_auth_page(page: dict) -> bool:
    return str(page.get("pattern") or "") == "auth"


# ---------------------------------------------------------------------------
# Projection: what signup reads
# ---------------------------------------------------------------------------

def project_account(doc: dict, app_root: str | Path) -> dict[str, Any]:
    """`src/lib/account.ts` (safe on the client) and `src/lib/account-table.ts`
    (server-only: the account entity's table, for signup to write its row)."""
    from services.blueprint.projection import _module_name, _var_name

    root = Path(app_root) / "src" / "lib"
    root.mkdir(parents=True, exist_ok=True)
    ent = account_entity(doc)
    header = ("// Generated from the Living Blueprint (services/blueprint/account_model.py).\n"
              "// Edit the Blueprint, not this file.\n\n")
    from services.blueprint.projection import is_location_field
    location = next((f.get("name") for f in (ent or {}).get("fields") or [] if is_location_field(f)), None)
    # The app's own list of what only the server writes travels with the data
    # route; an app without one gets the platform's empty list, which the
    # sign-up record writer (account-row.ts) imports.
    sw_dst = root / "server-written.ts"
    sw_src = Path(__file__).resolve().parents[2] / "templates" / "runtime" / "server-written.ts"
    if not sw_dst.exists() and sw_src.exists():
        sw_dst.write_text(sw_src.read_text("utf-8"), "utf-8")
    server_only = server_written(app_root, (ent or {}).get("name"))
    account = ("null" if ent is None else json.dumps({
        "entity": ent.get("name"), "fields": account_fields(doc, server_only), "labelField": ent.get("labelField"),
        "locationField": location}, indent=2))
    (root / "account.ts").write_text(
        header
        + "export interface AccountField {\n  name: string;\n  label: string;\n"
          '  kind: "text" | "textarea" | "email" | "tel" | "url" | "number" | "date" | "select" | "checkbox";\n'
          "  required: boolean;\n  options?: { label: string; value: string }[];\n}\n\n"
        + f"export const ACCOUNT: null | {{ entity: string; fields: AccountField[]; labelField: string | null; locationField: string | null }} = {account};\n\n"
        + "/** What the app writes on a new account for the fields it does not ask about. */\n"
        + f"export const ACCOUNT_INITIAL: Record<string, unknown> = {json.dumps(account_initial(doc), indent=2)};\n\n"
        + f"export const SIGNUP_ROLE: string | null = {json.dumps(signup_role(doc))};\n\n"
        + "/** Every role a person may give themselves at signup; any other is refused. */\n"
        + f"export const SIGNUP_ROLES: string[] = {json.dumps(signup_roles(doc))};\n\n"
        + "/** The roles that keep other people's accounts; null — the roles the ownership rule on accounts exempts. */\n"
        + f"export const ACCOUNT_KEEPERS: string[] | null = {json.dumps(account_keepers(doc))};\n\n"
        + "/** The roles whose login is a row of the account entity; null — every role. */\n"
        + f"export const ACCOUNT_ROLES: string[] | null = {json.dumps(account_roles(doc))};\n\n"
        + "/** The role the built-in admin account holds: the one that reaches the most of the app. */\n"
        + f"export const ADMIN_ROLE: string | null = {json.dumps(admin_role(doc))};\n\n"
        + "/** Every role of the application, by name: the seed signs a demo person into each. */\n"
        + f"export const ROLES: string[] = {json.dumps([str(r.get('name')) for r in _live(doc.get('roles')) if r.get('name')])};\n\n"
        + "/** The login's fields that decide which records a person reaches, and the table their values\n"
          " *  point into: the seed gives the test logins the sample rows there. */\n"
        + f"export const SCOPE_REACH: {{ column: string; table: string; many: boolean }}[] = {json.dumps(scope_reach(doc))};\n\n"
        + f"export const AFTER_SIGNUP: string = {json.dumps(after_signup_route(doc))};\n\n"
        + f"export const HOME: string = {json.dumps(home_route(doc))};\n\n"
        + "/** Where each role lands once signed in, by the role's name; anyone else goes HOME. */\n"
        + f"export const LANDING_FOR: Record<string, string> = {json.dumps(landing_by_role(doc), indent=2)};\n", "utf-8")
    if ent is None:
        table = "// eslint-disable-next-line @typescript-eslint/no-explicit-any\nexport const accountTable: any = null;\n"
    else:
        table = (f'import {{ {_var_name(ent)} }} from "@/db/schema/{_module_name(ent)}";\n\n'
                 f"export const accountTable = {_var_name(ent)};\n")
    (root / "account-table.ts").write_text(header + table, "utf-8")
    return {"files": ["src/lib/account.ts", "src/lib/account-table.ts", "src/lib/server-written.ts"]}


# ---------------------------------------------------------------------------
# Projection: every gated workflow starts with its prerequisite
# ---------------------------------------------------------------------------

#: What a visitor who is not signed in hears from a workflow that needs an account.
SIGN_IN_FIRST = "Please sign in first — you need an account to do this."


def guard_roles(doc: dict, rule: dict) -> list[str]:
    """The role NAMES a prerequisite asks the signed-in person to hold — the
    session carries the name, the definition the id."""
    names = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("name")}
    return [names.get(str(r), str(r)) for r in (rule.get("requires") or {}).get("roles") or []]


def guard_nodes(doc: dict, workflow: dict) -> list[tuple[dict | None, dict]]:
    """``[(query config or None, rule)]`` for each prerequisite gating
    `workflow`: the query for the record that satisfies it, or None when the
    rule asks only for a role (`guard_roles`)."""
    ents = {str(e.get("id")): e for e in _live((doc.get("data") or {}).get("entities"))}
    out: list[tuple[dict | None, dict]] = []
    for rule in prerequisites(doc):
        if str(workflow.get("id")) not in [str(g) for g in rule.get("gates") or []]:
            continue
        req = rule.get("requires") or {}
        ent = ents.get(str(req.get("entity") or ""))
        query = None
        if ent is not None and req.get("account"):
            where = {str(req["account"]): "$user.id", **{str(k): v for k, v in (req.get("where") or {}).items()}}
            query = {"actionType": "db_query", "table": ent.get("table"), "where": where}
        if query is None and not guard_roles(doc, rule):
            continue
        out.append((query, rule))
    return out


def guard_workflow(doc: dict, workflow: dict, nodes: list[dict], edges: list[dict],
                   make_node: Any) -> None:
    """Put each prerequisite of `workflow` between its trigger and its first
    step, in place: a query for the satisfying record, a condition on its
    count, and a refused end carrying the rule's message."""
    guards = guard_nodes(doc, workflow)
    if not guards:
        return
    # A GUARD ALREADY IN THE STEPS IS NOT ADDED AGAIN. A repair wrote the
    # projected guard back into ToroCommerce's Add to Cart and Place Order
    # steps (v80); every projection after added it a second time, the graph
    # had each guard node twice, and NO workflow of the app could be written
    # out again (forge-v3, 2026-10-07). What is there is kept, wired as it is.
    present = {str(n.get("id")) for n in nodes if isinstance(n, dict)}

    def rid_of(i: int, rule: dict) -> str:
        return re.sub(r"[^a-z0-9]+", "_", str(rule.get("id") or f"rule_{i}").lower())

    guards = [(i, q, r) for i, (q, r) in enumerate(guards) if f"prereq_{rid_of(i, r)}" not in present]
    ask_sign_in = "prereq_signed_in" not in present
    if not guards and not ask_sign_in:
        return
    first = [e for e in edges if e.get("source") == "trigger"]
    targets = [e.get("target") for e in first]
    for e in first:
        edges.remove(e)
    def edge(src: str, tgt: str, kind: str = "default") -> None:
        # The projection's own edge shape (`projection._edges`).
        e: dict[str, Any] = {"id": f"e_{src}_{tgt}", "source": src, "target": tgt, "data": {"edgeType": kind}}
        if kind == "else":
            e["sourceHandle"] = "else"
        edges.append(e)

    # A GUEST IS ASKED TO SIGN IN, NOT TOLD THEIR ACCOUNT IS DEACTIVATED. Every
    # prerequisite looks for the signed-in person's own record; a visitor who
    # is not signed in has none, and got the rule's message — ToroCommerce's
    # guests pressing Add to Cart were told "Your account has been
    # deactivated" (forge-v3, 2026-10-07). Asked first, once, in plain words.
    prev = "trigger"
    if ask_sign_in:
        nodes.append(make_node("prereq_signed_in", "condition", {"expression": "user.id != null"},
                               "Signed in?"))
        nodes.append(make_node("prereq_signed_in_refused", "end", {
            "refused": True, "message": SIGN_IN_FIRST}, "Refused: not signed in"))
        edge("trigger", "prereq_signed_in")
        edge("prereq_signed_in", "prereq_signed_in_refused", "else")
        prev = "prereq_signed_in"
    for i, query, rule in guards:
        rid = rid_of(i, rule)
        q, c, stop = f"prereq_{rid}", f"prereq_{rid}_met", f"prereq_{rid}_refused"
        nodes.append(make_node(stop, "end", {"refused": True,
                                             "message": rule.get("message") or rule.get("statement") or
                                             "This cannot be done yet."}, "Refused: prerequisite not met"))
        roles = guard_roles(doc, rule)
        if roles:
            # WHO THE PERSON IS, read off the session: one condition, no lookup.
            r = q if query is None else f"prereq_{rid}_role"
            listed = ", ".join(json.dumps(x) for x in roles)
            nodes.append(make_node(r, "condition", {"expression": f"user.role in [{listed}]"},
                                   f"Holds a role {rule.get('name') or 'the prerequisite'} allows?"))
            edge(prev, r, "then" if prev != "trigger" else "default")
            edge(r, stop, "else")
            prev = r
        if query is not None:
            nodes.append(make_node(q, "action", query, f"Check: {rule.get('name') or 'prerequisite'}"))
            nodes.append(make_node(c, "condition", {"expression": f"{q}.count > 0"},
                                   f"Has {rule.get('name') or 'the prerequisite'}?"))
            edge(prev, q, "then" if prev != "trigger" else "default")
            edge(q, c)
            edge(c, stop, "else")
            prev = c
    for t in targets:
        edge(prev, t, "then" if prev != "trigger" else "default")


__all__ = ["AUTH_PAGES", "account_entity", "admin_role", "account_fields", "account_initial", "after_signup_route", "auth_page_bodies",
           "guard_roles", "guard_workflow", "has_sign_in", "home_route", "roles_without_a_door", "is_auth_page", "prerequisites",
           "project_account", "signup_role", "signup_roles"]
