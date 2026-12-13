"""Smith composing a screen — by calling the agent that already composes them.

Smith had one write move: rename an element. Asked to build a dashboard it
answered that nothing needed changing, having understood the request perfectly
and had nowhere to put it.

The composer it needed was already there. `page_layouts` composes one page per
subject, through A2UI with the authoring agent behind it, and `apply_change`
already implements §114 steps 3-7 — analyse impact, commit the Blueprint, run
the §72 sub-DAG. Neither was reachable from a conversation. This connects them.

NOTHING NEW COMPOSES ANYTHING HERE. `compose_route` builds the same `TaskSpec`
the orchestrator builds and hands it to the same executor, so a page Smith
composes and a page the build composed come from one code path. A second
composer would be a second answer to "what does this screen look like", and
the first thing to diverge.

AND THE BLUEPRINT STAYS THE RECORD. Both verbs end at `apply_change`, so the
artifact is committed before anything regenerates and the incremental DAG
re-projects from it. A seam that wrote `src/schemas/*.json` directly would
leave the Blueprint describing a different application, which is the
divergence §115 refuses.
"""

from __future__ import annotations

import json
import re

import logging
from pathlib import Path
from typing import Any, Sequence

from services.llm_client import tell

logger = logging.getLogger(__name__)


#: The agent that actually authors a layout — the one `page_layouts` runs, and
#: per AGENT_REGISTRY the only agent permitted to write `pageLayouts` at all.
#:
#: SMITH DID NOT WRITE THIS. Committing under `agent="smith"` was refused by
#: §30's boundary check after a 147-second composition had already succeeded:
#:
#:     CapabilityViolation: agent 'smith' may not write 'pageLayouts' (§30).
#:
#: The refusal is correct and widening Smith's capability to satisfy it would
#: be the wrong repair — a coordinator exempt from the boundary check is §28's
#: uncontrolled swarm with a nicer name. Smith orchestrated; `a2ui_pages`
#: authored; the commit is attributed to the author.
#:
#: One constant for both the TaskSpec and the commit, so the agent that runs
#: and the agent that is credited cannot drift apart — which is the only way
#: this error comes back.
COMPOSER_AGENT = "a2ui_pages"


class ComposeError(RuntimeError):
    """The request named something the Blueprint does not have."""


class NeedsWorkflowError(ComposeError):
    """The page cannot make the change: records must change in a way none of
    the application's workflows does. Nothing was written; `needs` says what
    the missing workflow is for, so the caller adds it and asks again."""

    def __init__(self, route: str, needs: list[str]):
        self.route, self.needs = route, list(needs)
        super().__init__(
            f"{route} was not changed: the change needs records to {'; '.join(self.needs)}, and "
            "no workflow of this application does that. Add it with `add_workflow` — describe what "
            f"it changes and start it from {route}; that also puts its control on the page. A page "
            "only changes records through a workflow, so nothing was faked in the meantime.")


_ROUTE_TOKEN = re.compile(r"(/[A-Za-z0-9_\-\[\]/]*)")


def split_route(text: str) -> tuple[str, str]:
    """`("/tax", "a new Indian income tax calculator screen …")` from
    `"/tax — a new Indian income tax calculator screen …"`.

    A ROUTE IS A PATH. The model filled `route` with the whole sentence it
    had been asked for, a page was made whose route WAS that sentence, and the
    turn spent a step composing it and another removing it (Mark 8,
    2026-10-17). The first path in the text is the route; what is around it
    is the ask, handed back to be part of the request."""
    raw = (text or "").strip()
    m = _ROUTE_TOKEN.search(raw)
    if not m:
        return raw, ""
    route = m.group(1).rstrip("/") or "/"
    rest = " ".join((raw[:m.start()] + " " + raw[m.end():]).split()).strip(" -—–:,.")
    return route, rest


def _page_for_route(doc: dict, route: str) -> dict | None:
    """The page contract for a route, tolerant about how a user typed it."""
    want = (route or "").strip()
    if not want:
        return None
    if " " in want or "—" in want:
        want = split_route(want)[0]
    if not want.startswith("/"):
        want = "/" + want
    pages = [p for p in (doc.get("pages") or []) if p.get("status") != "DEPRECATED"]

    for page in pages:
        if (page.get("route") or "") == want:
            return page
    # "/dashboard" for a page named Dashboard, "home" for "/" — a user names the
    # screen as often as the path, and refusing on punctuation would be pedantry.
    lowered = want.lstrip("/").lower()
    for page in pages:
        if str(page.get("name") or "").strip().lower() == lowered:
            return page
    if lowered in ("home", "index", "dashboard", ""):
        return next((p for p in pages if (p.get("route") or "") == "/"), None)
    return None


def _name_from_route(route: str) -> str:
    """A human page name from a route: '/client-invoices' -> 'Client Invoices'."""
    tail = (route or "").rstrip("/").rsplit("/", 1)[-1]
    tail = tail.strip("/[]").replace("-", " ").replace("_", " ").strip()
    if not tail:
        return "Home"
    return " ".join(w.capitalize() for w in tail.split())


def _entity_id(doc: dict, ref: str) -> str:
    """The live entity `ref` names — its id, name or table, any case."""
    want = (ref or "").strip().lower()
    if not want:
        return ""
    for e in (doc.get("data") or {}).get("entities") or []:
        if isinstance(e, dict) and e.get("status") != "DEPRECATED" and want in (
                str(e.get("id") or "").lower(), str(e.get("name") or "").lower(),
                str(e.get("table") or "").lower()):
            return str(e.get("id"))
    return ""


def _ensure_page(svc: Any, route: str, request: str = "", entity: str = "") -> dict:
    """The page contract for `route`, CREATING a minimal one when the
    definition does not have it yet.

    compose_route's own contract is a route that "renders nothing, is empty, or
    404s", and a route the Blueprint has never heard of is the purest case of
    that. The implementation nonetheless REFUSED it (DEFECT C-03/B-09/F-07):
    someone asking for a Clients screen got "there is no page at '/clients' in
    this application" and no way forward, because the only screens Smith could
    compose were the ones the definition already listed. A definition is allowed
    to grow — asking for a screen that isn't there yet is how it grows.

    Deterministic: no model, no LLM. It writes only the four fields the PAGE
    contract requires (`id` is allocated by `upsert`); the composition that
    follows is what gives the page its layout, exactly as it does for a page the
    definition already had. Idempotent — a route that already exists is returned
    untouched, so this never duplicates a page or overwrites its contract.
    """
    existing = _page_for_route(svc.doc, route)
    if existing is not None:
        return existing

    want = (route or "").strip()
    if not want:
        raise ComposeError("no route was named, so there is nothing to compose.")
    if " " in want or "—" in want:
        want, said = split_route(want)
        if said and said not in (request or ""):
            request = f"{request} {said}".strip() if request else said
    if not want.startswith("/"):
        want = "/" + want

    name = _name_from_route(want)
    body = {
        "name": name,
        "route": want,
        # Business-terms purpose is a required field; the request is the closest
        # thing to a stated reason we have, and it reads back sensibly in the
        # definition ("add a screen for clients") until the user refines it.
        # ON ONE LINE. The request now carries the whole ask — the sentence
        # that asked for the screen as well as the answer that placed it — and
        # a purpose is read back in the definition as a phrase, not a
        # transcript.
        "purpose": (" ".join(request.split()) or f"The {name} screen.")[:280],
        "primaryTasks": [],
    }
    # AN APPLICATION WITH NO SIGN-IN HAS NO SIGNED-IN SCREENS. A page's access
    # defaults to `authenticated`, so a page added to an app whose security is
    # `authentication: none` went behind a login the app does not have: into
    # the signed-in area, off the public menu every other page is on, and a
    # sign-in redirect at its own address (Test2's Location Explorer,
    # 2026-09-28 — "I cannot see Location Explorer in the menu", twice).
    from services.blueprint.account_model import has_sign_in
    if not has_sign_in(svc.doc):
        body["access"] = "public"
    # THE RECORD THE SCREEN IS ABOUT, when Smith named one. Without it the new
    # page declared no actions and no workflows, and a screen asked to add,
    # edit and delete areas imported `create`/`update`/`remove` functions that
    # do not exist, four compile rounds running (Test2's Location Data,
    # 2026-09-28) — there was no workflow it could have called instead.
    eid = _entity_id(svc.doc, entity)
    if eid:
        body["data"] = {"primaryEntity": eid}
    # ALLOCATING A NEW ID, unlike every write compose did before — recompose and
    # add_widgets only ever UPDATE a page already in the definition. A new id
    # collides if the allocator registry has fallen behind the document (a
    # Blueprint loaded without its ids.json — an import or a restore). bootstrap
    # binds the document's ids into the registry first; it is idempotent, so it
    # is free when the registry is already in step.
    from services.blueprint.ids import page_key
    from services.smith.smith import bootstrap as _bind_ids
    _bind_ids(svc)
    # THE REGISTRY'S OWN KEY — the one the definition allocates pages under.
    page = svc.upsert("pages", body, natural_key=page_key(want))
    svc.save()
    logger.info("[smith] add_page %s -> %s", want, page.get("id"))
    return page


#: How many times a conversational compose may be asked, matching the DAG's
#: `max_attempts`. One is not enough and the reason is measured: on this
#: application A2UI composed a dashboard carrying `density` on Card — a prop
#: the catalog advertises on Table and not on Card — and the whole turn was
#: lost to it. The DAG would have re-asked with the validator's own message.
MAX_ATTEMPTS = 2


