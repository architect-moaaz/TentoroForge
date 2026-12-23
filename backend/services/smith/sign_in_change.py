"""How people sign in is Smith's to change.

"Sign in by magic link only", "turn passwords off", "people in the Finance
group are Accountants", "only @acme.com may sign in", "stop offering
LinkedIn", "only invited people may sign in with Google": the policy lives in
`security.signIn`, is projected into the app and read by its sign-in. A
change that would leave nobody a way in is refused in words.

THE SAME SEAMS FOR SMITH AND FOR APP SETTINGS. Each sentence verb reads what
was said and calls one structured change (`set_ways`, `edit_entry`,
`remove_entry`); App settings → Sign-in calls those same functions with the
owner's choices, so a change made by hand and one made by asking are written,
versioned and projected the same way.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from services.llm_client import tell

logger = logging.getLogger(__name__)

VERBS = ("set_sign_in_method", "map_sso_roles", "restrict_sign_in_domains", "remove_sign_in_provider", "set_sign_up_rule")
_DOMAIN = re.compile(r"@?\b([a-z0-9-]+(?:\.[a-z0-9-]+)+)\b", re.I)


def _envelope(applied: bool, *, reason: str = "", diff: str = "", paths: list[str] | None = None,
              options: list[str] | None = None, **more: Any) -> dict:
    return {"applied": applied, "reason": reason, "diff_summary": diff,
            "edited_paths": list(paths or []), "options": list(options or []), **more}


def _sign_in(svc: Any) -> dict:
    sec = svc.doc.setdefault("security", {})
    si = sec.setdefault("signIn", {})
    si.setdefault("password", True)
    si.setdefault("magicLink", False)
    si.setdefault("sso", [])
    return si


def _project(svc: Any, app_root: Any) -> list[str]:
    if app_root is None:
        return []
    from services.blueprint.projection import project_sign_in
    return list(project_sign_in(svc.doc, app_root).get("files") or [])


def _said(si: dict) -> str:
    ways = ([("email and password")] if si.get("password") is not False else []) \
        + (["a link by email"] if si.get("magicLink") else []) \
        + [str(e.get("name") or e.get("id")) for e in si.get("sso") or [] if isinstance(e, dict)]
    return "People sign in with " + (", ".join(ways[:-1]) + " or " + ways[-1] if len(ways) > 1 else ways[0]) + "."


class SignInRefused(ValueError):
    """A change that cannot be made, said in words (nobody could sign in; no such provider; no such role)."""


def _role_id(svc: Any, said: Any) -> str:
    """A role of the application by its id or name, as its id; refused in words otherwise."""
    from services.smith.section_change import find_named
    roles = [r for r in svc.doc.get("roles") or [] if isinstance(r, dict)]
    hit = find_named(roles, str(said or ""), id_prefix="ROLE-")
    if hit is None:
        raise SignInRefused(f"{said}: not a role of this application. Roles are: {', '.join(str(r.get('name')) for r in roles)}.")
    return str(hit.get("id"))


def _commit(svc: Any, before: dict, *, said: str, asked: str, app_root: Any) -> list[str]:
    svc.save()
    svc.commit(user_request=asked or said, smith_interpretation=said, before=before, affected=[])
    return _project(svc, app_root)


def entry_named(si: dict, ref: str) -> dict | None:
    """The provider entry by its id or its name, any case."""
    want = str(ref or "").strip().lower()
    return next((e for e in si.get("sso") or [] if isinstance(e, dict)
                 and want in (str(e.get("id") or "").lower(), str(e.get("name") or "").strip().lower())), None)


def set_ways(svc: Any, *, password: bool | None = None, magic_link: bool | None = None, asked: str = "",
             app_root: Any = None) -> dict:
    """Email and password, and the link by email, on or off. Refused when
    nobody would have a way in."""
    si = _sign_in(svc)
    want = dict(si)
    if password is not None:
        want["password"] = bool(password)
    if magic_link is not None:
        want["magicLink"] = bool(magic_link)
    if want.get("password") is False and not want.get("magicLink") and not want.get("sso"):
        raise SignInRefused("With passwords off and no magic link or identity provider, nobody could sign in. "
                            "Turn on magic links or connect a provider first.")
    before = svc.snapshot()
    si.update(want)
    files = _commit(svc, before, said=_said(si), asked=asked, app_root=app_root)
    return {"said": _said(si), "edited_paths": files}


_STRENGTH = {"off": 0, "optional": 1, "required": 2}
_LEVEL_SAID = {"off": "is not asked for", "optional": "can be turned on by each person", "required": "is asked for at every sign-in"}


def authenticator_of(si: dict, role_id: str) -> tuple[str, list[str]]:
    """What a role's people are asked for, as the runtime combines rules (`sign-in-rules.ts strictest`: the
    strongest wins), and, when only a rule shared with other roles asks for that much, those roles' ids."""
    holding = [e for e in si.get("roleRules") or [] if isinstance(e, dict) and role_id in [str(r) for r in e.get("roles") or []]]
    lvl = lambda e: str(e.get("authenticator") or "off") if str(e.get("authenticator") or "off") in _STRENGTH else "off"
    level = max((lvl(e) for e in holding), key=_STRENGTH.get, default="off")
    if level == "off":
        return "off", []
    top = [e for e in holding if lvl(e) == level]
    if any([str(r) for r in e.get("roles") or []] == [role_id] for e in top):
        return level, []
    return level, sorted({str(r) for e in top for r in e.get("roles") or [] if str(r) != role_id})


