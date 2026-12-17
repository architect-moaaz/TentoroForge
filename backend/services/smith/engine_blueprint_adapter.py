"""Smith's view of the Blueprint the engine actually writes.

There are two Blueprint stores. `services/blueprint/` (the 20-node DAG) writes
``.forge/blueprint/current.json``; Smith's own `Blueprint` reads
``.forge/blueprint.json``. Different files, and nothing writes the second — so
on a project with a fully generated application Smith loaded an EMPTY
blueprint, concluded there was nothing to reason about, and routed every
message to bootstrap.

That is why a rename answered with the bootstrap seam message even after
`understand_ask` and `move_dispatcher` were wired: iteration was never reached.
§8's memory layer 2 pointed at a file that does not exist, which quietly
disabled §16's clarification and §114's Prompt-to-Change along with it.

This maps one into the other. An adapter rather than a second writer: the
engine's document stays authoritative and Smith reads a projection of it, so
the two cannot drift into disagreeing about what the application is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def engine_doc_path(output_dir: str) -> Path:
    return Path(output_dir) / ".forge" / "blueprint" / "current.json"


def load_engine_doc(output_dir: str) -> dict[str, Any] | None:
    """The engine's Blueprint, or None when this project has no generated app."""
    path = engine_doc_path(output_dir)
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Unreadable is treated as absent: Smith falls back to its own file
        # and, failing that, to an empty blueprint — which is what it did
        # before this adapter existed.
        return None
    return doc if isinstance(doc, dict) else None


#: Statuses that take an artifact out of the application. The engine retires
#: with DEPRECATED; only SUPERSEDED was skipped here, so every retired page,
#: process and record reached Smith as live — it told TCommerce's owner the
#: app had 19 pages when 16 were retired and served 404 (ihf6pjga, 2026-10-05).
RETIRED = ("DEPRECATED", "SUPERSEDED", "REMOVED")


def _live(items: Any) -> list[dict]:
    return [i for i in (items or [])
            if isinstance(i, dict) and str(i.get("status") or "").upper() not in RETIRED]


def _accounts(doc: dict[str, Any], role_names: dict[str, str]) -> dict[str, Any]:
    """Who signs in and where they land — read off the same functions the
    projection uses, so Smith says what the application actually does. Asked
    "after login it takes me to the signup page", Smith had no way to say
    where signing in is meant to go."""
    try:
        from services.blueprint.account_model import (
            account_entity, admin_role, after_signup_route, auth_page_bodies, home_route,
            landing_by_role, prerequisites, signup_role,
        )
    except Exception:  # noqa: BLE001 — an older tree without the account model
        return {}
    pages = _live(doc.get("pages"))
    auth = {str(p.get("auth")): str(p.get("route")) for p in pages if p.get("pattern") == "auth"}
    ent = account_entity(doc) or {}
    rules = []
    wf_names = {str(w.get("id")): str(w.get("name")) for w in _live(doc.get("workflows"))}
    page_routes = {str(p.get("id")): str(p.get("route")) for p in pages}
    for r in prerequisites(doc):
        rules.append({"rule": r.get("name"),
                      "gates": [wf_names.get(str(g), str(g)) for g in r.get("gates") or []],
                      "done_on": page_routes.get(str(r.get("page") or ""), "")})
    return {
        "sign_in_page": auth.get("login") or ("/login" if not auth_page_bodies(doc) else ""),
        "sign_up_page": auth.get("signup") or "",
        "after_sign_in": home_route(doc),
        "landing_by_role": landing_by_role(doc),
        "after_sign_up": after_signup_route(doc),
        "person_record": ent.get("name") or "",
        "sign_up_role": signup_role(doc) or "",
        "admin_role": admin_role(doc) or "",
        "must_first": rules,
    }