def compose_route(
    svc: Any,
    route: str,
    *,
    app_root: str | None = None,
    request: str = "",
    executor: Any = None,
    reasoning: Any = None,
) -> Any:
    """Compose the screen at `route` and commit it.

    Runs the `page_layouts` agent for exactly that page — the same executor,
    the same TaskSpec, the same A2UI path the build uses — then hands the
    proposals to `apply_change`.

    RE-ASKED WHEN REFUSED, for the same reason the DAG re-asks. `orchestrator`
    catches a rejected apply, records `_reason(exc)` as the subject's feedback
    and runs the node again; every one of those mechanisms is on the DAG path,
    and a conversation reached none of them. So a composition refused for one
    unexpected prop ended the turn — three and a half minutes of composing
    thrown away over a `density` on a Card, with the message that would have
    fixed it going only to a log.

    §102: a retry that is not told what went wrong is the same request again,
    so the feedback rides on the TaskSpec exactly as it does in a run.
    """
    from services.blueprint.agent_contract import InvalidPatternTemplate, AuthorRefusal
    from services.blueprint.executors import make_executor, tiered_router, RunUsage
    from services.blueprint.orchestrator import TaskSpec
    from services.blueprint.service import BlueprintInvalid
    from services.smith.change import apply_change

    # A route the definition does not have yet is created rather than refused —
    # composing a screen that "renders nothing or 404s" is what this verb is
    # FOR (DEFECT C-03/B-09/F-07). `_ensure_page` is idempotent, so an existing
    # route is returned unchanged and only a genuinely new one grows the
    # definition before it is laid out.
    was_new = _page_for_route(svc.doc, route) is None
    page = _ensure_page(svc, route, request)

    # A PAGE WRITTEN AS CODE IS CHANGED AS CODE. The verb path already sent
    # coded pages to `recode_page`; the seams that compose a page as a side
    # effect — a new workflow's start screen, a restated requirement, a new
    # edit screen — called this directly, and the layout composer redrew a
    # React page as a layout tree. /register was refused twice over a Form
    # prop and Smith said "nothing has been changed" with the workflow
    # already added (Test 5, 2026-09-28).
    if code_row(svc.doc, str(page.get("id"))) is not None or coded_app(svc.doc):
        from types import SimpleNamespace
        root = app_root or str(Path(svc.output_dir) / "app")
        out = recode_page(svc, str(page.get("route") or route), app_root=root,
                          request=request or f"compose {route}", reasoning=reasoning)
        if not out.get("applied"):
            raise ComposeError(f"{route} was not changed: {out.get('reason') or 'the rewrite was refused'}")
        placed = place_in_flows(svc, page, request, app_root=root, reasoning=reasoning) if was_new else []
        return SimpleNamespace(committed=list(out.get("committed") or []),
                               version=out.get("version"), missing=list(out.get("missing") or []),
                               coded=True, flows=placed)

    # The composition is the slow part of the turn — around a minute behind a
    # single message. `reasoning` is how that minute becomes legible: the
    # executor's stream was already open and its thinking events discarded.
    run = executor or make_executor(svc, tiered_router(reasoning=reasoning),
                                    usage=RunUsage.for_app(svc, phase="change"),
                                    reasoning=reasoning)
    feedback = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        spec = TaskSpec(task_id=f"smith-compose-{page['id']}-{attempt}",
                        node="page_layouts", agent=COMPOSER_AGENT,
                        attempt=attempt, subject=page["id"],
                        feedback=feedback or None,
                        # THE WORDS THAT ASKED FOR THIS COMPOSITION. A brief
                        # is about this attempt, feedback about the last one;
                        # without it a conversation could recompose a page
                        # forever and never say what it wanted different.
                        brief=request or "")

        tell(reasoning, f"Composing the screen at {page.get('route')}.", "step")
        result = run(spec)
        if not getattr(result, "proposals", None):
            # The composer declining is a real outcome and says so. Reporting
            # it as a success with nothing behind it is the failure this whole
            # module is a reaction to.
            raise ComposeError(
                f"the composer returned nothing for {page.get('route')}. "
                "Nothing has been changed."
            )

        # THE EXECUTOR IS WHAT MAKES THE CHANGE REACH THE APP. `apply_change`
        # runs the §72 sub-DAG only `if run_agents and executor is not None`,
        # and this passed none — so the layout was committed to the Blueprint,
        # the version bumped, the turn reported success, and the frontend was
        # never projected. The route stayed blank. Committing without
        # regenerating is exactly the divergence §115 refuses, arrived at by
        # omitting an argument.
        try:
            done = apply_change(
                svc,
                request or f"compose the screen at {page.get('route')}",
                proposals=list(result.proposals),
                interpretation=(f"recompose {page.get('route')} "
                                f"({page.get('pattern')})"),
                agent=COMPOSER_AGENT,
                app_root=app_root,
                executor=_traced(run, reasoning),
            )
            if was_new:
                try:
                    done.flows = place_in_flows(svc, page, request, app_root=app_root,
                                                executor=run, reasoning=reasoning)
                except Exception:  # noqa: BLE001 — the screen is made; its place in the flows is best effort
                    logger.exception("[smith] flows for %s", page.get("route"))
            return done
        except (BlueprintInvalid, AuthorRefusal) as exc:
            feedback = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:400]
            from services.blueprint.refusals import record_refusal
            record_refusal(svc.output_dir, page["id"], attempt,
                           list(result.proposals), f"{type(exc).__name__}: {exc}")
            if attempt == MAX_ATTEMPTS:
                raise ComposeError(
                    f"the composition of {page.get('route')} was refused "
                    f"{MAX_ATTEMPTS} times and nothing has been changed. "
                    f"The last reason was: {feedback}"
                ) from exc
            tell(reasoning,
                 f"That composition was refused — {feedback} Composing again.",
                 "step")

    raise ComposeError(f"no composition was produced for {page.get('route')}.")


def place_in_flows(svc: Any, page: dict, request: str, *, app_root: str | None = None,
                   executor: Any = None, reasoning: Any = None) -> list[str]:
    """The flows a screen added from chat belongs in, written by the same
    agent that wrote them at the build.

    A SCREEN ADDED AFTER THE BUILD HAD NO PLACE IN THE FLOWS. The build's
    `app_flows` node writes every path a person takes; a page Smith added
    later was laid out, put on the menu and never reached by any flow, so the
    App Flow view went on showing the app as it was (Mark 8's tax
    calculator, 2026-10-17). The node is asked once more, for this screen:
    a new flow when the screen is a goal of its own, or the existing flow it
    belongs in, changed under the same name. Returns the names of the flows
    that were written; empty when none was. Never raises past its caller's
    best-effort guard — the screen itself is already made."""
    from services.blueprint.agent_contract import AuthorRefusal
    from services.blueprint.executors import make_executor, tiered_router, RunUsage
    from services.blueprint.orchestrator import TaskSpec
    from services.blueprint.service import BlueprintInvalid
    from services.smith.change import apply_change

    route = str(page.get("route") or "")
    if not svc.doc.get("roles") and not svc.doc.get("flows"):
        return []
    run = executor or make_executor(svc, tiered_router(reasoning=reasoning),
                                    usage=RunUsage.for_app(svc, phase="change"), reasoning=reasoning)
    brief = (f"A screen was just added: {page.get('name')} at {route} — {page.get('purpose') or request}. "
             "Write the flow a person takes to reach it and through it: a NEW flow when the screen is a goal of "
             "its own (give it a name), or the existing flow it belongs in, CHANGED and returned under the same "
             "`name`. Return only the flows that are new or changed; every other flow stays as it is.")
    tell(reasoning, f"Placing {route} in the app's flows.", "step")
    feedback = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        spec = TaskSpec(task_id=f"smith-flows-{page.get('id')}-{attempt}", node="app_flows", agent="page_design",
                        attempt=attempt, subject="", feedback=feedback or None, brief=brief)
        result = run(spec)
        proposals = [p for p in (getattr(result, "proposals", None) or []) if p.section == "flows"]
        if not proposals:
            return []
        try:
            apply_change(svc, request or f"the flows that reach {route}", proposals=proposals,
                         interpretation=f"flows for {route}", agent="page_design", app_root=app_root,
                         executor=None, regenerate=False)
            return [str((p.body or {}).get("name") or p.natural_key) for p in proposals]
        except (BlueprintInvalid, AuthorRefusal) as exc:
            feedback = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:400]
    logger.warning("[smith] the flows for %s were refused: %s", route, feedback)
    return []


def _traced(executor: Any, reasoning: Any) -> Any:
    """The executor, saying which node it is on.

    Deterministic work, not reasoning — the sub-DAG re-projects the frontend
    from the committed Blueprint. It is the last stretch of a compose turn and
    it was the quiet one: composition reported itself, then the panel went
    still for the part that actually puts the page on disk.

    The same wrapper shape `_run_dag` uses for a full build, so a node reports
    itself identically whether the run came from a build or from a sentence in
    a conversation.
    """
    def _go(spec: Any) -> Any:
        tell(reasoning, f"Regenerating {spec.node}.", "step", spec.node)
        out = executor(spec)
        tell(reasoning, f"{spec.node} done.", "step", spec.node)
        return out

    return _go


