"""The verbs, carried out — a table, not a chain.

`smith_session._perform` was an if-chain of forty branches, each calling one
`services.smith.<seam>.run` and re-reading its envelope into a TurnResult.
This is the same forty, as a table the loop dispatches through by name. The
seams are untouched: `restyle.run`, `workflow_change.run`, `field_change.run`
and the rest are the platform, and a v4 that rewrote them would be a v4 that
threw away the tests and the UAT history behind each.

WHAT A VERB NEEDS IS WHAT IT DECLARES. `REQUIRED_BY_VERB` is the contract;
`missing_fields` holds a call to it before this table is reached, and
`slot_options.fill_from` tries the message and the document first, so a screen
the person named is not asked for again. A verb in `REQUIRED_BY_VERB` with no
entry here fails `test_every_verb_is_performed`, which is the honest way for a
new verb to meet the loop.

THREE OF THE FOUR HONEST REFUSALS ARE CLOSED. `rename_entity`,
`change_field_type` and `edit_api` go through `write_section` — the loop's
primitive that briefs the agent owning a section — and their outcome is the
section's, refusal and all. `reorder` on a layout page still answers with
`limits.answer` (the tree edit has no reorder), and on a coded page composes.
Nothing here is a GATE in front of the loop.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from services.ground_truth import (
    git_diff_lines,
    git_status_modified,
    guard_delta,
    snapshot_baseline,
    tree_changes,
    tree_diff_lines,
)
from services.smith4.outcome import Outcome, from_seam

logger = logging.getLogger(__name__)


@dataclass
class Ctx:
    """What every verb may need and no verb should load for itself."""
    output_dir: str
    project_id: str
    #: What was typed on THIS turn — the consent tests read this.
    message: str
    #: The whole ask: the carried ask plus the message.
    ask: str
    reasoning: Any = None
    #: (output_dir) -> guard findings; injected so tests never run guards.
    guards: Callable[[str], list[dict]] = lambda _out: []
    #: (understanding, output_dir) -> IterationMove | None — the tree edit.
    move: Optional[Callable[[dict, str], Any]] = None
    #: The files attached to THIS turn, as `chat_attachments.locate` records
    #: (each with its absolute `path`). A logo is a file, and a file is not
    #: something a model can put in a field: the tool that needs the bytes
    #: takes them from here.
    attachments: list[dict] = field(default_factory=list)
    #: The exchange, oldest first, as (role, text). Before there is an
    #: application the brief IS the exchange, so the definition tools read it.
    history: list = field(default_factory=list)
    #: Documents supplied with the ask (a spec, a policy), as text.
    evidence: list[str] = field(default_factory=list)
    #: What the project is called, for a Blueprint created on this turn.
    app_name: str = ""
    #: One id per turn: a skill is put to the person on one turn and switched on on a later one.
    skill_turn: str = ""
    #: What earlier steps of THIS turn changed in the application, in their
    #: own words — so a later step answers knowing it ("rebuild" after a fix).
    applied: list[str] = field(default_factory=list)
    #: Engine files brought up to the platform's at the start of this turn
    #: (`sync_app.refresh_engine`). A fault reported before may be gone.
    engine_refreshed: list[str] = field(default_factory=list)
    #: Started by the platform (the build finishing a page), not a person:
    #: nobody can answer a question or agree to a plan.
    unattended: bool = False
    #: The ask an agreed plan was made from, while one of its steps runs.
    asked_from: str = ""
    #: The person typing (platform user id); "" when the platform runs it.
    user_id: str = ""

    @property
    def out(self) -> str:
        return str(self.output_dir)

    def doc(self) -> dict:
        from services.smith.engine_blueprint_adapter import load_engine_doc
        return load_engine_doc(self.out) or {}


Perform = Callable[[Ctx, dict], Outcome]


def _s(u: dict, key: str) -> str:
    return str(u.get(key) or "").strip()


def _field_name(u: dict) -> str:
    f = u.get("field")
    return str(f.get("name") or "").strip() if isinstance(f, dict) else str(f or "").strip()


# --------------------------------------------------------------------------- #
# The look, the menu, the processes, the sections
# --------------------------------------------------------------------------- #

def restyle(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.restyle import run
    return from_seam(run(ctx.out, _s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     ok="Restyled.", fail="I could not restyle the application and have changed nothing.")


def logo(ctx: Ctx, u: dict) -> Outcome:
    """The owner's mark in, or out. `set_logo` takes the first image attached
    to the turn; asked with none, the seam says to attach one."""
    from services.smith.brand_logo_change import run
    remove = u["verb"] == "remove_logo"
    image = next((a for a in ctx.attachments
                  if str(a.get("mime") or a.get("content_type") or "").startswith("image/")
                  or str(a.get("filename") or a.get("path") or "").lower().endswith(
                      (".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif"))), None)
    logo = {"file": str(image.get("path") or ""), "filename": str(image.get("filename") or "")} if image else None
    return from_seam(run(ctx.out, logo=logo, remove=remove, reasoning=ctx.reasoning),
                     fail="I could not change the logo and have changed nothing.")


def navigation(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.navigation_change import run
    return from_seam(run(ctx.out, _s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     ok="Changed the menu.", fail="I could not change the menu and have changed nothing.")


def workflow(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.workflow_change import run
    verb = u["verb"]
    out = run(ctx.out, verb, workflow=_s(u, "workflow") or ctx.ask,
              change=_s(u, "change"), route=_s(u, "route"), reasoning=ctx.reasoning)
    step = from_seam(out, fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")
    if out.get("applied") and out.get("page_refused"):
        # The workflow landed and its screen did not: a finding the loop can
        # act on (`write_page_code` naming the workflow), not a success.
        step.finding = (f"{out.get('name')} ({out.get('workflow')}) is added and runs, but "
                        f"{out.get('start_route') or 'its screen'} does not offer it yet: "
                        f"{str(out['page_refused'])[:400]} — change the page with `write_page_code`, "
                        f"naming workflows for {out.get('name')}.")
    return step


def tenancy(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.tenancy_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def mobile(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.mobile_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def seo(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.seo_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def sign_in(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.sign_in_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def email_design(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.email_design_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail="I could not change how the emails look and have changed nothing.")


def payment(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.payment_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def set_up_payments(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.payments_setup import run
    return from_seam(run(ctx.out, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail="I could not set up the app's payments and have changed nothing.")


def audit(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.audit_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def domain(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.domain_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, domain=_s(u, "domain"), change=ctx.ask, reasoning=ctx.reasoning),
                     fail="I could not do that with the app's address, and have changed nothing.")


def webhook(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.webhook_change import run
    return from_seam(run(ctx.out, integration=_s(u, "integration") or ctx.ask, change=_s(u, "change") or ctx.ask,
                         reasoning=ctx.reasoning),
                     fail="I could not let that system call the application, and have changed nothing.")


def schedule(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.schedule_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, workflow=_s(u, "workflow") or ctx.ask, change=_s(u, "change") or ctx.ask,
                         reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def access(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.access_change import run
    return from_seam(run(ctx.out, _s(u, "change") or ctx.ask, reasoning=ctx.reasoning),
                     fail="I could not change who may do what, and have changed nothing.")


def rule(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.rule_change import run
    verb = u["verb"]
    return from_seam(run(ctx.out, verb, rule=_s(u, "rule") or ctx.ask, change=_s(u, "change"),
                         reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def _rule_and_flow(ctx: Ctx, u: dict):
    """The rule and the workflow a link verb names, found the way the Rules tab
    and `reads.rule_links` find them (id or name, any case)."""
    from services import rule_links as L
    from services.blueprint.service import BlueprintService
    doc = BlueprintService.load(output_dir=ctx.out).doc
    rref, wref = _s(u, "rule").strip().lower(), _s(u, "workflow").strip().lower()
    rules, flows = L._live(doc.get("businessRules")), L._live(doc.get("workflows"))
    pick = lambda items, ref: next((x for x in items if ref in (str(x.get("id")).lower(), str(x.get("name") or "").lower())), None) \
        or next((x for x in items if ref and ref in str(x.get("name") or "").lower()), None)  # noqa: E731
    return doc, pick(rules, rref), pick(flows, wref), rules, flows


#: The person's go-ahead to take a workflow's own, different check out.
_REPLACE_OLD_CHECK = re.compile(r"\b(replace|instead of|take (?:it|that|the old check) out|remove the old check|"
                                r"drop the old check|use (?:only )?the rule instead)\b", re.I)


def link_rule(ctx: Ctx, u: dict) -> Outcome:
    """\"Connect the deposit rule to Book a room\": the rule is often
    linked already — every workflow step that saves its record checks it — and
    that is said, with the step. A workflow's own check that no longer matches
    the rule is handed to the rule. Otherwise the rule becomes an extra check
    step at the start of the workflow (the Business Rules tab's "Check it
    earlier in a workflow"), which stops the workflow with the rule's message."""
    from services import business_rules as rules_svc
    from services import rule_links as L
    doc, rule, flow, rules, flows = _rule_and_flow(ctx, u)
    if rule is None:
        return Outcome(status="needs_user", said="Which rule? The rules are: "
                       + "; ".join(f"“{r.get('name')}”" for r in rules) + ".")
    if flow is None:
        return Outcome(status="needs_user", said="Which workflow? The workflows are: "
                       + "; ".join(f"“{w.get('name')}”" for w in flows) + ".")
    name, wname = rule.get("name"), flow.get("name")
    if rule.get("enabled") is False:
        return Outcome(status="needs_user", said=f"“{name}” is turned off, so no workflow uses it. "
                       "Turn it on first (Business Rules tab, or ask me to turn it on).")
    if rule.get("kind") not in ("condition_action", "decision_table"):
        return Outcome(status="needs_user", said=f"“{name}” is a written note the app does not check, so it "
                       "cannot be used in a workflow yet. Ask me to make it a real rule first.")
    here = [x for x in L.links(doc, rule) if x["workflow"] == str(flow.get("id"))]
    copies = [c for c in L.stale(doc, L.review_all(doc, timeout=rules_svc.TAB_LAB_TIMEOUT))
              if c["rule"] == str(rule["id"]) and c["workflow"] == str(flow.get("id"))]
    try:
        # THE PERSON'S OWN WORDS, THIS TURN. The planner's `change` slot is
        # the model's reading of them: a check it took to mean "replace" would
        # have taken out a stricter check nobody asked to lose (PR #29 review).
        if copies and not _REPLACE_OLD_CHECK.search(ctx.message or ""):
            # Never taken out unasked: the old check may be the stricter one
            # (PR #29 review: an "amount < 10000" limit went, said only after).
            c = copies[0]
            from services.rule_links import differs_said
            why = (f" I can't compare the two, because {c['unproven']}." if c.get("unproven") else
                   f" For example, with {differs_said(c['differs'])} they don't agree." if c.get("differs") else "")
            return Outcome(status="needs_user", said=(
                f"{wname} has its own older check, “{c['stepName']}” ({c['expression']}), that is not the same as "
                f"“{name}” ({rule.get('when')}).{why} Both are checked now. If the rule says everything that check "
                f"should, say “replace the old check in {wname} with the rule”, or press “Use this rule in {wname} "
                "instead” in the Business Rules tab. Otherwise I leave it as it is."))
        if copies:
            c = copies[0]
            rules_svc.follow_rule(ctx.out, str(rule["id"]), workflow=str(flow["id"]), step=str(c["step"]),
                                  actor="Smith", in_turn=True)
            return Outcome(status="resolved", said=(
                f"Done. {wname} had its own older check, “{c['stepName']}” ({c['expression']}), that did not match "
                f"“{name}”. I took it out, so {wname} now follows the rule itself"
                + (f" — at “{here[0]['stepName']}”, every time it saves." if here else ".")))
        if here and here[0]["touches"]:
            return Outcome(status="resolved", said=(
                f"“{name}” is already linked to {wname}: your app checks it automatically at the step "
                f"“{here[0]['stepName']}”, every time it saves "
                + ("a new " if here[0]["event"] == "create" else "a change to ")
                + f"{(L._entities(doc).get(str(rule.get('entity'))) or {}).get('name', 'record').lower()}. "
                "Nothing to connect — you can see it in the Business Rules tab under “Where this rule is used”, "
                "and on that step in the Workflows tab."))
        if not L.can_stop(rule) and rule.get("kind") == "condition_action":
            return Outcome(status="needs_user", said=(
                f"“{name}” only fills in values, and it already does that every time a workflow saves the record"
                + (f" — including in {wname}." if here else
                   f". It only acts when " + ("a new record is added" if L.rule_events(rule) == ("create",) else
                                             "a record is changed" if L.rule_events(rule) == ("update",) else "a record is saved")
                   + f", and {wname} never does that, so there is nothing for it to do there.")))
        out = rules_svc.attach(ctx.out, str(rule["id"]), workflow=str(flow["id"]), after=None,
                               on_refusal="stop", actor="Smith", in_turn=True)
    except rules_svc.RuleError as exc:
        return Outcome(status="needs_user", said=str(exc))
    return Outcome(status="resolved", said=(
        f"Done. {wname} now checks “{name}” as its first step: if the rule is not met, the workflow stops and "
        f"shows the rule's message. (Version {out.get('version')}.)"
        + (" It was also checked when the workflow saves; now it is checked before anything else happens too." if here else "")))


def unlink_rule(ctx: Ctx, u: dict) -> Outcome:
    """Take a rule's extra check step out of a workflow. The automatic check
    when the workflow saves the rule's record is the rule itself — it goes only
    when the rule is turned off or deleted, and that is said."""
    from services import business_rules as rules_svc
    from services import rule_links as L
    doc, rule, flow, rules, flows = _rule_and_flow(ctx, u)
    if rule is None or flow is None:
        return Outcome(status="needs_user", said="Which rule and which workflow? The rules: "
                       + "; ".join(f"“{r.get('name')}”" for r in rules) + ". The workflows: "
                       + "; ".join(f"“{w.get('name')}”" for w in flows) + ".")
    has_step = any(s.get("type") == "decision" and str((s.get("config") or {}).get("rule")) == str(rule["id"])
                   for s in flow.get("steps") or [] if isinstance(s, dict))
    auto = [x for x in L.links(doc, rule) if x["workflow"] == str(flow.get("id"))]
    if not has_step:
        if auto:
            return Outcome(status="needs_user", said=(
                f"{flow.get('name')} has no extra check step for “{rule.get('name')}”. It checks the rule "
                f"automatically at “{auto[0]['stepName']}” because that step saves the record the rule is about; "
                "that stays as long as the rule is on. To stop it everywhere, turn the rule off; to stop it only "
                "on new records or only on changes, change when the rule applies."))
        return Outcome(status="resolved", said=f"{flow.get('name')} does not use “{rule.get('name')}” — nothing to remove.")
    try:
        out = rules_svc.detach(ctx.out, str(rule["id"]), workflow=str(flow["id"]), actor="Smith", in_turn=True)
    except rules_svc.RuleError as exc:
        return Outcome(status="needs_user", said=str(exc))
    return Outcome(status="resolved", said=(
        f"Done. I removed the extra check of “{rule.get('name')}” from {flow.get('name')} (version {out.get('version')})."
        + (f" The rule is still checked automatically at “{auto[0]['stepName']}” when it saves." if auto else "")))


def entity(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.entity_change import consequences, run
    verb = u["verb"]
    ref = _s(u, "entity") or ctx.ask
    if verb == "remove_entity":
        said = consequences(ctx.doc(), ref)
        takes: list[str] = []
        if said.get("found"):
            if said["pages"]:
                takes.append(f"{len(said['pages'])} screen(s) — {', '.join(said['pages'])} — "
                             "retired and taken off the menu")
            if said["workflows"]:
                takes.append(f"{len(said['workflows'])} automatic process(es) — "
                             f"{', '.join(said['workflows'])} — stopped, and their buttons "
                             "taken off every screen")
            if said["pointing"]:
                takes.append("records that point at it: " + ", ".join(said["pointing"]))
        gate = confirm_cascade(ctx, "remove_entity", ref, takes)
        if gate is not None:
            return gate
    return from_seam(run(ctx.out, verb, entity=ref, reasoning=ctx.reasoning),
                     fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def definition(ctx: Ctx, u: dict) -> Outcome:
    """Fields, requirements, product, APIs and integrations."""
    verb = u["verb"]
    if verb in ("rename_field", "remove_field"):
        from services.smith.field_change import run
        out = run(ctx.out, verb, entity=_s(u, "entity"), field=_field_name(u),
                  new_value=_s(u, "new_value"), reasoning=ctx.reasoning)
    else:
        from services.smith.definition_change import run
        text = {"add_requirement": "requirement", "edit_requirement": "requirement",
                "remove_requirement": "requirement", "add_api": "api", "remove_api": "api",
                "add_integration": "integration", "remove_integration": "integration",
                "edit_product": "change"}.get(verb, "")
        out = run(ctx.out, verb, text=_s(u, text) or ctx.ask, change=_s(u, "change"),
                  reasoning=ctx.reasoning)
    return from_seam(out, fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")


def remove_field(ctx: Ctx, u: dict) -> Outcome:
    """A column's data is the one thing undo does not bring back, so it is
    named before it goes, with everywhere the box is used."""
    from services.smith.field_change import consequences
    ent, name = _s(u, "entity"), _field_name(u)
    said = consequences(ctx.doc(), ent, name)
    takes: list[str] = []
    if said.get("found"):
        takes = ["everything written in it so far, which cannot be brought back"]
        if said["used"]:
            takes.append("it comes off " + ", ".join(said["used"]))
        if said["rules"]:
            takes.append("rules that check it are retired: " + ", ".join(said["rules"]))
        if said["workflows"]:
            takes.append("processes that use it are re-authored: " + ", ".join(said["workflows"]))
    gate = confirm_cascade(ctx, "remove_field", f"{ent}.{name}", takes)
    return gate if gate is not None else definition(ctx, u)


def add_field(ctx: Ctx, u: dict) -> Outcome:
    ent = _s(u, "entity")
    f = u.get("field") if isinstance(u.get("field"), dict) else {}
    name = str(f.get("name") or "").strip()
    if not ent or not name:
        return Outcome(status="asked",
                       said="Which record should it go on, and what should the box be called?")
    t = str(f.get("type") or "string").lower().strip()
    bp_type = ({"text": "string", "varchar": "string", "str": "string", "int": "integer",
                "integer": "integer", "number": "integer", "decimal": "decimal",
                "numeric": "decimal", "float": "decimal", "money": "decimal", "bool": "boolean",
                "boolean": "boolean", "date": "date", "datetime": "timestamp",
                "timestamp": "timestamp",
                # A picture is an image; any other stored file is a file —
                # both are uploaded from the form and kept as the stored id.
                "photo": "image", "picture": "image", "img": "image",
                "document": "file", "attachment": "file", "pdf": "file", "upload": "file",
                "doc": "file"}.get(t, t)) or "string"
    if not (Path(ctx.out) / ".forge" / "blueprint" / "current.json").exists():
        from services.fix_applier import _apply_add_field
        out = _apply_add_field(ctx.out, {"proposedFix": {"seam": "add_field",
                                                          "patch": {"entity": ent, "field": f}}}, git=False)
        if not out.get("applied"):
            return Outcome(status="needs_user",
                           said=str(out.get("reason") or f"I could not add {name!r} to {ent}."))
        touched = [c["path"] for c in (out.get("changes") or []) if c.get("path")]
        return Outcome(status="resolved", touched=touched,
                       said=(f"Added **{name}** to **{ent}** — a {bp_type} box, optional, so records "
                             "that already exist simply have it empty and nothing is rebuilt"
                             + (f". Updated: {', '.join(touched[:6])}." if touched else ".")
                             + " Say which screen should show it and I will put it there."))
    try:
        from services.blueprint.service import BlueprintService
        from services.smith import field_change as fc
        from services.smith.section_change import SectionChangeError
        svc = BlueprintService.load(output_dir=ctx.out)
        app_root = Path(ctx.out) / "app"
        if not (app_root / "src").exists():
            app_root = Path(ctx.out)
        try:
            out = fc.add_field(svc, ent, {"name": name, "type": bp_type,
                                          "label": str(f.get("label") or "")},
                               app_root=str(app_root), reasoning=ctx.reasoning)
        except SectionChangeError as exc:
            return Outcome(status="needs_user", said=str(exc), finding=str(exc))
    except Exception as exc:  # noqa: BLE001 — a turn degrades, it does not crash
        logger.exception("add_field failed for %s.%s", ent, name)
        return Outcome(status="needs_user", said=f"I could not add {name!r} to {ent}: {exc}")
    return Outcome(status="resolved", said=fc.summary_of("add_field", out),
                   touched=list(out.get("edited_paths") or []))


# --------------------------------------------------------------------------- #
# Screens
# --------------------------------------------------------------------------- #

def compose(ctx: Ctx, u: dict) -> Outcome:
    """Compose a screen, or add sections to one — `compose.run`, the one entry
    the tool and the verb share. The composer's refusal is a finding: "did not
    compile: TS2322" is the compiler speaking, and a loop that can read the
    code gets to brief the engineer again."""
    from services.smith.compose import run
    verb, route = u["verb"], _s(u, "route")
    change = _s(u, "change")
    request = f"{change}\n\n(In their words: \"{ctx.ask}\")" if change else ctx.ask
    out = run(ctx.out, verb, route=route, widgets=[str(w) for w in (u.get("widgets") or [])],
              request=request, reasoning=ctx.reasoning, entity=_s(u, "entity"))
    if not out.get("applied"):
        reason = str(out.get("reason") or f"I could not {verb.replace('_', ' ')} {route} "
                                          "and have changed nothing.")
        return Outcome(status="needs_user", said=reason, finding=f"{route} was not changed: {reason}")
    touched = list(out.get("edited_paths") or [])
    missing = [str(m) for m in (out.get("missing") or [])]
    if missing:
        return Outcome(
            status="needs_user", touched=touched,
            said=("I changed **" + route + "**, but the new screen does not show what you "
                  "asked for:\n" + "\n".join(f"- {m}" for m in missing)
                  + "\n\nIf it is a field of the record, ask me to add the field to the "
                    "entity and I will put it on the form directly. Otherwise say what it "
                    "should contain and I will compose the screen again."),
            finding=(f"{route} was composed, but the code does not draw: {', '.join(missing)}. "
                     "The page changed; what was asked for is not on it. Either the missing "
                     "thing is a field the record does not have — add it — or the page must "
                     "be composed again saying what it should contain."))
    return Outcome(status="resolved", touched=touched,
                   said=(str(out.get("diff_summary") or f"I updated {route}.")
                         + (f"\n\nUpdated: {', '.join(touched[:6])}." if touched else "")))


def screen(ctx: Ctx, u: dict) -> Outcome:
    """What a screen holds — its sections — added, changed, taken off,
    reordered, moved, folded together or split out (`screen_change.run`).
    A change that takes something with it waits for a yes; what did not
    follow (a page's code refused, an action left without a process) is a
    finding the loop finishes."""
    from services.smith.screen_change import consequences, run
    verb = u["verb"]
    args = {"route": _s(u, "route"), "section": _s(u, "section"), "to_route": _s(u, "to_route"),
            "from_route": _s(u, "from_route"), "new_route": _s(u, "new_route")}
    takes = consequences(ctx.doc(), verb, **args)
    gate = confirm_cascade(ctx, verb, f"{args['route']}#{args['section'] or args['from_route']}", takes)
    if gate is not None:
        return gate
    out = run(ctx.out, verb, new_section=u.get("new_section"), settings=u.get("set"), order=u.get("order"),
              request=ctx.ask, reasoning=ctx.reasoning, **args)
    step = from_seam(out, fail=f"I could not {verb.replace('_', ' ')} and have changed nothing.")
    left = [str(x) for x in out.get("left") or []]
    if out.get("applied") and left:
        step.finding = ("The screen's sections changed, but not everything followed:\n"
                        + "\n".join(f"- {x}" for x in left))
    return step


def remove_page(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.page_change import consequences, run, why_not
    route = _s(u, "route")
    doc = ctx.doc()
    why = why_not(doc, route)
    if why:
        return Outcome(status="needs_user", said=why)
    said = consequences(doc, route)
    takes: list[str] = []
    if said.get("found"):
        if said["menu"]:
            takes.append("it comes off the menu (" + ", ".join(said["menu"]) + ")")
        if said["links"]:
            takes.append(f"{len(said['links'])} link(s) to it come off other screens: "
                         + ", ".join(said["links"][:6]))
        if said["landing"]:
            takes.append("the application stops opening on it, and opens on whatever the "
                         "menu leads with instead")
        if said["launches"]:
            takes.append("processes started from it lose the screen they start from: "
                         + ", ".join(said["launches"]))
        if said["widgets"]:
            takes.append(f"{said['widgets']} widget(s) on it are retired with it")
    gate = confirm_cascade(ctx, "remove_page", route, takes)
    if gate is not None:
        return gate
    return from_seam(run(ctx.out, route=route, reasoning=ctx.reasoning),
                     ok="Removed the screen.",
                     fail="I could not remove that screen and have changed nothing.")


def tree_edit(ctx: Ctx, u: dict) -> Outcome:
    """`rename`, `remove`, `reorder`: a label on a layout page, proved by git.

    A coded page is changed as code — the tree edit changes nothing on screen
    there — so it goes to the composer with the ask as its brief. On a layout
    page the move edits the tree by label and the checks at the bottom ask git
    what actually changed, never the move: the diff must mention the label and
    touch the screen that was named, and no guard that passed may now fail.
    Each of those is a finding.
    """
    verb = u["verb"]
    if verb == "remove":
        u = {**u, "new_value": ""}
    target, label = _s(u, "target_file"), _s(u, "element_label")
    doc = ctx.doc()

    if target:
        from services.smith.compose import _page_for_route, code_row
        coded = _page_for_route(doc, target)
        if coded is not None and code_row(doc, str(coded.get("id"))) is not None:
            return compose(ctx, {**u, "verb": "compose_route", "route": coded.get("route")})
    if verb == "reorder":
        from services.smith.limits import answer
        said, options = answer(verb, u, doc)
        return Outcome(status="needs_user", said=said, options=options)
    if not target:
        from services.smith.slot_options import options_for
        return Outcome(status="asked", said="Which screen?", options=options_for("route", doc))

    if label:
        from services.smith.labels import collect, describe, normalise, resolve
        found = resolve(doc, label, target)
        if found.get("candidates"):
            return Outcome(status="asked",
                           said=f"There is more than one “{label}”. Which one did you mean?",
                           options=[describe(c) for c in found["candidates"]][:5])
        if found.get("text"):
            if found["text"] != label:
                u, label = {**u, "element_label": found["text"]}, found["text"]
        else:
            want = normalise(target)
            on_screen = [c["text"] for c in collect(doc)
                         if want and want in (normalise(c.get("route") or ""),
                                              normalise(c.get("page") or ""))][:5]
            if on_screen:
                return Outcome(status="asked", options=on_screen,
                               said=(f"I could not find “{label}” on {target}, so I have "
                                     "changed nothing. Is it one of these?"))

    if ctx.move is None:
        return Outcome(status="needs_user", said="No tree editor is wired for this project.")
    baseline = snapshot_baseline(ctx.out, guards_fn=ctx.guards)
    move = ctx.move(u, ctx.out)
    if move is None:
        return Outcome(status="no_op",
                       said=(f"I looked for “{label}” in {target} and could not find it, so I "
                             "have changed nothing rather than editing the nearest thing. If it "
                             "is there under different wording, tell me the exact text."))

    modified_now = set(git_status_modified(ctx.out))
    baseline_tree = baseline.get("tree") or {}
    touched = sorted((modified_now - set(baseline.get("status") or []))
                     | set(tree_changes(ctx.out, baseline_tree)))
    if not touched:
        return Outcome(
            status="needs_user",
            said=(f"I tried the move `{move.move_name}` but nothing actually changed on disk. "
                  "Something short-circuited before the write."),
            options=["retry with a different approach", "leave it and I'll come back later"],
            finding=(f"The move `{move.move_name}` ran and the working tree is unchanged: "
                     "nothing was written. Whatever it was told to edit, it did not find."))
    diff = git_diff_lines(ctx.out, touched) + tree_diff_lines(ctx.out, baseline_tree, touched)
    summary = _diff_summary_line(touched, diff)
    lower = {p.lower() for p in touched}
    if not any(target.lower() in p or p in target.lower() for p in lower):
        return Outcome(
            status="needs_user", touched=touched, diff_summary=summary,
            said=f"I edited {touched} but you asked about `{target}`. That's the wrong file.",
            options=["retry against the correct file", "roll back and try again", "keep this edit anyway"],
            finding=(f"git says the edit landed on {touched}, not on `{target}`, which is what "
                     "was named. The wrong thing was edited — the ask may be right and the "
                     "target wrong."))
    if label and label.lower() not in diff.lower():
        return Outcome(
            status="needs_user", touched=touched, diff_summary=summary,
            said=f"I edited `{target}` but the diff doesn't touch anything labeled '{label}'.",
            options=["retry — target the correct element", "roll back and try again", "keep this edit anyway"],
            finding=(f"`{target}` was edited, but the diff mentions nothing labelled '{label}' — "
                     "something nearby was changed instead. That label may not be what the "
                     "thing is actually called."))
    new_failures = guard_delta(baseline.get("guards"), ctx.guards(ctx.out) or [])
    if new_failures:
        broke = "; ".join(f"{f.get('guard') or '?'}: {f.get('message') or '?'}" for f in new_failures[:3])
        return Outcome(
            status="needs_user", touched=touched, diff_summary=summary,
            said=f"The edit landed on `{target}` but broke {len(new_failures)} guard(s): {broke}.",
            options=["retry with the guard feedback", "roll back this edit", "keep it — I'll deal with the guards later"],
            finding=(f"The edit landed on `{target}` and broke {len(new_failures)} guard(s) that "
                     f"passed before it: {broke}."))

    from services.smith_blueprint import Blueprint
    bp = Blueprint.load(project_id=ctx.project_id, output_dir=ctx.out)
    bp.append_change_log(
        at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        user_ask=ctx.message, smith_move=move.move_name, diff_summary=summary,
        verified_by=["git status", "git diff", "guard delta empty"],
        why=_s(u, "desired_behavior") or "matches user ask", source="smith")
    bp.save()
    new_text = _s(u, "new_value")
    if label and new_text:
        said = f"Done — **{label}** on {target} now says **{new_text}**."
    elif label:
        said = f"Done — **{label}** is off {target}, and the screen no longer offers what it did."
    else:
        was, now = _s(u, "current_behavior"), _s(u, "desired_behavior")
        said = f"Done — {target}: {was} → {now}." if was and now else f"Done — {target} has been changed."
    return Outcome(status="resolved", said=said, touched=touched, diff_summary=summary)


# --------------------------------------------------------------------------- #
# Outside services and designs
# --------------------------------------------------------------------------- #

def connect_service(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.connect_service import run
    return from_seam(run(ctx.out, service=_s(u, "integration"), reasoning=ctx.reasoning),
                     fail="I could not connect that and have changed nothing.")


def disconnect_design(ctx: Ctx, u: dict) -> Outcome:
    from services.blueprint.service import BlueprintService
    from services.smith.design_disconnect import disconnect_and_recompose, which
    # ONE DESIGN OF SEVERAL, BY ITS ID OR ITS LINK. With more than one
    # connected and neither named, the person is asked which — dropping every
    # design when they meant one would undo screens they still want drawn.
    said = " ".join(str(x) for x in (ctx.message, _s(u, "figma_url"), _s(u, "uxpilot_ref")) if x)
    source, sources = which(BlueprintService.load(output_dir=str(ctx.out)), said)
    everything = bool(re.search(r"\b(all|every|both)\b", str(ctx.message or ""), re.I))
    if not source and len(sources) > 1 and not everything:
        return Outcome(status="asked", options=[
            f"{s['id']} — {s.get('name') or s.get('url') or s.get('fileKey')}" for s in sources
        ] + ["All of them"], said="This application holds " + str(len(sources)) + " designs. "
             "Which should I disconnect?")
    out = disconnect_and_recompose(ctx.out, ctx.message, reasoning=ctx.reasoning,
                                   source="" if everything else source)
    if not out.get("applied"):
        return Outcome(status="no_op", said=str(out.get("reason") or "No design is connected."))
    sources = ", ".join(out.get("sources") or []) or "the design"
    said = (f"Disconnected {sources}. {len(out.get('unbound') or [])} screen(s) no longer build "
            f"from a frame; {len(out.get('completed') or [])} step(s) re-ran to compose them "
            "from the component library.")
    if out.get("failed"):
        said += f" These did not finish: {', '.join(out['failed'])}."
    return Outcome(status="resolved", said=said,
                   diff_summary=(f"version {out.get('version')}: design disconnected, "
                                 f"{out.get('dropped_layouts', 0)} drawn layout(s) retired"))


_SCOPE_QUESTION = ("Before I pull it in — is this design the SPECIFICATION or a REFERENCE?\n\n"
                   "• Specification: I build exactly the screens on it and nothing else.\n"
                   "• Reference: the screens become requirements and the design language, "
                   "and the application is built around them — usually more pages than "
                   "designs.\n\nSay “specification” or “reference”.")


def connect_figma(ctx: Ctx, u: dict) -> Outcome:
    """Smith never asks for the token — a variable NAME, which is not a secret."""
    from services.figma.url import parse
    from services.smith.figma_connect import FigmaConnectError, connect
    from services.smith.understand_ask import _design_scope
    url, token_env = _s(u, "figma_url"), _s(u, "token_env")
    if not url:
        return Outcome(status="asked", said="Which Figma file? Paste the link from Figma's Share "
                                            "dialog and I'll pull the screens and tokens out of it.")
    # NO TOKEN QUESTION. The organisation's Figma token, from Settings →
    # Integrations, is used whatever `token_env` names; with none set, the
    # connect says where to add it (`figma.integrations.token_resolver`).
    if parse(url) is None:
        return Outcome(status="needs_user", said=(
            f"That does not look like a Figma URL: {url!r}. I need the link from Figma's Share "
            "dialog, like https://figma.com/design/<key>/<name>?node-id=1-2"))
    # THE ANSWER IS THE PERSON'S, SO IT IS READ FROM WHAT THEY TYPED. The
    # question offers two words; asked on forge-v3 (Tentoro, 2026-10-22), the
    # person said "Specification" four times and was asked four times: the
    # loop re-ran this verb with the link and the variable name and nothing
    # else, because only the call's own fields were ever read.
    treat_as = _design_scope(u.get("treat_as")) or _design_scope(ctx.message)
    if not treat_as:
        # ASKED ONCE, BECAUSE THE TWO ANSWERS BUILD DIFFERENT APPLICATIONS — and
        # the question says what each costs: "specification" quietly means no
        # sign-in and no create forms, and that belongs in the question, not
        # in the built app.
        return Outcome(status="asked", options=["Specification", "Reference"], said=(
            "Before I pull it in — is this design the SPECIFICATION or a REFERENCE?\n\n"
            "• Specification: I build exactly the screens you drew and nothing else. No "
            "sign-in, no lists behind the numbers, no forms to create what they show, "
            "unless they are in the file.\n"
            "• Reference: the screens become requirements and the design language, and "
            "the application is built around them — usually more pages than frames.\n\n"
            "Say “specification” or “reference”."))
    # A NEW APP HAS NO BLUEPRINT YET, AND THE DESIGN COMES FIRST. "Import a
    # design" opens with this verb, before any definition; the read loaded a
    # Blueprint that did not exist and the person was told only
    # "FileNotFoundError" (DITANS, 2026-10-29). The app is made here as the
    # definition makes it (where people use it is asked first), but nothing
    # is run: the definition that follows is written against the design.
    if not (Path(ctx.out) / ".forge" / "blueprint" / "current.json").is_file():
        from services.blueprint.service import BlueprintService
        from services.smith import brief as brief_mod
        from services.smith4.definition import platform_question, settle_platform

        if settle_platform(ctx) is None:
            question = platform_question(ctx)
            return Outcome(status="needs_user", said=question, finding=question)
        BlueprintService.create(output_dir=ctx.out, app_id=Path(ctx.out).name, name=ctx.app_name or "Application",
                                domain="unknown", description=brief_mod.brief_from(ctx.history, ctx.message))
    try:
        # A LARGE FILE TAKES MINUTES; SAY HOW FAR IT HAS GOT.
        from services.llm_client import tell

        def _progress(read: int, total: int) -> None:
            if total > 40:
                tell(ctx.reasoning, f"Read {read} of {total} screens from Figma", "step")

        out = connect(ctx.out, figma_url=url, token_env=token_env, treat_as=treat_as,
                      progress=_progress)
    except FigmaConnectError as exc:
        return Outcome(status="needs_user", said=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("figma connect failed for %s", ctx.out)
        return Outcome(status="needs_user", said=f"I could not read that Figma file: {type(exc).__name__}.")
    return Outcome(status="resolved", said=out["summary"])


def connect_uxpilot(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.understand_ask import _design_scope
    from services.smith.uxpilot_connect import UxPilotConnectError, connect
    from services.uxpilot.url import parse
    ref, key_env = _s(u, "uxpilot_ref"), _s(u, "key_env")
    if not ref:
        return Outcome(status="asked", said="Which UX Pilot page? Paste the page's URL or its id "
                                            "and I'll pull the designs and theme out of it.")
    if not key_env:
        return Outcome(status="asked", said=(
            "Which environment variable holds your UX Pilot API key? I need the NAME — "
            "`UXPILOT_API_KEY`, for example — not the key itself. Anything you type here is "
            "written to the conversation log, so a credential must not go in it; add it under "
            "Settings → Integrations → UX Pilot and tell me what it is called."))
    if parse(ref) is None:
        return Outcome(status="needs_user", said=(
            f"That does not look like a UX Pilot page: {ref!r}. I need the page id, or the "
            "page's URL from UX Pilot."))
    treat_as = _design_scope(u.get("treat_as")) or _design_scope(ctx.message)
    if not treat_as:
        return Outcome(status="asked", said=_SCOPE_QUESTION, options=["Specification", "Reference"])
    try:
        out = connect(ctx.out, uxpilot_ref=ref, key_env=key_env, treat_as=treat_as)
    except UxPilotConnectError as exc:
        return Outcome(status="needs_user", said=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("uxpilot connect failed for %s", ctx.out)
        return Outcome(status="needs_user", said=f"I could not read that UX Pilot page: {type(exc).__name__}.")
    return Outcome(status="resolved", said=out["summary"])


# --------------------------------------------------------------------------- #
# The application as a whole; people; records; what happened
# --------------------------------------------------------------------------- #

def revert(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.revert import run
    return from_seam(run(ctx.out, reasoning=ctx.reasoning), ok="Undone.", fail="I could not undo that.")


def sync_app(ctx: Ctx, u: dict) -> Outcome:
    """The application written out again from its definition (`sync_app`)."""
    from services.smith.sync_app import run
    return from_seam(run(ctx.out, reasoning=ctx.reasoning), ok="The application is back in step.",
                     fail="I could not bring the application back in step with its definition.")


def refresh_sample_data(ctx: Ctx, u: dict) -> Outcome:
    """A record type's sample records re-authored and replaced (`refresh_sample_data`)."""
    from services.smith.sample_data import run
    out = run(ctx.out, entity=_s(u, "entity"), change=_s(u, "change") or ctx.ask, reasoning=ctx.reasoning)
    return from_seam(out, ok="The sample records are rewritten.",
                     fail="I could not rewrite the sample records.")


def guide(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.handover import run, summary_of
    out = run(ctx.out, app_root=str(Path(ctx.out) / "app"), reasoning=ctx.reasoning)
    if not out.get("applied"):
        return Outcome(status="needs_user", said=str(out.get("reason") or "I could not write the guide."))
    return Outcome(status="resolved", said=summary_of(out), touched=list(out.get("edited_paths") or []))


def spend(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.spend import run
    out = run(ctx.out, reasoning=ctx.reasoning)
    if not out.get("applied"):
        return Outcome(status="needs_user", said=str(out.get("reason") or "I could not read what this has cost."))
    return Outcome(status="resolved", said=str(out.get("diff_summary") or ""))


def import_data(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.data_import import run
    return from_seam(run(ctx.out, _s(u, "entity"), message=ctx.message, reasoning=ctx.reasoning),
                     ok="Loaded.", fail="I could not load that and nothing has been written.")


def export_data(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.data_export import run
    out = run(ctx.out, _s(u, "entity"), project_id=str(ctx.project_id or ""), reasoning=ctx.reasoning)
    if not out.get("applied"):
        return Outcome(status="needs_user", said=str(out.get("reason") or "I could not produce that file."))
    return Outcome(status="no_op", said=str(out.get("diff_summary") or "Exported."))


def accounts(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.accounts import run
    return from_seam(run(ctx.out, u["verb"], email=_s(u, "email"), person=_s(u, "person"),
                         name=_s(u, "person_name"), role=_s(u, "role"), reasoning=ctx.reasoning),
                     fail="I could not change that login, and have changed nothing.")


def incident(ctx: Ctx, u: dict) -> Outcome:
    from services.incident_ledger import KIND_CRASH, KIND_SLOW
    from services.smith.incidents import run
    out = run(ctx.out, kind=KIND_SLOW if u["verb"] == "explain_slowness" else KIND_CRASH)
    if out.get("reported") == 0:
        # NO REPORT IS NOT "IT WORKS". "Not able to add food and beverages as
        # admin" was answered with three paragraphs on how crash reports
        # reach Smith and a "Verify & fix" chip (F&B, 2026-10-01). The loop
        # hears it and tries what they said does not work.
        return Outcome(status="no_op", finding=(
            "No failures have been reported by the running app — which does not mean it "
            "works. Try what they said does not work (`try_workflow` with what they "
            "entered, `open_page` as their role) and see what happens."))
    return Outcome(status="needs_user", said=str(out.get("answer") or ""),
                   options=list(out.get("options") or []))


def records_out(ctx: Ctx, u: dict) -> Outcome:
    from services.smith.records_out import run
    out = run(ctx.out, str(ctx.project_id), kind="backup" if u["verb"] == "back_up" else "export",
              entity=_s(u, "entity"), reasoning=ctx.reasoning)
    if not out.get("applied"):
        return Outcome(status="needs_user",
                       said=str(out.get("reason") or "I could not get the records out of this application."))
    return Outcome(status="resolved", said=str(out.get("diff_summary") or ""))


def save_as_template(ctx: Ctx, u: dict) -> Outcome:
    """Keep this application as a template for the organisation. Writes
    nothing in the application itself; the template is a copy of its
    definition (see `services.project_templates`)."""
    from services import project_templates as templates
    facts = templates.project_facts(str(ctx.project_id))
    if not facts:
        return Outcome(status="needs_user", said=(
            "I could not find which organisation this project belongs to, so I have not saved "
            "a template. Use “Save as template” at the top of the project instead."))
    # Saved as the person asking — the builder named on the template — and
    # as the app's owner only when the platform runs the turn.
    from services.smith.template_ops import person
    by = person(ctx.user_id) if ctx.user_id else None
    try:
        meta = templates.save(output_dir=ctx.out, org_id=facts["org_id"],
                              created_by=by[0] if by else facts["owner_id"],
                              created_by_name=by[1] if by else facts["owner_name"],
                              source_project_id=str(ctx.project_id),
                              name=_s(u, "new_value") or "")
    except templates.TemplateError as exc:
        return Outcome(status="needs_user", said=str(exc))
    except ValueError as exc:  # BlueprintInvalid
        logger.warning("[smith] save as template: %s", exc)
        return Outcome(status="needs_user", said=(
            "This app's definition has a problem, so I could not save it as a template. Ask me to "
            "check the app, then try again."))
    held = templates.counted((meta.get("summary") or {}).get("counts") or {},
                             ("pages", "entities", "workflows"))
    version = int(meta.get("version") or 1)
    # A DRAFT, NOT A PUBLICATION. Only the person can add the screenshots a
    # reviewer looks at and press Submit, so a chat turn never says the
    # template is in the Gallery — it says how it gets there.
    return Outcome(status="resolved", said=(
        f"Saved “{meta['name']}”" + (f" (version {version})" if version > 1 else "") +
        " to Templates as a private template" + (f" — {held}" if held else "") + ". Anyone in "
        "your organisation can start a new app from it there: the exact same app again, or one "
        "like it. To share it with everyone in the Templates Gallery, "
        f"[submit it for review](/org/{facts['org_id']}/templates?submit={meta['id']}): add "
        "screenshots, and Tentoro reviews it before anyone else can use it. This application "
        "is unchanged."))


def template_status(ctx: Ctx, u: dict) -> Outcome:
    """\"Is my template approved?\", \"what templates do we have?\" — the
    organisation's templates, each in the Templates page's words. Changes nothing."""
    from services import project_templates as templates
    from services.smith.template_ops import status_said
    facts = templates.project_facts(str(ctx.project_id))
    if not facts:
        return Outcome(status="needs_user", said="I could not find which organisation this app belongs to.")
    return Outcome(status="resolved", said=status_said(str(ctx.project_id), facts["org_id"]))


def submit_template(ctx: Ctx, u: dict) -> Outcome:
    """Send this app's template to Tentoro for review, as the Templates page's
    Submit for review does: every check, the reviewers told."""
    from services.smith.template_ops import submit
    said = submit(ctx.out, str(ctx.project_id), user_id=ctx.user_id, name=_s(u, "new_value"))
    sent = said.startswith("Sent ")
    return Outcome(status="resolved" if sent else "needs_user", said=said)


def rebuild(ctx: Ctx, u: dict) -> Outcome:
    """A chat turn cannot start a run itself; a build that stopped short is
    handed back to the router to start again (`follow_up`), with where it
    stopped said first."""
    try:
        from services import run_registry
        dead = run_registry.dead_build(ctx.out)
    except Exception:  # noqa: BLE001 — the ledger is a help, not a gate
        dead = None
    if dead is not None:
        phase = str(dead.get("phase") or "") or "build"
        return Outcome(status="handoff", follow_up=f"run:{phase}", said=(
            run_registry.stopped_line(dead) + " Starting it again from the definition now; what was "
            "already built is kept."))
    stale = ""
    if (Path(ctx.out) / ".forge" / "blueprint" / "current.json").exists():
        try:
            from services.blueprint import approval
            from services.blueprint.service import BlueprintService
            doc = BlueprintService.load(output_dir=ctx.out).doc
            if approval.state_of(doc, "plan") == "stale":
                last = approval.latest(doc, "plan") or {}
                stale = (f"the plan was approved at version {last.get('version', '?')} and the "
                         f"definition is now at version {doc.get('version', '?')} — it has changed "
                         "since and must be reviewed again")
        except Exception:  # noqa: BLE001 — a gate that cannot be read does not block the answer
            logger.exception("could not read the plan gate")
    # WHAT WAS JUST CHANGED IS ALREADY BUILT. "Fix this, rebuild and launch":
    # the fix went into the app as it was made, and this answered with the
    # card to press for a whole rebuild — then, asked "can I republish?", the
    # next turn said yes, the fix is in place (aszjcc2k, 2026-09-27). Both
    # cannot be true; the second was. Say it the first time.
    if ctx.applied:
        return Outcome(status="resolved", said=(
            "That change is already in the application — nothing needs rebuilding. "
            "Launch the preview to try it, or Publish to put it live."))
    if stale:
        return Outcome(status="needs_user", said=(
            f"Not building on the current approval: {stale}. Open the “Definition ready to "
            "review” card above and press “Approve and build” to renew it against the "
            "definition as it now stands; the build then proceeds.\n\nChanges I make "
            "from chat are already in the application as I make them; Publish carries "
            "them live without a rebuild."))
    return Outcome(status="needs_user", said=(
        "Building the whole application is started from the definition, not from chat: open "
        "the “Definition ready to review” card above and press “Approve and build”. That runs "
        "the pages, the data and the workflows, which takes a few minutes.\n\nChanges I "
        "make from chat are already in the application as I make them; Publish carries "
        "them live without a rebuild. I can also change one screen from here — name the "
        "route and I will rebuild that."))


def section_write(ctx: Ctx, u: dict) -> Outcome:
    """The three asks that used to be refused, made through `write_section`.

    `rename_entity`, `change_field_type` and `edit_api` were `limits.py`'s
    honest refusals: each names a change to a section the verb table had no
    seam for. The seam exists now — the loop's `write_section` briefs the
    owning agent — so the verb composes the brief from what was said and the
    outcome is the section's. What the refusal used to warn about (a type
    change loses what is in the box; a rename reaches pages and processes) is
    in the brief, and in the reply, so the loop can follow it up.
    """
    from services.smith import writes
    verb = u["verb"]
    ent, new = _s(u, "entity"), _s(u, "new_value")
    field = _field_name(u)
    if verb == "rename_entity" and ent and new:
        # IN PLACE, NOT RE-AUTHORED (`entity_change.rename_entity`).
        from services.blueprint.service import BlueprintService
        from services.smith.entity_change import rename_entity
        from services.smith.section_change import SectionChangeError
        try:
            svc = BlueprintService.load(output_dir=ctx.out)
        except FileNotFoundError:
            svc = None
        if svc is not None:
            try:
                out = rename_entity(svc, ent, new, app_root=str(Path(ctx.out) / "app"), reasoning=ctx.reasoning)
            except SectionChangeError as exc:
                return Outcome(status="needs_user", said="", finding=f"{ent} was not renamed: {exc}")
            said = (f"{out['old']} is now called {out['name']} — the same record, every field and every row kept."
                    + (f" Rewritten to the new name: {', '.join(out['pages'][:8])}." if out["pages"] else "")
                    + (f" Not yet: {'; '.join(out['notes'][:3])}" if out["notes"] else ""))
            return Outcome(status="resolved", said=said, touched=list(out.get("edited_paths") or []))
    if verb == "rename_entity":
        section, subject = "data.entities", ""
        brief = (f"Rename the record kind **{ent}** to **{new}** — its name and label, and its table "
                 "name where it is derived from the name. Keep its id, every field, every "
                 "relationship and every constraint exactly as they are. Pages, workflows and "
                 f"rules that say \"{ent}\" are separate sections; report them rather than touching them.")
    elif verb == "change_field_type":
        section, subject = "data.entities", ""
        want = _s(u, "change") or _s(u, "field") if not isinstance(u.get("field"), dict) else str((u.get("field") or {}).get("type") or _s(u, "change"))
        brief = (f"Change the type of the field **{field}** on **{ent}** to {want or 'what was asked'}. "
                 "Keep the field's name, label and everything else on the entity. If existing values "
                 "cannot be carried across, say so in the migration rather than silently dropping them.")
    else:  # edit_api
        section, subject = "apis", ""
        brief = (f"Change the endpoint **{_s(u, 'api')}**: {_s(u, 'change') or ctx.ask}. Keep its "
                 "path and method unless the change is to them; keep every other endpoint as it is.")
    out = writes.write_section(ctx.out, section, brief, subject=subject, reasoning=ctx.reasoning)
    said = str(out.get("said") or "")
    if verb == "rename_entity" and out.get("applied") and not out.get("finding"):
        from services.smith.entity_change import consequences
        who = consequences(ctx.doc(), new) or consequences(ctx.doc(), ent)
        rest = [s for s in (who.get("pages") or []) + (who.get("workflows") or []) if s]
        if rest:
            said += (f" Still saying \"{ent}\" and worth a look: " + ", ".join(rest[:8]) + ".")
    return Outcome(status="resolved" if out.get("applied") and not out.get("finding") else "needs_user",
                   said=said, touched=list(out.get("touched") or []),
                   finding=str(out.get("finding") or ""))


def honest_refusal(ctx: Ctx, u: dict) -> Outcome:
    """`limits.answer`: why not, and the nearest thing that works, as chips.
    Only `reorder` on a layout page reaches this now (see `tree_edit`)."""
    from services.smith.limits import answer
    said, options = answer(u["verb"], u, ctx.doc())
    return Outcome(status="needs_user", said=said, options=options)


# --------------------------------------------------------------------------- #
# Shared
# --------------------------------------------------------------------------- #

def confirm_cascade(ctx: Ctx, verb: str, target: str, takes: list[str]) -> Outcome | None:
    """Show what a change takes with it and wait for a yes — or None when the
    yes is already in hand, kept against a fingerprint of THIS operation."""
    from services.smith import confirm
    if not takes:
        return None
    if confirm.granted(ctx.out, ctx.message, verb, target):
        return None
    confirm.remember(ctx.out, confirm.fingerprint(verb, target))
    return Outcome(status="asked", options=[confirm.YES_LABEL, confirm.NO_LABEL],
                   said=("That does not only remove what you named. It also takes:\n"
                         + "\n".join(f"- {c}" for c in takes) + "\n\nShall I go ahead?"))


def _diff_summary_line(paths: list[str], diff: str) -> str:
    n = len(paths)
    if not diff:
        return f"{n} file(s) touched"
    added = diff.count("\n+") - diff.count("\n+++")
    removed = diff.count("\n-") - diff.count("\n---")
    files = ", ".join(paths[:3]) + (f", +{n - 3} more" if n > 3 else "")
    return f"{files} | +{added} -{removed}"


#: verb -> how it is carried out. Compared against `REQUIRED_BY_VERB` by test.
PERFORM: dict[str, Perform] = {
    "rename": tree_edit, "remove": tree_edit, "reorder": tree_edit,
    "restyle": restyle, "set_logo": logo, "remove_logo": logo,
    "edit_navigation": navigation,
    "add_workflow": workflow, "edit_workflow": workflow, "remove_workflow": workflow,
    "set_schedule": schedule, "pause_schedule": schedule, "resume_schedule": schedule,
    "set_deadline": schedule, "run_now": schedule,
    "add_webhook": webhook,
    "connect_domain": domain, "remove_domain": domain, "domain_status": domain, "rename_app_address": domain, "add_dns_records": domain, "give_organisations_addresses": domain,
    "show_audit": audit, "export_audit": audit, "verify_audit": audit, "edit_audit": audit,
    "refund": payment, "set_currency": payment, "set_up_payments": set_up_payments,
    "add_organisation": tenancy, "move_login": tenancy,
    "set_sign_in_method": sign_in, "map_sso_roles": sign_in, "restrict_sign_in_domains": sign_in,
    "design_email": email_design,
    "remove_sign_in_provider": sign_in, "set_sign_up_rule": sign_in,
    "edit_mobile": mobile, "test_notification": mobile, "edit_seo": seo,
    "edit_access": access,
    "add_rule": rule, "edit_rule": rule, "remove_rule": rule,
    "link_rule": link_rule, "unlink_rule": unlink_rule,
    "add_entity": entity, "remove_entity": entity,
    "add_field": add_field, "rename_field": definition, "remove_field": remove_field,
    "add_requirement": definition, "edit_requirement": definition, "remove_requirement": definition,
    "edit_product": definition, "add_api": definition, "remove_api": definition,
    "add_integration": definition, "remove_integration": definition,
    "connect_service": connect_service, "connect_figma": connect_figma,
    "connect_uxpilot": connect_uxpilot, "disconnect_design": disconnect_design,
    "compose_route": compose, "add_widgets": compose, "remove_page": remove_page,
    "revert": revert, "write_guide": guide, "spend": spend, "sync_app": sync_app,
    "refresh_sample_data": refresh_sample_data,
    "import_data": import_data, "export_data": export_data,
    "add_login": accounts, "remove_login": accounts, "reset_login": accounts,
    "explain_crash": incident, "explain_slowness": incident, "back_up": records_out, "save_as_template": save_as_template,
    "template_status": template_status, "submit_template": submit_template,
    "rebuild": rebuild,
    "add_section": screen, "edit_section": screen, "remove_section": screen, "reorder_sections": screen,
    "move_section": screen, "merge_screens": screen, "split_section": screen,
    "rename_entity": section_write, "change_field_type": section_write, "edit_api": section_write,
}


def perform(ctx: Ctx, verb: str, understanding: dict) -> Outcome:
    fn = PERFORM.get(verb)
    if fn is None:
        raise KeyError(verb)
    return fn(ctx, {**understanding, "verb": verb})


__all__ = ["Ctx", "PERFORM", "Outcome", "perform", "confirm_cascade"]