def _checked_first(doc: dict, w: dict) -> list[str]:
    """Each check a rule writes in front of `w`'s steps, said with its rule.

    A prerequisite rule is put between the trigger and the first step every
    time the process is written out. Smith saw only the steps, so asked why
    Data Collector 4's staff were all refused, it removed the check from four
    processes' steps twice; the rule wrote it back each time, and every staff
    process still refused everyone (60v142ju, 2026-10-12)."""
    try:
        from services.blueprint.account_model import guard_nodes, guard_roles
    except Exception:  # noqa: BLE001 — an older tree without the account model
        return []
    ents = {str(e.get("table")): e for e in _live((doc.get("data") or {}).get("entities"))}
    out: list[str] = []
    for query, rule in guard_nodes(doc, w):
        req = rule.get("requires") or {}
        parts = []
        roles = guard_roles(doc, rule)
        if roles:
            parts.append(f"the signed-in person must hold one of the roles {', '.join(roles)}")
        if query is not None:
            ent = ents.get(str(query.get("table"))) or {}
            extra = {k: v for k, v in (req.get("where") or {}).items()}
            parts.append(f"the signed-in person must have a record in {ent.get('name') or query.get('table')} whose "
                         f"`{req.get('account')}` is their own account id" + (f" and {extra}" if extra else ""))
        cond = " and ".join(parts)
        said = str(rule.get("message") or "").strip()
        out.append(f"{cond}, else it refuses" + (f" with \"{said}\"" if said else "")
                   + f". Written in by the rule **{rule.get('name') or rule.get('id')}** every time the "
                   "process is written: to change or drop it, change that rule (or the record it names), "
                   "never the steps")
    return out


def _step_lines(w: dict[str, Any], role_names: dict[str, str]) -> list[str]:
    """A workflow's steps as one short line each — what it changes, who it
    tells, who it asks, when it refuses. The engine's own step graph is the
    source; nothing here is inferred."""
    def role(v: Any) -> str:
        return ", ".join(role_names.get(x.strip(), x.strip()) for x in str(v or "").split(",") if x.strip())

    out: list[str] = []
    for st in w.get("steps") or []:
        if not isinstance(st, dict):
            continue
        c = st.get("config") if isinstance(st.get("config"), dict) else {}
        kind, act = str(st.get("type") or ""), str(c.get("actionType") or "")
        line = ""
        if act == "send_notification" or act == "send_email":
            who = role(c.get("recipientRole") or c.get("toRole")) or str(c.get("recipient") or c.get("to") or "")
            line = f"notifies {who or 'someone'}: \"{str(c.get('message') or c.get('subject') or '')[:90]}\""
        elif act in ("db_update", "db_insert", "db_delete"):
            vals = c.get("values") or c.get("sets") or {}
            shown = ", ".join(f"{k}={v}" for k, v in list(vals.items())[:3]) if isinstance(vals, dict) else ""
            verb = {"db_update": "updates", "db_insert": "creates a row in", "db_delete": "deletes from"}[act]
            line = f"{verb} {c.get('table') or 'a record'}" + (f" ({shown})" if shown else "")
        elif kind in ("approval", "user_task", "assignment", "task_pool"):
            line = f"asks {role(c.get('assigneeRole') or c.get('assignTarget')) or 'someone'} to {kind.replace('_', ' ')}"
        elif kind in ("end", "end_event") and c.get("refused"):
            line = f"refuses: \"{str(c.get('message') or '')[:90]}\""
        if line:
            out.append(line)
    return out[:8]