def add_widgets(
    svc: Any,
    route: str,
    widgets: Sequence[str],
    *,
    app_root: str | None = None,
    request: str = "",
    executor: Any = None,
    reasoning: Any = None,
) -> Any:
    """Add named sections to a screen, by saying so in its contract first.

    NOT A PATCH ON THE TREE. The page contract is what a composition is written
    from, so the widgets are recorded there — in `primaryTasks`, which is
    already the free-text statement of what a user comes to this page to do —
    and then the page is composed again against the contract that now names
    them.

    Patching the rendered tree instead would put the widgets in the app and
    leave the Blueprint describing a page without them: the next composition
    would drop them, and nobody would know why. Recording intent and
    regenerating is §115, and it is also simply more likely to produce a page
    that hangs together than five components spliced into someone else's
    layout.
    """
    from services.blueprint.service import ARTIFACT_SECTIONS  # noqa: F401

    # Checked before the page is touched: an empty request must not grow the
    # definition with a page nobody asked to fill.
    wanted = [str(w).strip() for w in (widgets or []) if str(w).strip()]
    if not wanted:
        raise ComposeError("no widgets were named, so there is nothing to add.")

    # A route that isn't in the definition is created (with these widgets as its
    # first tasks) rather than refused — same DEFECT C-03/B-09/F-07 fix as
    # compose_route. Idempotent for a route that already exists.
    page = _ensure_page(svc, route, request)

    tasks = list(page.get("primaryTasks") or [])
    added = [w for w in wanted if w not in tasks]
    if added:
        # Committed on its own, before composing. If the composition then fails
        # the contract still records what was asked for, and a retry composes
        # against it rather than starting from a page that never heard the
        # request.
        from services.blueprint.ids import page_key
        body = {k: v for k, v in page.items() if k != "id"}
        body["primaryTasks"] = tasks + added
        # Under the registry's own key: keyed by the bare route, the allocator
        # minted a SECOND page id for the same route (PAGE-003 beside PAGE-002).
        svc.upsert("pages", body, natural_key=page_key(str(page.get("route") or route)))
        svc.save()
        logger.info("[smith] %s primaryTasks += %s", page.get("route"), added)

    return compose_route(
        svc, page.get("route") or route, app_root=app_root,
        request=request or f"add {', '.join(wanted)} to {page.get('route')}",
        executor=executor, reasoning=reasoning,
    )


# ── the tool seam ───────────────────────────────────────────────────────

#: Which verbs this module answers for. `run` is what the agent loop calls, so
#: an unknown verb has to be named rather than silently doing the default —
#: that silence is the whole failure this module exists to remove.
#: What a change request can ask a screen to DO, by the words people use for
#: it, in the page contract's own action vocabulary. Prefix-matched on word
#: boundaries: "delete", "deletion", "deleting"; "remove", "removal".
_CAPABILITY_WORDS: dict[str, tuple[str, ...]] = {
    "delete": ("delet", "remov", "destroy", "archiv"),      # delete/deletion/deleting, remove/removal
    "edit": ("edit", "updat"),
    "create": ("creat", "register", "add new", "new record"),
    "view": ("view record", "open record", "view details", "record details"),
}


def capabilities_named(request: str) -> list[str]:
    import re as _re
    text = (request or "").lower()
    return [verb for verb, words in _CAPABILITY_WORDS.items()
            if any(_re.search(r"\b" + _re.escape(w), text) for w in words)]


def declare_capabilities(svc: Any, page: dict, request: str) -> list[str]:
    """Record in the page contract what the request asks the screen to DO,
    and declare the workflow it needs. Returns the actions added.

    "Add a Delete Record button on each row" went into `primaryTasks` — free
    text the composer reads as a wish — and the page was re-composed with no
    `delete` in its `actions` and no workflow that deletes a Nurse. The
    composer, correctly, left Delete out (the action model says: no delete
    workflow, do not bind Delete to Update), and the turn still reported
    "added Delete Record". A capability is contract, not prose: the verb goes
    into `actions`, the missing CRUD workflow is declared the way the verify
    declares it, and the composition is then held to it — a tree without the
    control is refused, so the reply can only claim what landed.
    """
    entity = str((page.get("data") or {}).get("primaryEntity") or "")
    if not entity:
        return []
    have = {str(a).lower().split("_")[0] for a in (page.get("actions") or []) if isinstance(a, str)}
    added = [v for v in capabilities_named(request) if v not in have]
    if not added:
        return []
    from services.blueprint.ids import page_key
    from services.smith.smith import bootstrap as _bind_ids
    _bind_ids(svc)                        # the registry in step with the document before any allocation
    body = {k: v for k, v in page.items() if k != "id"}
    body["actions"] = list(page.get("actions") or []) + added
    svc.upsert("pages", body, natural_key=page_key(str(page.get("route") or "")))
    svc.save()
    from services.smith.review_gaps import settle_crud_gaps
    settle_crud_gaps(svc, only_pages={str(page.get("id"))})
    # A workflow that already exists for the verb is LAUNCHED FROM this page
    # now — the composer binds only workflows declared to start from a
    # screen, and a removal takes the page off that list, so a later "add it
    # back" must put it on again or the control is composed against a
    # workflow the brief never offered.
    page_id = str(page.get("id") or "")
    ops = {"delete": "db_delete", "edit": "db_update", "create": "db_insert"}
    for w in svc.doc.get("workflows") or []:
        if w.get("status") == "DEPRECATED":
            continue
        step_ops = {str((st.get("config") or {}).get("actionType") or "") for st in w.get("steps") or []}
        on_entity = any(str(st.get("entity")) == entity for st in w.get("steps") or [])
        if on_entity and any(ops.get(v) in step_ops for v in added) and page_id not in (w.get("launchedFrom") or []):
            w["launchedFrom"] = list(w.get("launchedFrom") or []) + [page_id]
    svc.save()
    logger.info("[smith] %s actions += %s", page.get("route"), added)
    return added


def ensure_edit_page(svc: Any, page: dict) -> dict | None:
    """The screen an `edit` needs, created when the definition has none.

    The platform's own rule: a form page whose route carries `[id]` is an
    EDIT screen (one form, pre-filled, submit saves); a form without one is a
    CREATE screen. Med Registration was defined with the create screen only
    — `/nurse-registration` — and `save_edit` declared on it, which one Form
    running one workflow cannot honour. "Implement the edit functionality"
    then re-composed the list, whose Edit already navigated to
    `/nurse-registration/{{id}}`: a route nothing served. The edit lives on
    its own page. Returns the page created, or None when one can already
    host it (an `[id]` form page or a record page for the entity)."""
    entity = str((page.get("data") or {}).get("primaryEntity") or "")
    if not entity:
        return None
    pages = [p for p in (svc.doc.get("pages") or []) if p.get("status") != "DEPRECATED"
             and str((p.get("data") or {}).get("primaryEntity") or "") == entity]
    from services.blueprint.functional_completeness import page_family
    if any(page_family(p) == "record" or (page_family(p) == "form" and "[" in str(p.get("route") or ""))
           for p in pages):
        return None
    create = next((p for p in pages if page_family(p) == "form"), None)
    update = next((w for w in (svc.doc.get("workflows") or [])
                   if any((st.get("config") or {}).get("actionType") == "db_update"
                          for st in w.get("steps") or [])
                   and any(str(st.get("entity")) == entity for st in w.get("steps") or [])), None)
    if create is None or update is None:
        return None                        # nothing to edit with — Page↔Workflow's, not a page's
    ename = next((str(e.get("name")) for e in (svc.doc.get("data") or {}).get("entities") or []
                  if str(e.get("id")) == entity), entity)
    route = str(create.get("route") or "").rstrip("/") + "/[id]"
    from services.blueprint.ids import page_key
    body = {
        "name": f"Edit {ename}", "route": route, "pattern": "form",
        "purpose": f"Change one existing {ename}: the form opens pre-filled with its current values "
                   f"and saving runs {update.get('name') or update.get('id')}.",
        "actions": ["save_edit", "cancel"],
        "data": {"primaryEntity": entity},
        "requirements": list(create.get("requirements") or []),
        "navigatesTo": [str(p["id"]) for p in pages if page_family(p) == "collection" and p.get("id")],
        "primaryTasks": [f"Edit an existing {ename} and save the changes"],
    }
    if create.get("module"):
        body["module"] = create["module"]
    if create.get("users"):
        body["users"] = list(create["users"])
    new_page = svc.upsert("pages", body, natural_key=page_key(route))
    # The list reaches it, and the update workflow is launchable from it —
    # the composer binds only workflows declared to start from a screen.
    for p in svc.doc.get("pages") or []:
        if page_family(p) == "collection" and str((p.get("data") or {}).get("primaryEntity") or "") == entity:
            nav = list(p.get("navigatesTo") or [])
            if new_page["id"] not in nav:
                p["navigatesTo"] = nav + [new_page["id"]]
    launched = list(update.get("launchedFrom") or [])
    if new_page["id"] not in launched:
        update["launchedFrom"] = launched + [new_page["id"]]
    svc.save()
    logger.info("[smith] created the edit screen %s (%s) for %s", route, new_page["id"], ename)
    return new_page