def set_role_authenticator(svc: Any, role: str, level: str, *, asked: str = "", app_root: Any = None) -> dict:
    """A role's two-step sign-in: an authenticator app's code off, offered, or asked at every sign-in. Written
    into the role's OWN rule (`signIn.roleRules[]` naming that role alone), made if it has none; a rule it shares
    with other roles is left as it is, so lowering below what a shared rule asks is refused in words."""
    if level not in _STRENGTH:
        raise SignInRefused("Two-step sign-in is off, optional or required.")
    rid = _role_id(svc, role)
    si = _sign_in(svc)
    rules = si.setdefault("roleRules", [])
    own = next((e for e in rules if isinstance(e, dict) and [str(r) for r in e.get("roles") or []] == [rid]), None)
    stronger = [e for e in rules if isinstance(e, dict) and e is not own and rid in [str(r) for r in e.get("roles") or []]
                and _STRENGTH.get(str(e.get("authenticator") or "off"), 0) > _STRENGTH[level]]
    name = _role_name(svc, rid)
    if stronger:
        with_ = sorted({_role_name(svc, str(r)) for e in stronger for r in e.get("roles") or [] if str(r) != rid})
        raise SignInRefused(f"A sign-in rule {name} shares with {', '.join(with_)} asks for more than that. "
                            f"Ask Smith to change that rule, or split {name} out of it.")
    before = svc.snapshot()
    if own is None:
        rules.append({"roles": [rid], "authenticator": level})
    else:
        own["authenticator"] = level
    said = f"For {name}, an authenticator app's code {_LEVEL_SAID[level]}."
    files = _commit(svc, before, said=said, asked=asked or said, app_root=app_root)
    return {"said": said, "edited_paths": files}