def to_smith_fields(doc: dict[str, Any]) -> dict[str, Any]:
    """The engine's document in the shape Smith's `Blueprint` holds.

    Only what Smith reasons over: the domain it is working in, the entities,
    the workflows, and the pages. `pick_relevant_slice` and
    `blueprint_to_context` read these, and `understand_ask` needs the pages
    most of all — its `target_file` has to name a route that exists.
    """
    app = doc.get("application") or {}
    product = doc.get("product") or {}
    entities = (doc.get("data") or {}).get("entities")
    role_names = {str(r.get("id")): str(r.get("name")) for r in _live(doc.get("roles")) if r.get("id")}
    pages_by_id = {str(p.get("id")): p for p in _live(doc.get("pages"))}
    entity_names = {str(e.get("id")): str(e.get("name") or e.get("id")) for e in entities or []
                    if isinstance(e, dict) and e.get("id")}
    code_parts = {str(c.get("page")): list((c.get("parts") or {}).keys()) for c in doc.get("pageCode") or []
                  if isinstance(c, dict) and c.get("parts")}

    domain = {
        "name": app.get("domain") or product.get("domain") or "",
        "primary_actors": [
            str(r.get("name") or r.get("id") or "")
            for r in _live(doc.get("roles"))
        ],
        "core_verbs": [
            str(w.get("name") or "") for w in _live(doc.get("workflows"))
        ][:8],
        "distinctive_shape": app.get("description") or "",
        "why": app.get("description") or "",
    }

    return {
        "domain": domain,
        "accounts": _accounts(doc, role_names),
        # THE PATHS PEOPLE TAKE (`flows`), one line each, so "after checkout,
        # show the order" is read as a change to a flow, not a guess.
        "flows": _flow_lines(doc),
        # THE WHOLE MAP, IN A FEW LINES: where each person lands, the menu,
        # the links between screens, and what nothing reaches — so "people
        # can't find the tax page" is read against the app as it is wired,
        # not guessed from a list of pages.
        "app_map": _app_map_lines(doc),
        # WHAT THE APP MUST DO, AND WHERE EACH LINE CAME FROM. Smith answers
        # questions from this context, and "which requirements came from the
        # document I uploaded?" has its answer in `requirements[].evidence`
        # — nowhere else. Without them here Smith could only guess from the
        # brief's prose.
        "requirements": [
            {
                "id": r.get("id"),
                "description": r.get("description") or "",
                "evidence": [
                    {"type": e.get("type"), "source": e.get("source")}
                    for e in (r.get("evidence") or []) if isinstance(e, dict)
                ],
            }
            for r in _live(doc.get("requirements"))
        ],
        "entities": [
            {
                "name": e.get("name"),
                "table": e.get("table"),
                "purpose": e.get("purpose") or "",
                "key_fields": [f.get("name") for f in (e.get("fields") or [])
                               if isinstance(f, dict) and f.get("name")],
                # THE FIELDS THEMSELVES, NOT ONLY THEIR NAMES. Asked to add
                # format validation on a telephone number, Smith asked whether
                # the field existed — it could not see that it did, because
                # the context printed the entity's name and table and nothing
                # else. A type says as much as a name here: "is it text or a
                # number" is the next question after "is it there".
                "fields": [
                    {"name": f.get("name"), "type": f.get("type"),
                     "required": bool(f.get("required")),
                     "enumValues": list(f.get("enumValues") or [])}
                    for f in (e.get("fields") or [])
                    if isinstance(f, dict) and f.get("name")
                ],
                "why_shaped_this_way": e.get("purpose") or "",
            }
            for e in _live(entities)
        ],
        # WHO DOES WHAT, NOT ONLY WHAT IS CALLED WHAT. The workflows reached
        # Smith as a name and a purpose, so asked where a member's identity
        # verification goes, it answered — three times — that nothing says,
        # while the submit step notified the Admin role and the Admin's
        # verification page ran Approve and Reject (0l133sp2).
        "workflows": [
            {
                "name": w.get("name"),
                "purpose": w.get("purpose") or "",
                "trigger": (w.get("trigger") or {}).get("kind") or "manual",
                "why": w.get("purpose") or "",
                "run_from": [str((pages_by_id.get(str(x)) or {}).get("route") or x)
                             for x in w.get("launchedFrom") or []],
                "run_by": sorted({role_names.get(str(u), str(u))
                                  for x in w.get("launchedFrom") or []
                                  for u in (pages_by_id.get(str(x)) or {}).get("users") or []}),
                "steps": _step_lines(w, role_names),
                "checked_first": _checked_first(doc, w),
            }
            for w in _live(doc.get("workflows"))
        ],
        # The rules already in force, so "add a rule that…" can be answered
        # with "that one is already there" instead of a question.
        # Each with what a person sees of it in the Business Rules tab — its
        # id, whether the app enforces it (and where), whether it is switched
        # off, where it came from, what it does — so Smith knows a rule the
        # person made or changed in the tab as well as one it made itself.
        "business_rules": [_rule_for_smith(r, doc) for r in _live(doc.get("businessRules"))],
        "pages": [
            {
                "route": p.get("route"),
                # The path the projection writes, which is what
                # `understand_ask` returns as `target_file` and what the move
                # scopes against. Derived the same way the projection derives
                # it, so the two agree.
                "schema_path": _schema_path(str(p.get("route") or "")),
                "role": p.get("name") or p.get("id") or "",
                # Who may open it: "Member Verification Detail — Admin only".
                "who": [role_names.get(str(u), str(u)) for u in p.get("users") or []],
                "access": p.get("access") or "",
                "notable_choices": [],
                # WHAT THE SCREEN HOLDS. A page is a screen of sections — a
                # list, the panel a record opens in, tabs, dialogs — and Smith
                # saw only its route and name, so "add a refunds tab to
                # support" read as a new page and "the lead's approvals" as
                # nothing it could find.
                **({"screen": [_section_line(sec, entity_names, role_names)
                               for sec in p.get("sections") or [] if isinstance(sec, dict)]}
                   if p.get("sections") else {}),
                **({"menu": p["menuEntry"]} if p.get("menuEntry") else {}),
                **({"adds_here": True} if p.get("addsHere") else {}),
                **({"parts": sorted(code_parts[str(p.get("id"))])}
                   if code_parts.get(str(p.get("id"))) else {}),
            }
            for p in _live(doc.get("pages"))
        ],
    }