def prepare_capabilities(svc: Any, route: str, request: str, *, app_root: str | None = None,
                         executor: Any = None, reasoning: Any = None) -> dict:
    """Before EITHER compose verb runs: what the request asks the screen to
    DO becomes contract (`declare_capabilities`), and an edit gets the screen
    it needs (`ensure_edit_page`), composed first so the list's Edit has
    somewhere to go. Lives on the one entry point both verbs share — wired
    into `add_widgets` alone, "implement the edit functionality" went through
    `compose_route` and none of it happened."""
    page = _page_for_route(svc.doc, route)
    if page is None:
        return {"declared": [], "created": []}
    declared = declare_capabilities(svc, page, request)
    created: list[str] = []
    if "edit" in capabilities_named(request):
        page = _page_for_route(svc.doc, route) or page
        edit_page = ensure_edit_page(svc, page)
        if edit_page is not None:
            created.append(str(edit_page["route"]))
            tell(reasoning, f"There was no screen to edit a record on — creating "
                            f"{edit_page.get('route')} first.", "step")
            compose_route(svc, edit_page["route"], app_root=app_root,
                          request=f"compose the edit screen at {edit_page['route']}",
                          executor=executor, reasoning=reasoning)
    return {"declared": declared, "created": created}


VERBS = ("compose_route", "add_widgets")


#: Below this a word is too common to say anything about whether a particular
#: thing was composed — "add", "row", "the". A curated list of such words is
#: the exception list this codebase has been burned by; a length is one rule
#: with nothing to maintain, and being wrong about it leaves a claim
#: unchecked rather than contradicting a true one.
MIN_DISTINCTIVE = 5


def _distinctive(widget: str) -> str:
    """The longest word of a widget ask, lowercased, or "" when it has none
    worth looking for. An identifier survives whole ("fathersname"), which is
    what makes it the most specific thing the ask contains."""
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]*", widget or "")]
    longest = max(words, key=len, default="")
    return longest if len(longest) >= MIN_DISTINCTIVE else ""


def unshown(svc: Any, route: str, wanted: Sequence[str]) -> list[str]:
    """The asked widgets the page's live layout does not contain.

    The composer is TOLD what to add and is free to lay the page out without
    it — it did exactly that with a "Father's Name (fathersName) input field",
    and the reply said "added". A widget counts as shown when its longest
    word appears anywhere in the layout — a label, a binding, a column key.
    An ask with no long word is left unchecked rather than guessed at.
    """
    page = _page_for_route(svc.doc, route)
    if page is None:
        return []
    layouts = [l for l in (svc.doc.get("pageLayouts") or [])
               if isinstance(l, dict) and str(l.get("page")) == str(page.get("id"))
               and l.get("status") not in ("SUPERSEDED", "DEPRECATED")]
    if not layouts:
        return [str(w) for w in wanted]
    hay = json.dumps(layouts[-1].get("root") or {}).lower()
    missing = []
    for w in wanted:
        word = _distinctive(str(w))
        if word and word not in hay:
            missing.append(str(w))
    return missing