def edit_entry(svc: Any, entry_id: str, *, name: str | None = None, domains: list[str] | None = None,
               provisioning: str | None = None, sign_up_role: str | None = None,
               role_map: dict[str, str] | None = None, role_claim: str | None = None,
               role_default: str | None = None, asked: str = "", app_root: Any = None) -> dict:
    """One provider's settings: the name on its button, whose email domains
    may sign in, whether a new person's account is made on first sign-in
    (`just_in_time`) or they must have been invited (`invite_only`), the role
    such a person starts with, and the directory groups that name a role.
    `None` leaves a setting as it is; "" clears a role or the default."""
    si = _sign_in(svc)
    entry = entry_named(si, entry_id)
    if entry is None:
        raise SignInRefused(f"No identity provider called {entry_id!r} is connected.")
    before = svc.snapshot()
    changed: list[str] = []
    if name is not None and str(name).strip():
        entry["name"] = str(name).strip()[:60]
        changed.append(f"its button says {entry['name']}")
    if domains is not None:
        clean = sorted({str(d).strip().lower().lstrip("@") for d in domains if str(d).strip()})
        bad = [d for d in clean if not _DOMAIN.fullmatch(d)]
        if bad:
            raise SignInRefused(f"{', '.join(bad)}: not an email domain (acme.com).")
        entry["domains"] = clean
        changed.append(f"only {', '.join('@' + d for d in clean)} may sign in" if clean else "anyone the provider knows may sign in")
    if provisioning is not None:
        if provisioning not in ("invite_only", "just_in_time"):
            raise SignInRefused("New people are either made on their first sign-in or must be invited first.")
        entry["provisioning"] = provisioning
        changed.append("a new person's account is made on first sign-in" if provisioning == "just_in_time"
                       else "only people already invited may sign in")
    if sign_up_role is not None:
        if str(sign_up_role).strip():
            entry["signUpRole"] = _role_id(svc, sign_up_role)
            changed.append(f"new people start as {_role_name(svc, entry['signUpRole'])}")
        else:
            entry.pop("signUpRole", None)
    if role_map is not None or role_claim is not None or role_default is not None:
        rf = dict(entry.get("roleFrom") or {})
        rf.setdefault("claim", "groups")
        rf.setdefault("map", {})
        if role_claim is not None and str(role_claim).strip():
            rf["claim"] = str(role_claim).strip()
        if role_map is not None:
            rf["map"] = {str(g).strip(): _role_id(svc, r) for g, r in role_map.items() if str(g).strip() and str(r).strip()}
        if role_default is not None:
            if str(role_default).strip():
                rf["default"] = _role_id(svc, role_default)
            else:
                rf.pop("default", None)
        if rf.get("map") or rf.get("default"):
            entry["roleFrom"] = rf
            changed.append("; ".join(f"the {g} group signs in as {_role_name(svc, r)}" for g, r in rf["map"].items())
                           or f"everyone signs in as {_role_name(svc, rf['default'])}")
        else:
            entry.pop("roleFrom", None)
            changed.append("the provider's groups name no role")
    # A person made on first sign-in needs a role to be made with (the
    # contract's own rule): the provider's groups, its starting role, or
    # signup's — asked when this change is about who is made and as what.
    about_roles = provisioning is not None or sign_up_role is not None or role_map is not None or role_default is not None
    if about_roles and entry.get("provisioning", "just_in_time") == "just_in_time" and not entry.get("signUpRole") \
            and not ((entry.get("roleFrom") or {}).get("map") or (entry.get("roleFrom") or {}).get("default")) \
            and not (svc.doc.get("security") or {}).get("signupRole") and not _signup_role_declared(svc):
        raise SignInRefused(f"Say which role a new person who signs in through {entry.get('name')} starts as, "
                            "or let only invited people sign in.")
    said = f"{entry.get('name')}: " + ("; ".join(changed) if changed else "nothing changed") + "."
    files = _commit(svc, before, said=said, asked=asked, app_root=app_root)
    return {"said": said, "entry": entry_id, "edited_paths": files}


def remove_entry(svc: Any, entry_id: str, *, asked: str = "", app_root: Any = None) -> dict:
    """Stop offering one provider: its entry goes, its integration row is
    retired (kept in the history). Refused when it was the only way in."""
    si = _sign_in(svc)
    entry = entry_named(si, entry_id)
    if entry is None:
        raise SignInRefused(f"No identity provider called {entry_id!r} is connected.")
    rest = [e for e in si.get("sso") or [] if e is not entry]
    if si.get("password") is False and not si.get("magicLink") and not rest:
        raise SignInRefused(f"{entry.get('name')} is the only way in: nobody could sign in without it. "
                            "Turn on passwords or magic links first.")
    before = svc.snapshot()
    si["sso"] = rest
    ref = str(entry.get("integration") or "")
    for row in svc.doc.get("integrations") or []:
        if isinstance(row, dict) and ref and str(row.get("id")) == ref and str(row.get("serves") or "") == "sign_in":
            row["status"] = "DEPRECATED"
    said = f"People no longer sign in through {entry.get('name')}."
    files = _commit(svc, before, said=said, asked=asked, app_root=app_root)
    return {"said": said, "entry": str(entry.get("id")), "edited_paths": files}