def _app_map_lines(doc: dict[str, Any]) -> list[str]:
    try:
        from services.blueprint.app_map import describe
        return describe(doc)
    except Exception:  # noqa: BLE001 — Smith's context is never held up by a map
        return []


def _flow_lines(doc: dict[str, Any]) -> list[str]:
    """`Buy something (Customer): / → [Add to cart] → /cart (offer) → [Place order] → /orders · order (go) — ends: …`"""
    from services.blueprint.app_flows import flows
    pages = {str(p.get("id")): p for p in doc.get("pages") or [] if isinstance(p, dict)}
    roles = {str(r.get("id")): str(r.get("name")) for r in doc.get("roles") or [] if isinstance(r, dict)}
    wfs = {str(w.get("id")): str(w.get("name")) for w in doc.get("workflows") or [] if isinstance(w, dict)}
    out = []
    for f in flows(doc):
        parts = []
        for i, st in enumerate(f["steps"]):
            where = str((pages.get(str(st.get("page"))) or {}).get("route") or st.get("page"))
            if st.get("section"):
                where += f" · {st['section']}"
            parts.append(f"`{where}`")
            if i < len(f["steps"]) - 1:
                does = str(st.get("does") or "")
                proc = wfs.get(str(st.get("workflow") or ""), "")
                parts.append(f"[{does}{' — ' + proc if proc and proc.lower() != does.lower() else ''}] "
                             f"({st.get('then') or 'go'})")
        who = roles.get(str(f.get("role") or ""), "")
        out.append(f"{f.get('name')}{' (' + who + ')' if who else ''}: " + " → ".join(parts)
                   + (f" — ends: {f.get('ends')}" if f.get("ends") else ""))
    return out


def _section_line(sec: dict[str, Any], entity_names: dict[str, str], role_names: dict[str, str]) -> str:
    """One section of a screen, as Smith reads it:
    `Refunds [refunds] — tab, list of Refund; only for Lead; actions: Approve refund`."""
    placement = str(sec.get("placement") or "main")
    shows = str(sec.get("shows") or "list")
    entity = entity_names.get(str(sec.get("entity") or ""), str(sec.get("entity") or ""))
    where = placement + (f" opened from {sec['opensFrom']}" if sec.get("opensFrom") else "") \
        + (f" at ?{sec['param']}=<id>" if sec.get("param") else "") \
        + (f" at ?tab={sec['key']}" if placement == "tab" else "")
    bits = [where + ", " + (f"{shows} of {entity}" if entity else shows)]
    if sec.get("addsHere"):
        bits.append("adds them here")
    if sec.get("live"):
        bits.append("live")
    roles = [role_names[str(r)] for r in sec.get("roles") or [] if str(r) in role_names]
    if roles:
        bits.append("only for " + ", ".join(roles))
    if sec.get("menuEntry"):
        bits.append(f"menu: {sec['menuEntry']}")
    if sec.get("actions"):
        bits.append("actions: " + ", ".join(str(a) for a in sec["actions"]))
    return f"{sec.get('label') or sec.get('key')} [{sec.get('key')}] — " + "; ".join(bits)