def _field_named(svc: Any, route: str, widget: str) -> tuple[dict, dict] | None:
    """The page's primary entity and the field a widget ask names, or None.

    "Father's Name (fathersName) input field" names `Nurse.fathersName`; a
    "recent activity" section names nothing. Matched on the field's name as
    an identifier, or on its name spelled out as words.
    """
    page = _page_for_route(svc.doc, route)
    if page is None:
        return None
    eid = str((page.get("data") or {}).get("primaryEntity") or "")
    ent = next((e for e in ((svc.doc.get("data") or {}).get("entities") or [])
                if isinstance(e, dict) and str(e.get("id")) == eid), None)
    if ent is None:
        return None
    low = " " + re.sub(r"[^a-z0-9]+", " ", (widget or "").lower()) + " "
    idents = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]*", widget or "")}
    # THE MOST SPECIFIC FIELD WINS. "Father's Name (fathersName) input field"
    # names `fathersName`; it also contains the word "name", and `name` is a
    # field too. Taking the first match put the wrong field on the form.
    hits: list[dict] = []
    for f in ent.get("fields") or []:
        fname = str((f or {}).get("name") or "")
        if not fname or (f or {}).get("primaryKey"):
            continue
        words = " " + " ".join(re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", fname).lower().split()) + " "
        if fname.lower() in idents or (len(words.strip()) >= 4 and words in low):
            hits.append(f)
    if not hits:
        return None
    return ent, max(hits, key=lambda f: len(str(f.get("name") or "")))


# ---------------------------------------------------------------------------
# A page written as React
# ---------------------------------------------------------------------------
#
# THE SCREEN IS ITS CODE. A page the UI engineer wrote renders from its
# `pageCode` row; its `pageLayouts` tree is the fallback nobody sees. Composing
# the tree changed nothing on screen: "add an age × gender heatmap to the
# dashboard" laid a Heatmap node into the tree, the rebuild had no page to
# write, and the check that looked at the real screen said so (h7gmi93x). So a
# coded page is changed the way the build writes it — the analytics agent
# declares what the ask needs to count, the UI engineer rewrites the page
# around it — and both land as one change.

WIDGET_ATTEMPTS = 2

#: Pages the analytics agent's own rule gives no widgets: "a form, a wizard, a
#: settings page or a tool carries none". Told only "Open A Dispute page has
#: nothing in it", the agent filled a dispute FORM with three dashboard charts
#: (036farqu) — so on these pages it is not asked at all unless the person
#: named a number or a chart themselves.
NO_ANALYTICS_PATTERNS = frozenset({"form", "wizard", "settings", "configuration"})
#: Pages whose job IS numbers: rebuilt with none yet, their charts are designed
#: even when the ask names none ("this dashboard looks empty").
NUMBERS_PATTERNS = frozenset({"dashboard", "analytics", "command_center"})


def code_row(doc: dict, page_id: str) -> dict | None:
    """The page's React code, or None when it renders from its layout."""
    return next((r for r in doc.get("pageCode") or []
                 if isinstance(r, dict) and str(r.get("page")) == str(page_id)
                 and str(r.get("view") or "").strip()), None)


def _widget_brief(page: dict, request: str, wanted: Sequence[str]) -> str:
    asks = "".join(f"\n- {w}" for w in wanted)
    return (f"The person asked, about the page {page.get('route')} ({page.get('id')}, a "
            f"`{page.get('pattern') or 'page'}` page — {page.get('purpose') or 'no stated purpose'}): "
            f"\"{request}\"{asks}\n\n"
            f"Declare ONLY the widgets this ask adds or changes, all on page {page.get('id')} — "
            "a KPI, a chart, a breakdown — and only when the ask is for something counted or "
            "charted. A page that looks empty or wrong is the page's code to fix, not a place "
            "to put charts: never add a widget to fill space. Every other widget stays exactly "
            "as it is and is not returned. When the ask needs nothing counted or charted, "
            "return no proposal.")


def _declare_widgets(svc: Any, page: dict, request: str, wanted: Sequence[str], *,
                     run: Any, reasoning: Any) -> list[Any]:
    """The widget proposals the ask needs on `page`, held to the query rules
    the editor holds a chart to; re-asked with what was wrong."""
    from services.blueprint.orchestrator import TaskSpec
    from services.blueprint.verification import _query_findings

    ents = {str(e.get("id")): e for e in (svc.doc.get("data") or {}).get("entities") or []}
    ents.update({str(e.get("name")): e for e in ents.values()})
    feedback = ""
    for attempt in range(1, WIDGET_ATTEMPTS + 1):
        tell(reasoning, f"Deciding what {page.get('route')} should count for: {request}.", "step")
        result = run(TaskSpec(task_id=f"smith-widgets-{page['id']}-{attempt}", node="analytics",
                              agent="analytics", attempt=attempt, feedback=feedback or None,
                              brief=_widget_brief(page, request, wanted)))
        props = [p for p in (getattr(result, "proposals", None) or []) if p.section == "widgets"]
        problems: list[str] = []
        for prop in props:
            body = prop.body
            body.setdefault("page", page["id"])
            if str(body.get("page")) != str(page["id"]):
                problems.append(f"{body.get('label')}: belongs on {page['id']}, not {body.get('page')}")
                continue
            src = body.get("dataSource") or {}
            ent = ents.get(str(src.get("entity")))
            if src.get("op") == "query" and ent is not None:
                problems += [f"{body.get('label')}: {f}" for f in _query_findings(body, src, ent)]
        if not problems:
            return props
        feedback = "Refused — fix every one of these:\n" + "\n".join(f"- {x}" for x in problems)
        tell(reasoning, f"That chart was refused — {problems[0][:160]}. Asking again.", "step")
    raise ComposeError(f"the chart for {page.get('route')} could not be defined: {feedback}")


def _with_widgets(doc: dict, props: Sequence[Any]) -> dict:
    """The document as it will be once `props` land — what the page is written
    against, so the SDK it compiles with already has the new widgets."""
    import copy

    from services.blueprint.app_sdk import widget_keys, widget_sdk_key
    out = copy.deepcopy(doc)
    rows = out.setdefault("widgets", [])
    for i, prop in enumerate(props):
        body = dict(prop.body)
        body.setdefault("id", str(prop.natural_key or f"WIDGET-NEW-{i}"))
        at = next((k for k, w in enumerate(rows) if str(w.get("id")) == str(body["id"])), None)
        if at is None:
            # THE KEY THE PAGE IS WRITTEN AGAINST IS THE KEY THAT LANDS. The
            # commit stores a new widget's key at the write; deciding it here,
            # on the proposal itself, means the SDK the page compiles with
            # and the SDK the application ships are the same file.
            if not body.get("key"):
                body["key"] = prop.body["key"] = widget_sdk_key(body, widget_keys(out).values())
            rows.append(body)
        else:
            rows[at] = {**rows[at], **body}
    return out


def _into_menu(svc: Any, page: dict, app_root: str | None = None) -> None:
    """A page the owner asked for is somewhere they expect to find: first in
    the menu, and — at "/" — where the application opens."""
    nav = svc.doc.setdefault("navigation", {})
    tree = nav.setdefault("tree", [])
    if not any(isinstance(n, dict) and str(n.get("page")) == str(page.get("id")) for n in tree):
        tree.insert(0, {"label": str(page.get("name") or page.get("route")), "page": page.get("id"),
                        "icon": "home" if page.get("route") == "/" else "layout-grid"})
    if page.get("route") == "/":
        init = nav.get("initialRoute") if isinstance(nav.get("initialRoute"), dict) else {}
        nav["initialRoute"] = {**init, "default": "/", "authenticated": "/"}
    svc.save()
    if app_root:
        from services.blueprint.projection import project_shell
        project_shell(svc.doc, app_root)


def coded_app(doc: dict) -> bool:
    """Whether this application's pages are written as React code."""
    return any(isinstance(r, dict) and r.get("view") for r in doc.get("pageCode") or [])


def _where(svc: Any, route: str) -> str:
    """A page as a person finds it: its name, its address, and whether the
    menu leads there. "composed /" was the whole reply once, and the person
    looked for the change on the page they thought of — "built the discover
    page it is not there" (UAT jubyt8jk)."""
    page = _page_for_route(svc.doc, route) or {}
    name = str(page.get("name") or "").strip()
    label = ""

    def walk(nodes: Any) -> None:
        nonlocal label
        for n in nodes or []:
            if isinstance(n, dict):
                if str(n.get("page") or "") == str(page.get("id") or "-") and not label:
                    label = str(n.get("label") or "")
                walk(n.get("children"))

    walk(((svc.doc.get("navigation") or {}).get("tree")))
    where = f"**{name}** (`{route}`)" if name else f"`{route}`"
    if label:
        return f"{where}, which the menu calls “{label}”"
    # A ONE-RECORD PAGE IS NOT MISSING FROM THE MENU. "/tools/[id]" is opened
    # by picking a row on its list; saying it is not in the menu read as a
    # fault in what had just been done (UAT replay 3).
    if "[" in route:
        parent = _page_for_route(svc.doc, route.rsplit("/", 1)[0]) or {}
        opened = f", opened from **{parent['name']}**" if parent.get("name") else ""
        return f"{where} — one record's page{opened}"
    return f"{where} — it is not in the menu; open it at `{route}`"


def pages_using(svc: Any, pattern: str, *, entity_id: str = "") -> list[dict]:
    """The coded pages whose code matches `pattern` — narrowed, when an
    entity is named, to the pages that show or change that entity."""
    import re as _re
    pages = {str(p.get("id")): p for p in svc.doc.get("pages") or [] if isinstance(p, dict)}
    out = []
    for row in svc.doc.get("pageCode") or []:
        page = pages.get(str((row or {}).get("page")))
        if page is None or str(page.get("status") or "").upper() in ("REMOVED", "DEPRECATED"):
            continue
        text = str(row.get("view") or "") + "\n" + str(row.get("load") or "")
        if not _re.search(pattern, text):
            continue
        if entity_id:
            data = page.get("data") or {}
            shown = {str(x) for x in [data.get("primaryEntity"), *(data.get("supportingEntities") or [])] if x}
            if entity_id not in shown:
                continue
        out.append(page)
    return out


def recode_pages_using(svc: Any, app_root: str | None, pages: list[dict], request: str, *,
                       reasoning: Any = None) -> tuple[list[str], list[str]]:
    """Each page rewritten to `request` — what was removed, taken away.
    A removal that left a coded page calling it left a page that no longer
    compiles: its SDK name went with it (F&B live test, 2026-10-02).
    Returns (routes rewritten, notes for the ones that could not be)."""
    done: list[str] = []
    notes: list[str] = []
    if not app_root:
        return done, notes
    for page in pages:
        route = str(page.get("route") or page.get("id"))
        try:
            recode_page(svc, route, app_root=app_root, request=request, reasoning=reasoning)
            done.append(route)
        except Exception as exc:  # noqa: BLE001 — the removal stands; what is left is said
            notes.append(f"{route} could not be rewritten without it: {type(exc).__name__}: {str(exc)[:200]}")
    return done, notes


def with_new_web_page(doc: dict, page: dict, body: dict) -> dict:
    """The document as it will be once the web page's NEW code is saved.

    The phone's writer is shown "the web page as it is written now". Called with the document as it was before the
    change, it read the OLD `view.tsx` and wrote the phone screen from the page the person had just asked to change.
    A copy (nothing is saved here): this page's `pageCode` row is the new body."""
    pid = str(page.get("id"))
    rows = [r for r in doc.get("pageCode") or [] if not (isinstance(r, dict) and str(r.get("page")) == pid)]
    old = next((r for r in doc.get("pageCode") or [] if isinstance(r, dict) and str(r.get("page")) == pid), None)
    rows.append({**(old or {}), **body, "page": pid})
    return {**doc, "pageCode": rows}


def native_follow(svc: Any, doc: dict, page: dict, *, brief: str, reasoning: Any = None, usage: Any = None,
                  client: Any = None) -> tuple[dict | None, str]:
    """The phone's screen of a page the web page was just changed or added: written to the SAME words.

    A native application has one screen per page, and the web page is what a person asked Smith to change; left
    alone the phone would keep the old one and the two would drift apart after every edit. Returns `(the nativeCode
    body, a note)`: the body is None when there is nothing to write (the app is not native, or the page has no phone
    screen) or when it could not be written - the note then says why, and the web change still stands."""
    from services.blueprint import native_engineer
    from services.blueprint.executors import tiered_router
    from services.blueprint.native_projection import enabled, native_root
    from services.blueprint.orchestrator import native_page_subjects
    from services.blueprint.ui_engineer import CompileError, NeedsWorkflow

    if not enabled(doc) or str(page.get("id")) not in set(native_page_subjects(doc)):
        return None, ""
    row = next((r for r in doc.get("nativeCode") or [] if isinstance(r, dict) and str(r.get("page")) == str(page.get("id"))), None)
    route = str(page.get("route") or page.get("id"))
    tell(reasoning, f"Writing {route} for the phone too.", "step")
    try:
        llm = client or tiered_router(reasoning=reasoning).for_task("native_code", "native_engineer")
        body, spent = native_engineer.compose_screen(doc, page, native_root(svc.output_dir), llm, brief=brief,
                                                     current=row, node="native_code")
    except NeedsWorkflow as exc:
        return None, f"the phone screen of {route} needs a change no workflow makes ({'; '.join(exc.needs)[:160]}), so it was left as it was"
    except CompileError as exc:
        return None, f"the phone screen of {route} did not compile, so it was left as it was: {str(exc)[:200]}"
    except Exception as exc:  # noqa: BLE001 - the web change stands; what is left is said
        logger.warning("[smith] native screen of %s not written: %s: %s", route, type(exc).__name__, exc,
                       exc_info=True)
        return None, f"the phone screen of {route} could not be written ({type(exc).__name__}: {str(exc)[:160]})"
    if usage is not None:
        for u, elapsed, *who in spent:
            usage.record(node="native_code", agent=who[0] if who else "native_engineer", usage=u, elapsed_s=elapsed)
    return body, ""


def recode_page(svc: Any, route: str, *, app_root: str, request: str,
                wanted: Sequence[str] = (), executor: Any = None, client: Any = None,
                reasoning: Any = None, whole: bool = False) -> dict:
    """Change a coded page: its new widgets, then its code, as one change.

    Returns `{applied, committed, version, reason, missing}` — `missing` the
    asked-for widgets the new code does not draw, read off the code itself.
    """
    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.app_sdk import project_code_pages, widget_keys
    from services.blueprint.executors import RunUsage, make_executor, tiered_router
    from services.blueprint.ui_engineer import (
        CompileError, NeedsWorkflow, compose_page, ensure_sdk, reshape_screen,
    )

    page = _page_for_route(svc.doc, route)
    row = code_row(svc.doc, str((page or {}).get("id")))
    # In an application whose pages are code, a page with none yet is WRITTEN
    # as code (no current version) — it went to the layout composer, took
    # seven minutes for "/", and came back a layout in a coded app.
    if page is None or (row is None and not coded_app(svc.doc)):
        raise ComposeError(f"{route} is not a page written as code.")
    usage = RunUsage.for_app(svc, phase="change")
    run = executor or make_executor(svc, tiered_router(reasoning=reasoning), usage=usage, reasoning=reasoning)
    # CHARTS ONLY WHEN CHARTS WERE ASKED FOR. Understanding the ask names the
    # widgets it wants (`wanted`); with none, the analytics author was still
    # asked what the page "should count" — "change the heading" came back as
    # four new KPI tiles, or as charts for other pages that were refused and
    # failed the edit after four minutes (0l133sp2).
    has_widgets = any(str(w.get("page")) == str(page.get("id")) and w.get("status") != "DEPRECATED"
                      for w in svc.doc.get("widgets") or [] if isinstance(w, dict))
    numbers_page = str(page.get("pattern") or "") in NUMBERS_PATTERNS
    # A FIELD TO SHOW IS NOT A CHART. "Show the product name", "show the
    # description more prominently" arrive as widgets that ARE a field's name;
    # handed to the analytics author they came back as six KPI tiles and a
    # rentals-over-time chart (UAT replay 3). Only the exact name counts — a
    # "age × gender heatmap" mentions fields and is still a chart.
    fields = {str(f.get("name") or "").lower() for e in (svc.doc.get("data") or {}).get("entities") or []
              if isinstance(e, dict) for f in e.get("fields") or [] if isinstance(f, dict)}
    charted = [w for w in wanted if w.strip().lower() not in fields]
    if not charted and (wanted or has_widgets or not numbers_page):
        widgets: list[Any] = []
    else:
        widgets = _declare_widgets(svc, page, request, charted, run=run, reasoning=reasoning)
    doc = _with_widgets(svc.doc, widgets)
    root = Path(app_root)
    try:
        ensure_sdk(doc, root)
        tell(reasoning, f"Rewriting {route} with what was asked.", "step")
        brief = request + "".join(f"\n- {w}" for w in wanted)
        if widgets:
            keys = widget_keys(doc)
            brief += ("\n\nDraw these new widgets, each with `WidgetView` from the page's `runWidget` data: "
                      + ", ".join(f"widgets.{keys.get(str(w.body.get('id')), '?')} ({w.body.get('label')})"
                                  for w in widgets))
        router = tiered_router(reasoning=reasoning)
        llm = client or router.for_task("page_code", "ui_engineer")
        # A REWRITE IS LOOKED AT LIKE A FIRST WRITE. Smith's rewrites of a
        # page went out compiled and unseen — the one path a person had just
        # complained about (rafm22pm: "nothing was written on it?").
        critic = router.for_task("page_look", "page_reviewer")
        if not getattr(critic, "accepts_images", False):
            critic = None
        #: The reviewer's last look, so what the browser still proves wrong is said.
        looks: list[dict] = []
        try:
            # `whole`: laid out again from the start, its actions held — not
            # edited inside the layout it has.
            if row is not None and row.get("parts") and not whole:
                # A SPLIT SCREEN WHOSE SECTIONS CHANGED may gain or lose a
                # part; an edit alone can only change the files it has.
                body, spent = reshape_screen(doc, page, root, llm, row, brief=brief, critic=critic,
                                             on_look=looks.append)
            else:
                body, spent = compose_page(doc, page, root, llm, brief=brief,
                                           current=None if whole else row, relayout_of=row if whole else None,
                                           node="page_code", critic=critic, on_look=looks.append)
        except NeedsWorkflow as exc:
            raise NeedsWorkflowError(route, exc.needs) from exc
        except CompileError as exc:
            raise ComposeError(f"the new {route} did not compile, so nothing was changed: {exc}") from exc
        # A reviewed rewrite's calls carry who made them — `(usage, elapsed,
        # "page_reviewer")` beside the engineer's `(usage, elapsed)` — and the
        # two-name unpack failed every rewrite the reviewer looked at (live,
        # 2026-09-27: /register, after the page was written).
        for u, elapsed, *who in spent:
            usage.record(node="page_code", agent=who[0] if who else "ui_engineer",
                         usage=u, elapsed_s=elapsed)
        # EACH SECTION BY THE AGENT THAT OWNS IT (§30) — the widgets are the
        # analytics agent's, the code the UI engineer's — and ONE commit for
        # both, so the change is one version and one undo. `apply_change`
        # versions only what reports artifacts, and a `pageCode` row reports
        # none: a code-only change through it was saved with no version at
        # all, and an undo could not reach it.
        # THE SAME CODE IS NOT A REWRITE. "Rewrote /login (version 59): the
        # fix lives in account.ts … no edit to load or view is applicable"
        # committed a version of a page nobody changed and reported it as
        # changed (F&B replay, 2026-10-01). Said as a refusal, in the
        # writer's words, so the loop goes where the writer pointed.
        if not widgets and row is not None and \
                str(body.get("view") or "") == str(row.get("view") or "") and \
                str(body.get("load") or "") == str(row.get("load") or "") and \
                dict(body.get("parts") or {}) == dict(row.get("parts") or {}):
            why = str(body.get("rationale") or "").strip()
            return {"applied": False, "committed": [], "version": int(svc.doc.get("version") or 0),
                    "reason": "the page writer left the code as it was" + (f": {why}" if why else ""),
                    "missing": []}
        # THE PHONE FOLLOWS THE WEB: a native application's screen of this page is written to the same words, and
        # lands in the SAME version (one change, one undo). It never stops the web change: a screen that cannot be
        # written is said, and the web page stands.
        native_body, native_note = native_follow(svc, with_new_web_page(doc, page, body), page, brief=brief,
                                                 reasoning=reasoning, usage=usage)
        before = svc.snapshot()
        committed: list[str] = []
        steps = [("analytics", list(widgets))] if widgets else []
        steps.append(("ui_engineer", [ArtifactProposal(section="pageCode", natural_key=str(page["id"]), body=body)]))
        if native_body is not None:
            steps.append(("native_engineer", [ArtifactProposal(section="nativeCode", natural_key=str(page["id"]), body=native_body)]))
        native_done = False
        for agent, proposals in steps:
            application = apply_agent_result(svc, AgentResult(
                task_id=f"TASK-smith-recode-{page['id']}-{agent}", agent=agent,
                proposals=proposals, confidence=1.0), commit=False)
            if not application.applied and agent == "native_engineer":
                native_note = f"the phone screen of {route} was refused ({application.reason or 'no reason given'}), so it was left as it was"
                continue
            native_done = native_done or agent == "native_engineer"
            if not application.applied:
                svc.doc = before
                svc.save()
                return {"applied": False, "committed": [], "version": int(svc.doc.get("version") or 0),
                        "reason": application.reason or "the change was refused", "missing": []}
            committed += list(application.artifacts or [])
        record = svc.commit(
            user_request=request or f"change {route}",
            smith_interpretation=(f"rewrite {route}" + (
                f", adding {', '.join(str(w.body.get('label')) for w in widgets)}" if widgets else "")),
            before=before, affected=sorted(set(committed) | {str(page["id"])}))
        version = int(record["version"])
    finally:
        # The SDK as the document has it, whichever way this went.
        ensure_sdk(svc.doc, root)
    project_code_pages(svc.doc, root)
    if native_done:
        try:
            from services.blueprint.native_projection import project_native
            project_native(svc.doc, svc.output_dir)
        except Exception as exc:  # noqa: BLE001 - written in the document; projected again by the next build
            logger.warning("[smith] native project not refreshed after %s: %s", route, exc)
            native_note = native_note or f"the phone screen of {route} is saved but its files were not refreshed: {str(exc)[:120]}"
    # SHOWN MEANS DRAWN: a new widget counts when the new view reads it.
    keys = widget_keys(svc.doc)
    view = str(body.get("view") or "")
    declared = {str(w.body.get("label")) for w in widgets}
    missing = [str(w.get("label")) for w in svc.doc.get("widgets") or []
               if str(w.get("label")) in declared and f"widgets.{keys.get(str(w.get('id')))}" not in view]
    # A FIELD ASKED FOR IS CHECKED BY ITS NAME; a layout ask is not guessed
    # at. The check took a "distinctive" word from each ask and searched the
    # code for it: "Tools grid — nearby available tools…" was reported as not
    # shown on a page rewritten as a grid, because "nearby" is not in its
    # source (UAT replay). What cannot be checked is not claimed missing.
    def norm(x: Any) -> str:
        return re.sub(r"[^a-z0-9]", "", str(x or "").lower())

    fields = {norm(f.get("name")): str(f.get("name")) for e in (svc.doc.get("data") or {}).get("entities") or []
              for f in e.get("fields") or [] if isinstance(f, dict) and f.get("name")}
    for w in wanted:
        name = fields.get(norm(w))
        if name and name not in view:
            missing.append(w)
    # WHAT THE BROWSER STILL SHOWS IS SAID. The portal shipped 409px wide on a
    # phone after five looks, and the report was "Rewrote /portal: fixed the
    # two TS2686 errors" (forge-v3, 2026-12-13).
    from services.blueprint import page_look
    last = looks[-1] if looks else {}
    still = list(page_look.faults(last)) if last.get("verdict") != "pass" else []
    return {"applied": True, "committed": committed, "version": version,
            "reason": "", "missing": missing, "widgets": sorted(declared),
            "rationale": str(body.get("rationale") or "").strip(),
            "native": "updated" if native_done else native_note,
            "still": still[:3]}


#: How many pages are laid out at once — the build's own fan-out width.
RELAYOUT_WORKERS = 4


def native_pass(svc: Any, routes: Sequence[str] = (), *, only_missing: bool = True, brief: str = "",
                reasoning: Any = None) -> dict:
    """Write the PHONE's screens of a native application and nothing else: the pages that have none, or the ones named.

    The retry for a build whose phone screens failed (each is said in the hand-over message), and the second pass for
    an app made as a website that is turned into a website AND a mobile app. Written in parallel, saved in ONE version,
    then the Expo project is refreshed. The web pages are not touched.

    Returns `{applied, written: [routes], failed: {route: why}, version, reason}`."""
    import concurrent.futures as cf

    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.executors import RunUsage
    from services.blueprint.native_projection import drawn_pages, enabled, project_native, screen_gaps

    doc = svc.doc
    if not enabled(doc):
        return {"applied": False, "written": [], "failed": {}, "version": int(doc.get("version") or 0),
                "reason": "this application is not a native app, so it has no phone screens to write"}
    asked = [str(r).strip() for r in routes if str(r).strip()]
    if asked:
        targets, failed = [], {}
        have = {str(p.get("route")): p for p in drawn_pages(doc)}
        for route in dict.fromkeys(asked):
            page = _page_for_route(doc, route)
            if page is None or str(page.get("route")) not in have:
                failed[route] = "this page has no phone screen to write (no such page, or one the phone does not draw)"
            else:
                targets.append(page)
    else:
        targets, failed = (screen_gaps(doc) if only_missing else drawn_pages(doc)), {}
    if not targets:
        return {"applied": False, "written": [], "failed": failed, "version": int(doc.get("version") or 0),
                "reason": "" if failed else "every page already has a phone screen"}
    usage = RunUsage.for_app(svc, phase="change")
    words = (brief or "").strip() or "Write this screen for the phone, to the page's contract and the application's direction."

    def write(page: dict) -> tuple[dict, dict | None, str]:
        body, note = native_follow(svc, doc, page, brief=words, reasoning=reasoning, usage=usage)
        return page, body, note

    tell(reasoning, f"Writing {len(targets)} phone screen(s).", "step")
    written: list[tuple[dict, dict]] = []
    with cf.ThreadPoolExecutor(max_workers=RELAYOUT_WORKERS) as pool:
        for fut in cf.as_completed([pool.submit(write, p) for p in targets]):
            page, body, note = fut.result()
            route = str(page.get("route"))
            if body is None:
                failed[route] = note or "the phone screen could not be written"
            else:
                written.append((page, body))
                tell(reasoning, f"{route} written for the phone.", "step")
    if not written:
        return {"applied": False, "written": [], "failed": failed, "version": int(doc.get("version") or 0), "reason": ""}
    before = svc.snapshot()
    committed: list[str] = []
    done: list[str] = []
    for page, body in written:
        application = apply_agent_result(svc, AgentResult(
            task_id=f"TASK-smith-phone-{page['id']}", agent="native_engineer",
            proposals=[ArtifactProposal(section="nativeCode", natural_key=str(page["id"]), body=body)], confidence=1.0),
            commit=False)
        if application.applied:
            committed += list(application.artifacts or [])
            done.append(str(page.get("route")))
        else:
            failed[str(page.get("route"))] = f"the phone screen was refused ({application.reason or 'no reason given'})"
    if not done:
        svc.doc = before
        svc.save()
        return {"applied": False, "written": [], "failed": failed, "version": int(svc.doc.get("version") or 0), "reason": ""}
    record = svc.commit(user_request=words, smith_interpretation=f"write the phone screens: {', '.join(sorted(done))}",
                        before=before, affected=sorted(set(committed)))
    try:
        project_native(svc.doc, svc.output_dir)
    except Exception as exc:  # noqa: BLE001 - written in the document; projected again by the next build
        logger.warning("[smith] native project not refreshed after the phone screens: %s", exc)
    return {"applied": True, "written": sorted(done), "failed": failed, "version": int(record["version"]), "reason": ""}


def relayout_pages(svc: Any, routes: Sequence[str], *, app_root: str, request: str,
                   reasoning: Any = None, client_for: Any = None, whole: bool = True) -> dict:
    """Lay out several coded pages again from the start to `request`, at once,
    and commit them as ONE version.

    "Rebuild the layout of every screen to follow Myntra's pattern" was done
    one page per tool call — one, as it turned out, before the turn moved on.
    Each page is written by the engineer that wrote it, against its own
    contract and the application's direction, every action it had held,
    compiled and looked at; the writing runs in parallel, the commit once,
    so the redesign is one change and one undo. Returns `{applied, done,
    failed: {route: reason}, version, committed, native: {route: "updated" | why not}}`.

    `whole=False` CHANGES them instead: each page is edited inside the layout
    it has, the way `recode_page` edits one — the same fault on forty screens
    (a filter that filters nothing, a cursor, a word) fixed by one brief, in
    parallel, as one version. A page whose writer found nothing to change is
    `unchanged: {route: why}`, neither done nor failed.

    A NATIVE APPLICATION'S PHONE SCREENS ARE LAID OUT AGAIN WITH THEIR WEB PAGES: each is written in the same worker,
    saved in the same version, and a screen that cannot be written is said (`native`) without undoing the redesign.
    Before this the redesign changed the web and left the phone as it was."""
    import concurrent.futures as cf

    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.app_sdk import project_code_pages
    from services.blueprint.executors import RunUsage, tiered_router
    from services.blueprint.ui_engineer import CompileError, NeedsWorkflow, compose_page, ensure_sdk, reshape_screen

    root = Path(app_root)
    doc = svc.doc
    unchanged: dict[str, str] = {}
    targets: list[tuple[str, dict, dict]] = []
    failed: dict[str, str] = {}
    for route in dict.fromkeys(str(r).strip() for r in routes if str(r).strip()):
        page = _page_for_route(doc, route)
        row = code_row(doc, str((page or {}).get("id")))
        if page is None:
            failed[route] = "there is no page at this route"
        elif row is None:
            failed[route] = "this page is not written as code"
        else:
            targets.append((route, page, row))
    usage = RunUsage.for_app(svc, phase="change")
    router = tiered_router(reasoning=reasoning)
    ensure_sdk(doc, root)

    def write(route: str, page: dict, row: dict) -> tuple[str, dict | None, str]:
        """One page: its web code, then its phone screen (when the app is native). The screen's outcome is kept in
        `phone[route]`; the return is the web page's, as it always was."""
        llm = client_for() if client_for else router.for_task("page_code", "ui_engineer")
        critic = router.for_task("page_look", "page_reviewer")
        if not getattr(critic, "accepts_images", False):
            critic = None
        try:
            if whole:
                body, spent = compose_page(doc, page, root, llm, brief=request, relayout_of=row,
                                           node="page_code", critic=critic)
            elif row.get("parts"):
                body, spent = reshape_screen(doc, page, root, llm, row, brief=request, critic=critic)
            else:
                body, spent = compose_page(doc, page, root, llm, brief=request, current=row,
                                           node="page_code", critic=critic)
        except NeedsWorkflow as exc:
            return route, None, f"it needs a process the app does not have: {exc.needs}"
        except CompileError as exc:
            return route, None, f"the new layout did not compile: {str(exc)[:300]}"
        except Exception as exc:  # noqa: BLE001 — one page, not the redesign
            logger.exception("[relayout] %s failed", route)
            return route, None, f"{type(exc).__name__}: {str(exc)[:200]}"
        for u, elapsed, *who in spent:
            usage.record(node="page_code", agent=who[0] if who else "ui_engineer", usage=u, elapsed_s=elapsed)
        if not whole and all(str(body.get(k) or "") == str(row.get(k) or "") for k in ("view", "load")) \
                and dict(body.get("parts") or {}) == dict(row.get("parts") or {}):
            unchanged[route] = str(body.get("rationale") or "").strip() or "its writer found nothing to change"
            return route, None, ""
        phone[route] = native_follow(
            svc, with_new_web_page(doc, page, body), page, reasoning=reasoning, usage=usage,
            brief=(f"Lay this screen out again from the start to: {request}. Keep every control and every workflow it already has."
                   if whole else f"Make the same change to this screen: {request}"))
        return route, body, ""

    phone: dict[str, tuple[dict | None, str]] = {}
    written: list[tuple[str, dict, dict]] = []
    tell(reasoning, (f"Laying out {len(targets)} screen(s) again: {request}" if whole
                     else f"Changing {len(targets)} screen(s): {request}"), "step")
    with cf.ThreadPoolExecutor(max_workers=RELAYOUT_WORKERS) as pool:
        futures = [pool.submit(write, route, page, row) for route, page, row in targets]
        for fut in cf.as_completed(futures):
            route, body, why = fut.result()
            if body is None and route in unchanged:
                continue
            if body is None:
                failed[route] = why
            else:
                page = next(p for r, p, _ in targets if r == route)
                written.append((route, page, body))
                tell(reasoning, f"{route} laid out again." if whole else f"{route} changed.", "step")
    if not written:
        return {"applied": False, "done": [], "failed": failed, "version": int(svc.doc.get("version") or 0),
                "committed": [], "native": {}, "unchanged": unchanged}
    before = svc.snapshot()
    committed: list[str] = []
    phone_said: dict[str, str] = {}
    for route, page, body in written:
        application = apply_agent_result(svc, AgentResult(
            task_id=f"TASK-smith-relayout-{page['id']}", agent="ui_engineer",
            proposals=[ArtifactProposal(section="pageCode", natural_key=str(page["id"]), body=body)],
            confidence=1.0), commit=False)
        if not application.applied:
            failed[route] = application.reason or "the new code was refused"
            continue
        committed += list(application.artifacts or [])
        native_body, native_note = phone.get(route, (None, ""))
        if native_body is not None:
            seen = apply_agent_result(svc, AgentResult(
                task_id=f"TASK-smith-relayout-native-{page['id']}", agent="native_engineer",
                proposals=[ArtifactProposal(section="nativeCode", natural_key=str(page["id"]), body=native_body)],
                confidence=1.0), commit=False)
            if seen.applied:
                committed += list(seen.artifacts or [])
                phone_said[route] = "updated"
            else:
                phone_said[route] = f"the phone screen was refused ({seen.reason or 'no reason given'}), so it was left as it was"
        elif native_note:
            phone_said[route] = native_note
    done = [r for r, _p, _b in written if r not in failed]
    if not done:
        svc.doc = before
        svc.save()
        return {"applied": False, "done": [], "failed": failed, "version": int(svc.doc.get("version") or 0),
                "committed": []}
    record = svc.commit(user_request=request, smith_interpretation=(f"lay out again: {', '.join(done)}" if whole
                                                                      else f"change: {', '.join(done)}"),
                        before=before, affected=sorted(set(committed) | {
                            str(p["id"]) for r, p, _b in written if r in done}))
    ensure_sdk(svc.doc, root)
    project_code_pages(svc.doc, app_root)
    if "updated" in phone_said.values():
        try:
            from services.blueprint.native_projection import project_native
            project_native(svc.doc, svc.output_dir)
        except Exception as exc:  # noqa: BLE001 - written in the document; projected again by the next build
            logger.warning("[smith] native project not refreshed after the redesign: %s", exc)
    return {"applied": True, "done": sorted(done), "failed": failed, "version": int(record["version"]),
            "committed": committed, "native": {r: phone_said[r] for r in sorted(done) if r in phone_said},
            "unchanged": unchanged}


def run(output_dir: str, verb: str, *, route: str = "",
        widgets: Sequence[str] = (), request: str = "",
        reasoning: Any = None, entity: str = "") -> dict:
    """One composition, from an `output_dir` — the shape a tool handler needs.

    THE ONLY ENTRY POINT WITH BOTH CALLERS ON IT. The ReAct loop dispatches by
    tool name and `smith_session.run_iteration` dispatches by verb; if each
    loaded the Blueprint and called `apply_change` its own way there would be
    two answers to "what does composing a route do", which is the defect shape
    this session has spent its time removing. Both go through here.

    Returns the `{applied, edited_paths, ...}` envelope the other write tools
    return. A refusal is `applied: False` with a `reason` — never an exception
    that the loop would render as "unknown error" and never a bare success.
    """
    from services.blueprint.service import BlueprintService

    try:
        svc = BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError:
        return {"applied": False, "edited_paths": [],
                "reason": ("this project has no Blueprint yet, so there is no "
                           "screen to compose. It needs defining first.")}

    app_root = str(Path(output_dir) / "app")
    wanted = [str(w).strip() for w in (widgets or []) if str(w).strip()]
    if verb not in VERBS:
        return {"applied": False, "edited_paths": [],
                "reason": f"unknown compose verb {verb!r}; "
                          f"expected one of {', '.join(VERBS)}"}
    # A SCREEN THAT NAMES NO RECORD ADOPTS THE ONE SMITH NAMED — a page made
    # before screens were given one (Test2's Location Data) could otherwise
    # never be prepared: no record, no actions, no workflows to call.
    existing = _page_for_route(svc.doc, route)
    eid = _entity_id(svc.doc, entity)
    if existing is not None and eid and not (existing.get("data") or {}).get("primaryEntity"):
        existing["data"] = {**(existing.get("data") or {}), "primaryEntity": eid}
        svc.save()
    try:
        prepared = prepare_capabilities(svc, route, f"{request} {' '.join(wanted)}",
                                        app_root=app_root, reasoning=reasoning)
    except ComposeError as exc:
        return {"applied": False, "edited_paths": [], "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a tool degrades, it does not crash
        logger.exception("[smith] preparing %s for %s failed", route, verb)
        return {"applied": False, "edited_paths": [], "reason": f"{type(exc).__name__}: {exc}"}
    extra = "".join(
        ([f"; declared {', '.join(prepared['declared'])} on it"] if prepared["declared"] else [])
        + ([f"; created the edit screen {', '.join(prepared['created'])}"] if prepared["created"] else []))
    page = _page_for_route(svc.doc, route)
    # A NEW PAGE IN A CODED APP IS WRITTEN AS CODE TOO. It went to the layout
    # composer (seven minutes), whose tree the frontend then dropped — "I laid
    # out Home" about a page that was not served: "built the discover page it
    # is not there" (UAT jubyt8jk). Declared, put in the menu, then written.
    created = False
    if page is None and verb == "compose_route" and coded_app(svc.doc):
        page = _ensure_page(svc, route, request, entity=entity)
        _into_menu(svc, page, app_root)
        created = True
        # …AND PREPARED LIKE ANY PAGE. The preparation above ran before this
        # page existed and so declared nothing: the actions the request names,
        # and the workflows that perform them, are declared now.
        try:
            again = prepare_capabilities(svc, route, f"{request} {' '.join(wanted)}",
                                         app_root=app_root, reasoning=reasoning)
        except Exception:  # noqa: BLE001 — the page is still written; its controls are held to what exists
            logger.exception("[smith] preparing new page %s failed", route)
            again = {"declared": [], "created": []}
        if again["declared"]:
            extra += f"; declared {', '.join(again['declared'])} on it"
        page = _page_for_route(svc.doc, route) or page
    if page is not None and (code_row(svc.doc, str(page.get("id"))) is not None or coded_app(svc.doc)):
        try:
            out = recode_page(svc, route, app_root=app_root, request=request, wanted=wanted,
                              reasoning=reasoning)
        except ComposeError as exc:
            return {"applied": False, "edited_paths": [], "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001 — a tool degrades, it does not crash
            logger.exception("[smith] rewriting %s failed", route)
            return {"applied": False, "edited_paths": [], "reason": f"{type(exc).__name__}: {exc}"}
        if created and out.get("applied"):
            # A NEW PAGE IS A NEW DOOR, AND EVERY PART OF THE APP HAS TO KNOW IT.
            # The code landed and the rail was written; the sign-in gate, the
            # public menu and the route graph were not, so a public page Smith
            # just built answered with the sign-in screen (Test2's Location
            # Data, 2026-09-28). The whole app in step, and its database.
            from services.smith.sync_app import sync
            try:
                sync(svc, app_root)
            except Exception:  # noqa: BLE001 — the page stands; the next sync catches up
                logger.exception("[smith] bringing the app in step after adding %s failed", route)
        added = out.get("widgets") or []
        did = (f"I rewrote {_where(svc, route)}{extra}"
               + (f", adding {', '.join(added)}" if added else "")
               + (f", but the new screen does not show {', '.join(out['missing'])}" if out["missing"] else "")
               + "."
               + (" The phone screen is changed to match." if out.get("native") == "updated" else "")
               + (f" Note: {out['native']}." if out.get("native") not in (None, "", "updated") else ""))
        return {"applied": out["applied"], "edited_paths": out["committed"],
                "diff_summary": did, "version": out["version"], "reason": out["reason"],
                "missing": out["missing"]}
    # A FIELD THE ENTITY ALREADY HAS NEEDS NO COMPOSER. "Show fathersName on
    # the registration page" asks for a control on a form, and the form is in
    # the layout; putting it there is deterministic. The composer, asked the
    # same thing, re-laid the page out and left the field off it.
    # Either verb: "I cannot see fathersName on the registration page" is
    # read as a recompose as often as an add, and both mean the same thing
    # when the words name a field the entity has.
    if verb in ("add_widgets", "compose_route"):
        from services.smith.field_change import show_field, summary_of
        shown: list[dict] = []
        rest: list[str] = []
        asks = list(wanted) if verb == "add_widgets" else ([request] if _field_named(svc, route, request) else [])
        for w in asks:
            hit = _field_named(svc, route, w)
            if hit is None:
                rest.append(w)
                continue
            ent, fld = hit
            page = _page_for_route(svc.doc, route) or {}
            try:
                out = show_field(svc, str(ent.get("name") or ""), str(fld.get("name") or ""),
                                 page_id=str(page.get("id") or "") or None,
                                 app_root=app_root, reasoning=reasoning)
            except Exception as exc:  # noqa: BLE001 — falls through to the composer
                logger.warning("[smith] could not surface %s on %s: %s", w, route, exc)
                rest.append(w)
                continue
            if out.get("applied"):
                shown.append(out)
            else:
                rest.append(w)
        if shown and not rest:
            paths = sorted({p for o in shown for p in (o.get("edited_paths") or [])})
            return {"applied": True, "edited_paths": paths,
                    "diff_summary": "\n\n".join(summary_of("show_field", o) for o in shown),
                    "version": int(svc.doc.get("version") or 0), "reason": "", "missing": []}
        if verb == "add_widgets":
            wanted = rest
    try:
        if verb == "add_widgets":
            result = add_widgets(svc, route, wanted, app_root=app_root,
                                 request=request, reasoning=reasoning)
            did = f"I added {', '.join(wanted)} to {_where(svc, route)}{extra}"
        elif verb == "compose_route":
            result = compose_route(svc, route, app_root=app_root,
                                   request=request, reasoning=reasoning)
            did = f"I laid out {_where(svc, route)} again{extra}"
            flows = list(getattr(result, "flows", None) or [])
            if flows:
                did += " and placed it in the app's flows: " + ", ".join(f"**{f}**" for f in flows)
    except ComposeError as exc:
        # The composer declining is a real outcome and says so.
        return {"applied": False, "edited_paths": [], "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a tool degrades, it does not crash
        logger.exception("[smith] %s %s failed", verb, route)
        return {"applied": False, "edited_paths": [],
                "reason": f"{type(exc).__name__}: {exc}"}

    # `committed` is what `apply_change` actually reports. An earlier caller
    # read `artifacts`, which ChangeResult does not have, so every successful
    # composition reported nothing changed.
    committed = sorted(getattr(result, "committed", None) or [])
    missing = unshown(svc, route, wanted) if verb == "add_widgets" else []
    if missing:
        did = (f"re-composed {route}{extra}, but the new screen does not show "
               f"{', '.join(missing)}")
    return {
        "applied": bool(getattr(result, "applied", False)),
        "edited_paths": committed,
        "diff_summary": did + (f" — {len(committed)} artifact(s)"
                               if committed else ""),
        "version": getattr(result, "version", 0),
        "reason": str(getattr(result, "reason", "") or ""),
        "missing": missing,
    }