def _role_name(svc: Any, role_id: str) -> str:
    return next((str(r.get("name")) for r in svc.doc.get("roles") or [] if isinstance(r, dict) and str(r.get("id")) == str(role_id)),
                str(role_id))


def _signup_role_declared(svc: Any) -> bool:
    """Signup offers a role of its own (`security.signupRoles` / `signupRole`)."""
    sec = svc.doc.get("security") or {}
    return bool(sec.get("signupRole") or sec.get("signupRoles"))


def set_sign_in_method(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None, **_: Any) -> dict:
    text = (change or "").lower()
    si = _sign_in(svc)
    want = dict(si)
    off = any(w in text for w in ("off", "no password", "without password", "no more password", "remove password", "drop password", "instead of password"))
    only = "only" in text
    magic = any(w in text for w in ("magic link", "magic-link", "link by email", "email link", "sign-in link", "login link", "by link", "emailed link"))
    password_word = "password" in text
    if magic:
        want["magicLink"] = not ("off" in text and "magic" in text and not only)
        if only or off:
            want["password"] = False
    elif password_word:
        if off:
            want["password"] = False
        elif only:
            want["password"], want["magicLink"] = True, False
        else:
            want["password"] = True
    else:
        return _envelope(False, reason="Which way in? Say \"sign in by magic link only\", \"turn passwords off\", \"turn on magic links\" or \"passwords only\".",
                         options=["Sign in by magic link only", "Turn on magic links as well", "Passwords only"])
    try:
        out = set_ways(svc, password=want.get("password"), magic_link=want.get("magicLink"), asked=change, app_root=app_root)
    except SignInRefused as exc:
        return _envelope(False, reason=str(exc), options=["Sign in by magic link only", "Connect sign-in to Microsoft"])
    tell(reasoning, out["said"], "step")
    note = "" if si.get("password") is not False else " There is no sign-up page now: a person arrives by link or through their organisation."
    return _envelope(True, diff=out["said"] + note, paths=out["edited_paths"])


def _entries(si: dict, text: str) -> list[dict]:
    named = [e for e in si.get("sso") or [] if isinstance(e, dict)
             and (str(e.get("name") or "").lower() in text or str(e.get("id") or "").lower() in text)]
    return named or [e for e in si.get("sso") or [] if isinstance(e, dict)]