def connection_lines(doc: dict[str, Any], output_dir: str) -> list[dict[str, Any]]:
    """Each outside service, and whether it is connected or only declared.

    Two halves, from two places. The DECLARATION — what service, which
    variables carry its credential — is in the document. Whether those
    variables are SET is in the platform's credential store (or this
    environment), which no document can know; `platform_secrets.keys_set_for`
    answers it with NAMES and never touches a value.

    The store is asked only about a service that claims to serve a runtime
    action. A row with no `serves` is a note for a developer: it is declared,
    it is reported as declared, and there is nothing to look up.
    """
    from services.smith.email_connect import LIVE_KEY, SERVES, needed, sending_steps

    rows = [i for i in (doc.get("integrations") or [])
            if isinstance(i, dict) and i.get("status") not in ("DEPRECATED", "SUPERSEDED")]
    steps = [f"{step} in {wf}" for wf, step in sending_steps(doc)]
    if not rows and not steps:
        return []

    serving = [r for r in rows if str(r.get("serves") or "").strip()]
    set_keys: set[str] = set()
    if serving and output_dir:
        from services.platform_secrets import keys_set_for

        keys = [str(k) for r in serving for k in r.get("secretRefs") or []]
        set_keys = keys_set_for(output_dir, sorted(set(keys)))

    out: list[dict[str, Any]] = []
    for row in rows:
        serves = str(row.get("serves") or "").strip()
        keys = [str(k) for k in row.get("secretRefs") or []]
        live = LIVE_KEY.get(str(row.get("provider") or ""), "")
        # A ROW CAN CLAIM TO SERVE SOMETHING THERE IS NO ADAPTER FOR — a
        # hand-authored Blueprint saying `provider: "mailchimp"`. There is no
        # key whose presence would make it work, so it is what it is: a
        # declaration. The projection drops it for the same reason.
        if serves and not live:
            serves = ""
        out.append({
            "gap": False,
            "name": str(row.get("name") or ""),
            "kind": str(row.get("kind") or ""),
            "provider": str(row.get("provider") or ""),
            "serves": serves,
            "secret_names": keys,
            # NAMES, both of them. A value never enters this context any more
            # than it enters the Blueprint (§42).
            "set_names": [k for k in keys if k in set_keys],
            # Every name the provider signs in with: one for SMTP and Resend,
            # all three for Microsoft Graph.
            "connected": bool(serves) and all(k in set_keys for k in (needed(str(row.get("provider") or "")) or [live])),
            "needs": ", ".join(needed(str(row.get("provider") or "")) or [live]),
            "sending_steps": steps if serves == SERVES else [],
        })
    if steps and not any(i["serves"] == SERVES for i in out):
        # A GAP IS A FACT ABOUT THIS APPLICATION, not the absence of one.
        # Steps that send email and no service to send through is the state
        # behind "the confirmation email never came", and a context that
        # simply omitted email left Smith with nothing to say about it.
        out.append({"gap": True, "name": "", "kind": "email", "provider": "",
                    "serves": SERVES, "secret_names": [], "set_names": [],
                    "connected": False, "needs": "", "sending_steps": steps})
    return out


def _schema_path(route: str) -> str:
    body = (route or "/").strip("/")
    return f"src/schemas/{body or 'home'}.json"


def _rule_for_smith(rule: dict, doc: dict) -> dict:
    """One business rule as Smith reads it."""
    from services.business_rules import where_it_runs
    ents = {str(e.get("id")): e.get("name") for e in (doc.get("data") or {}).get("entities") or []
            if isinstance(e, dict)}
    effects = []
    for branch in ("then", "otherwise"):
        for a in rule.get(branch) or []:
            if not isinstance(a, dict):
                continue
            t, f = str(a.get("type") or ""), a.get("field")
            said = {"show_error": f"refuse “{a.get('message')}”", "set_field": f"set {f}={a.get('value')}",
                    "set_default": f"default {f}={a.get('value')}", "clear_field": f"clear {f}",
                    "set_required": f"require {f}", "set_readonly": f"lock {f}",
                    "set_visibility": f"{'show' if a.get('visible', True) else 'hide'} {f}",
                    "set_options": f"limit {f} options", "recommendation": f"suggest {f}",
                    "trigger_workflow": f"start {a.get('workflow')}",
                    "send_notification": f"notify “{a.get('message')}”"}.get(t, t)
            effects.append(("else " if branch == "otherwise" else "") + said)
    return {
        "id": rule.get("id"), "name": rule.get("name"), "statement": rule.get("statement"),
        "kind": rule.get("kind") or "statement", "entity": rule.get("entity"),
        "entity_name": ents.get(str(rule.get("entity") or "")), "when": rule.get("when"),
        "effects": effects, "runs": where_it_runs(rule),
        "enabled": rule.get("enabled") is not False, "origin": rule.get("origin") or "generated",
        "gates": list(rule.get("gates") or []),
        "outputs": [c.get("name") for c in (rule.get("table") or {}).get("outputs") or []],
    }