def map_sso_roles(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None, **_: Any) -> dict:
    from services.smith.section_change import find_named
    si = _sign_in(svc)
    entries = _entries(si, (change or "").lower())
    if not entries:
        return _envelope(False, reason="No identity provider is connected yet. Say \"connect sign-in to Microsoft 365\" (or Google, Okta, SAML) first.",
                         options=["Connect sign-in to Microsoft 365"])
    roles = [r for r in svc.doc.get("roles") or [] if isinstance(r, dict)]
    text = (change or "").strip().rstrip(".")
    pairs: list[tuple[str, str]] = []
    default: str | None = None
    for part in re.split(r"[;,]\s*|\s+and\s+", text):
        m = re.search(r"(?:^|\s)(?:in|from|of|the)\s+(?:the\s+)?[\"“']?([A-Za-z0-9 _-]+?)[\"”']?\s+group\s+"
                      r"(?:signs?\s+in\s+as|logs?\s+in\s+as|are|is|become|get|maps?\s+to|→|->)\s+(?:an?\s+)?([A-Za-z][A-Za-z ]*)$", part.strip(), re.I) \
            or re.search(r"^[\"“']?([A-Za-z0-9 _-]+?)[\"”']?\s*(?:→|->|=|maps to)\s*(?:an?\s+)?([A-Za-z][A-Za-z ]*)$", part.strip(), re.I)
        d = re.search(r"(?:everyone else|anyone else|others|by default|default)\s+(?:is|are|gets|:)?\s*(?:an?\s+)?([A-Za-z][A-Za-z ]*)$", part.strip(), re.I)
        if d:
            default = d.group(1).strip()
        elif m:
            pairs.append((m.group(1).strip(), m.group(2).strip()))
    if not pairs and not default:
        return _envelope(False, reason="Say which group is which role: \"people in the Finance group are Accountants, everyone else is a Viewer\".")
    unknown = [r for _, r in pairs if find_named(roles, r, id_prefix="ROLE-") is None] + ([default] if default and find_named(roles, default, id_prefix="ROLE-") is None else [])
    if unknown:
        return _envelope(False, reason=f"{', '.join(sorted(set(unknown)))}: not a role of this application. Roles are: {', '.join(str(r.get('name')) for r in roles)}.",
                         options=[str(r.get("name")) for r in roles][:4])
    files: list[str] = []
    for e in entries:
        rf = e.get("roleFrom") or {}
        merged = {**(rf.get("map") or {}), **{group: role for group, role in pairs}}
        try:
            out = edit_entry(svc, str(e.get("id")), role_map=merged, role_default=default, asked=change, app_root=app_root)
        except SignInRefused as exc:
            return _envelope(False, reason=str(exc))
        files = out["edited_paths"] or files
    said = "; ".join(f"the {g} group signs in as {r}" for g, r in pairs) + (f"; everyone else as {default}" if default else "")
    tell(reasoning, said.capitalize() + ".", "step")
    return _envelope(True, diff=f"For {', '.join(str(e.get('name')) for e in entries)}: {said}. The provider's groups decide the role on every sign-in.", paths=files)


def restrict_sign_in_domains(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None, **_: Any) -> dict:
    si = _sign_in(svc)
    text = (change or "")
    entries = _entries(si, text.lower())
    if not entries:
        return _envelope(False, reason="No identity provider is connected yet; domains limit who may sign in through one. Say \"connect sign-in to Google\" first.",
                         options=["Connect sign-in to Google Workspace"])
    clear = any(w in text.lower() for w in ("any domain", "anyone", "every domain", "no restriction", "remove the restriction", "lift"))
    domains = [] if clear else sorted({m.group(1).lower() for m in _DOMAIN.finditer(text)})
    if not domains and not clear:
        return _envelope(False, reason="Which domains? Say \"only @acme.com may sign in\" or \"anyone may sign in\".")
    files: list[str] = []
    for e in entries:
        try:
            out = edit_entry(svc, str(e.get("id")), domains=domains, asked=change, app_root=app_root)
        except SignInRefused as exc:
            return _envelope(False, reason=str(exc))
        files = out["edited_paths"] or files
    said = ("Anyone the provider knows may sign in." if clear else f"Only {', '.join('@' + d for d in domains)} may sign in") + \
        (f" through {', '.join(str(e.get('name')) for e in entries)}." if not clear else "")
    tell(reasoning, said, "step")
    return _envelope(True, diff=said + ("" if clear else " Anyone else is refused in words."), paths=files)


def _one_entry(si: dict, text: str) -> tuple[dict | None, str]:
    """The provider a sentence names; the only one when there is one; else a question."""
    live = [e for e in si.get("sso") or [] if isinstance(e, dict)]
    if not live:
        return None, "No identity provider is connected yet."
    def said(e: dict) -> bool:
        words = {str(e.get(k) or "").strip().lower() for k in ("name", "id", "provider")} - {""}
        if str(e.get("provider") or "") in ("entra", "microsoft"):
            words.add("microsoft")
        return any(w in text for w in words)
    named = [e for e in live if said(e)]
    if len(named) == 1:
        return named[0], ""
    if not named and len(live) == 1:
        return live[0], ""
    return None, "Which provider? This application signs people in through " + \
        ", ".join(str(e.get("name") or e.get("id")) for e in live) + "."


def remove_sign_in_provider(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None, **_: Any) -> dict:
    si = _sign_in(svc)
    text = (change or "").lower()
    entry, why = _one_entry(si, text)
    if entry is None:
        return _envelope(False, reason=why, options=[f"Stop offering {e.get('name')}" for e in si.get("sso") or [] if isinstance(e, dict)][:4])
    try:
        out = remove_entry(svc, str(entry.get("id")), asked=change, app_root=app_root)
    except SignInRefused as exc:
        return _envelope(False, reason=str(exc), options=["Turn on magic links as well"])
    tell(reasoning, out["said"], "step")
    return _envelope(True, diff=out["said"] + " Its button leaves the sign-in screen with the next publish; its keys stay on the platform until removed in App settings → Sign-in.",
                     paths=out["edited_paths"])


_INVITE_ONLY = ("only invited", "invited people only", "invite only", "invite-only", "must be invited", "only people we invite",
                "only people already invited", "no new accounts", "no sign-up", "no signup", "not sign up", "cannot sign up", "can't sign up")
_JUST_IN_TIME = ("anyone may sign up", "anyone can sign up", "new people", "sign up through", "sign up with", "signs up",
                 "make their account", "create their account", "made automatically", "created automatically",
                 "start as", "starts as", "join as", "joins as")


def set_sign_up_rule(svc: Any, output_dir: str, *, change: str = "", app_root: Any = None, reasoning: Any = None, **_: Any) -> dict:
    si = _sign_in(svc)
    text = (change or "").lower()
    entry, why = _one_entry(si, text)
    if entry is None:
        return _envelope(False, reason=why)
    roles = [r for r in svc.doc.get("roles") or [] if isinstance(r, dict)]
    m = re.search(r"\b(?:start|starts|join|joins|come in|comes in|made|created|signs? up)\b.*?\bas\s+(?:an?\s+)?([A-Za-z][A-Za-z ]*?)\s*[.!]?$",
                  (change or "").strip(), re.I)
    role = m.group(1).strip() if m else None
    invite = any(w in text for w in _INVITE_ONLY)
    jit = not invite and (bool(role) or any(w in text for w in _JUST_IN_TIME))
    if not invite and not jit:
        return _envelope(False, reason="Say whether a new person's account is made when they first sign in (\"new people who sign in "
                                       "with Google start as a Viewer\") or only invited people may sign in (\"only invited people may "
                                       "sign in with Google\").",
                         options=["Only invited people may sign in", "New people start as " + str(roles[0].get("name")) if roles else "Anyone may sign up"])
    try:
        out = edit_entry(svc, str(entry.get("id")), provisioning="invite_only" if invite else "just_in_time",
                         sign_up_role=role if jit and role else None, asked=change, app_root=app_root)
    except SignInRefused as exc:
        return _envelope(False, reason=str(exc), options=[str(r.get("name")) for r in roles][:4])
    tell(reasoning, out["said"], "step")
    return _envelope(True, diff=out["said"], paths=out["edited_paths"])


def run(output_dir: str, verb: str, *, change: str = "", reasoning: Any = None) -> dict:
    from pathlib import Path

    from services.blueprint.service import BlueprintService
    if verb not in VERBS:
        return _envelope(False, reason=f"not a sign-in verb: {verb}")
    try:
        svc = BlueprintService.load(output_dir=output_dir)
    except FileNotFoundError:
        return _envelope(False, reason="this project has no Blueprint yet.")
    app_root = Path(output_dir) / "app"
    fn = {"set_sign_in_method": set_sign_in_method, "map_sso_roles": map_sso_roles, "restrict_sign_in_domains": restrict_sign_in_domains,
          "remove_sign_in_provider": remove_sign_in_provider, "set_sign_up_rule": set_sign_up_rule}[verb]
    try:
        return fn(svc, output_dir, change=change, app_root=app_root if app_root.is_dir() else None, reasoning=reasoning)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[sign-in-change] %s failed", verb, exc_info=True)
        return _envelope(False, reason=f"{type(exc).__name__}: {str(exc)[:300]}")


__all__ = ["SignInRefused", "VERBS", "edit_entry", "entry_named", "map_sso_roles", "remove_entry", "remove_sign_in_provider",
           "restrict_sign_in_domains", "run", "set_sign_in_method", "set_sign_up_rule", "set_ways"]
