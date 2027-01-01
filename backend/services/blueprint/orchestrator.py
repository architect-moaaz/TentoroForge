"""Agent orchestration (PRD §26, §28, §71, §72, §94, §102, §103).

§28 is blunt about the failure mode: *"Agents shall not operate in an
uncontrolled swarm."* The plan is a dependency graph, independent work runs
concurrently, and everything else waits its turn.

This module owns the graph and the schedule. It does not call a model — agents
are injected as a callable, so the orchestration logic is deterministic and
testable without a single LLM round-trip. That is §116 applied to control flow:
the model decides *what* an artifact should be, this decides *when* it is built
and *whether* the result is allowed in.

Four responsibilities
---------------------
* **The DAG** (§28) — declared node dependencies, resolved into concurrency
  levels. A cycle is a startup error, not a hang.
* **The state machine** (§94) — *"the orchestration engine controls allowed
  state transitions"*. Illegal transitions raise.
* **Impact analysis** (§71) — given what changed, which artifacts are affected.
  Walks the same reference edges the verification matrix checks, because the
  Application Knowledge Graph (§19) is derived from artifact references rather
  than stored separately.
* **Incremental runs** (§72) — *"avoid rebuilding the entire application for
  every user request"*. Impacted artifacts select a sub-DAG.

Every agent result is committed through :func:`apply_agent_result`, so §30
capability boundaries are enforced here by construction: an orchestrator cannot
route work to an agent in a way that lets it write outside its domain.

On §28's diagram
----------------
The PRD's graph names tiers (Data Model, UX Architecture, Backend, Frontend…)
rather than all eighteen agents of §27. Workflow, business-rules and security
agents appear in §107 step 16 but not in the §28 picture. The DAG below keeps
§28's shape and slots the missing agents into the tier §107 puts them in; those
placements are marked and are the parts to argue with.
"""
from __future__ import annotations

import copy
import functools
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from services.blueprint import approval
from services.blueprint.agent_contract import (
    AgentResult,
    ArtifactProposal,
    ContractViolation,
    InvalidPatternTemplate,
    InvalidWorkflowStep, InvalidBusinessRule, AuthorRefusal,
    apply_agent_result,
    capability_for,
)
from services.blueprint.service import BlueprintInvalid, BlueprintService
from services.build_usage import carrying

# ---------------------------------------------------------------------------
# §94 — application state machine
# ---------------------------------------------------------------------------

STATES: tuple[str, ...] = (
    "DISCOVERY", "CLARIFICATION", "DEFINITION", "BLUEPRINT_REVIEW", "PLANNING",
    "PLAN_REVIEW", "IMPLEMENTATION", "DATABASE_PROVISIONING", "BUILD",
    "VERIFICATION", "PREVIEW", "ITERATION", "READY", "EXPORT_DEPLOY",
    "MAINTENANCE",
)

#: Legal transitions. The forward path is §94's sequence; the extra edges are
#: the loops the rest of the document requires — §73's verify→repair→verify,
#: §70's preview→change→rebuild, and §114's maintenance-time modification.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "DISCOVERY": frozenset({"CLARIFICATION"}),
    "CLARIFICATION": frozenset({"DEFINITION", "DISCOVERY"}),
    "DEFINITION": frozenset({"BLUEPRINT_REVIEW", "CLARIFICATION"}),
    "BLUEPRINT_REVIEW": frozenset({"PLANNING", "DEFINITION"}),
    "PLANNING": frozenset({"PLAN_REVIEW"}),
    "PLAN_REVIEW": frozenset({"IMPLEMENTATION", "PLANNING"}),
    "IMPLEMENTATION": frozenset({"DATABASE_PROVISIONING"}),
    "DATABASE_PROVISIONING": frozenset({"BUILD"}),
    "BUILD": frozenset({"VERIFICATION", "IMPLEMENTATION"}),   # §102 build failure
    "VERIFICATION": frozenset({"PREVIEW", "IMPLEMENTATION"}),  # §73 repair loop
    "PREVIEW": frozenset({"ITERATION", "READY"}),
    "ITERATION": frozenset({"IMPLEMENTATION", "PREVIEW", "READY"}),
    "READY": frozenset({"EXPORT_DEPLOY", "ITERATION"}),
    "EXPORT_DEPLOY": frozenset({"MAINTENANCE", "READY"}),
    "MAINTENANCE": frozenset({"ITERATION"}),                   # §114
}


class IllegalTransition(ValueError):
    """§94 — the orchestration engine controls allowed state transitions."""


def can_transition(src: str, dst: str) -> bool:
    return dst in ALLOWED_TRANSITIONS.get(src, frozenset())


#: §95 — the transitions a user must have authorised, and the gate that
#: authorises each. Only the two edges the PRD puts a gate on: entering
#: implementation (Gate 3) and deploying (Gate 4). Everything else moves on
#: engineering grounds, because §95 is explicit that *"small engineering
#: decisions should not continuously interrupt the user."*
GATED_TRANSITIONS: dict[tuple[str, str], str] = {
    ("PLAN_REVIEW", "IMPLEMENTATION"): "plan",
    ("READY", "EXPORT_DEPLOY"): "deployment",
}


def transition(svc: BlueprintService, dst: str) -> str:
    """Move the application to ``dst``, or refuse."""
    src = svc.doc.get("state", "DISCOVERY")
    if dst not in STATES:
        raise IllegalTransition(f"{dst!r} is not a §94 state")
    if src == dst:
        return dst
    if not can_transition(src, dst):
        raise IllegalTransition(
            f"{src} → {dst} is not permitted; from {src} you may go to "
            f"{', '.join(sorted(ALLOWED_TRANSITIONS.get(src, ()))) or '<nowhere>'}"
        )
    gate = GATED_TRANSITIONS.get((src, dst))
    if gate:
        # §95's gates are only real if something consults them. A gate nobody
        # checks is a UI step, and this is where Gate 3 stops being one.
        approval.require(svc.doc, gate, doing=f"moving to {dst}")

    svc.doc["state"] = dst
    svc.save()
    return dst


# ---------------------------------------------------------------------------
# §28 — the agent dependency DAG
# ---------------------------------------------------------------------------

#: What actually performs a node's work.
#:
#: ``agent``     — a model call through the executor.
#: ``service``   — deterministic platform code. Verification is the §75 matrix,
#:                 not an opinion; routing it through a model would be a
#:                 category error, and its agent writes nothing so any proposal
#:                 it made would be refused anyway.
#: ``projection`` — writes the Blueprint out as artifacts a fixed runtime
#:                 reads. The generated app is not bespoke source: it is a
#:                 scaffold plus vendored engines (data, workflow, UI
#:                 rendering) that interpret Blueprint-derived files at run
#:                 time. So these nodes emit *data* — page schemas, workflow
#:                 definitions, an ORM schema, design tokens, nav flow — not
#:                 code. That makes them deterministic, like every other
#:                 service node; nothing here needs a model.
#:
#:                 The projection is not ported into this package yet, so they
#:                 report blocked. What they are blocked on is porting, not
#:                 inventing a code generator.
NODE_KINDS = ("agent", "service", "projection")


#: What each projection node writes, and which engine consumes it. Grounded in
#: the existing stack: ``services/app_emitter.py`` vendors these packages into
#: ``vendor/@tentoroforge/`` and the scaffold reads their output at runtime.
PROJECTIONS: dict[str, tuple[str, str]] = {
    "backend": ("data.entities + relationships + constraints -> ORM schema, "
                "migrations, seed", "data engine"),
    "frontend": ("pages + components + widgets -> page schemas; navigation -> "
                 "nav-flow.json; designSystem -> tokens", "@tentoroforge/engine"),
    "integration": ("workflows + businessRules -> workflow definitions and "
                    "route wiring", "workflow engine"),
    "install": ("scaffold + vendored engines -> node_modules", "npm"),
    "assemble": ("runtime config + a compiled, booting application",
                 "build/assemble service"),
}


@dataclass(frozen=True)
class DagNode:
    key: str
    agent: str
    depends_on: frozenset[str] = frozenset()
    #: What this node writes. A bare section (`pages`) makes the node that
    #: section's OWNER; `section/part` (`pages/contract`) is a part of a
    #: section another node owns, and is written only because that owner
    #: names it in its `delegates`. One writer per section: the owner writes
    #: everything its delegates do not (see :func:`write_overlaps`).
    #:
    #: The scheduler reads :attr:`sections` — resume, §72's impact and the
    #: observer think in whole sections, so a delegate is re-run, judged and
    #: ordered with its owner exactly as when both named the bare section.
    produces: frozenset[str] = frozenset()
    note: str = ""
    kind: str = "agent"
    #: Author one artifact per subject instead of one for the whole app.
    #: Names a key in :data:`FANOUT`, which resolves the subjects from the
    #: Blueprint. A node without it runs exactly once, as before.
    fanout: str = ""
    #: A node the application can ship without. Its failure is recorded but
    #: does not fail the run or block its dependents — the built app is not
    #: held in `draft` over an artifact that is not the running app itself
    #: (e.g. `testing`, which is verification, and is the last node to spend
    #: the API — so a low credit balance there should not sink a ready build).
    optional: bool = False
    #: Every subject must land. A fan-out otherwise counts as done while any
    #: subject landed — right for pages, one of which can fall back to its
    #: floor, and wrong for the data model: 036farqu's `entity_fields` lost
    #: Member and ConditionEvidence, reported done, and the run spent 22
    #: minutes building pages and workflows on two entities with no columns
    #: before `assemble` refused a form that inserted into nothing.
    whole: bool = False
    #: Sections this node writes that do NOT prove it ran: an object section
    #: whose absence means its defaults (`mobile` — installable, no push), so
    #: a resumed build does not re-run the node over a document written
    #: before the section existed.
    defaulted: frozenset[str] = frozenset()
    #: The parts of an owned section this node leaves to another, as
    #: ``(("section/part", node key), …)``. Each named node declares the part
    #: in its `produces`, and nothing else writes it.
    delegates: tuple[tuple[str, str], ...] = ()

    @property
    def sections(self) -> frozenset[str]:
        """The whole sections this node writes in, owned or delegated."""
        return frozenset(section_of(p) for p in self.produces)


def section_of(path: str) -> str:
    """`pages/contract` is in `pages`; `data.entities` is a section of its own."""
    return path.split("/", 1)[0]


#: The reason a run reports when a person stopped it (`should_stop`).
STOPPED_BY_PERSON = "stopped by the person"


def _n(key, agent, depends_on=(), produces=(), note="", kind="agent",
       fanout="", optional=False, whole=False, defaulted=(), delegates=()) -> DagNode:
    return DagNode(key, agent, frozenset(depends_on), frozenset(produces),
                   note, kind, fanout, optional, whole, frozenset(defaulted),
                   tuple(delegates))


#: §28's graph. Tier names follow the PRD's diagram.
DAG: dict[str, DagNode] = {n.key: n for n in (
    # A DESIGN HELD AS THE SPECIFICATION IS BUILT AS DRAWN (`services/drawn`).
    # Its frames are converted to React views first — the markup is the
    # drawing's, the example content props, the buttons handlers — and what
    # each needs (its contract) is what the data model and the processes are
    # then generated to back. One subject per frame, the shell and the shared
    # components; an application with no such design has none, and the node
    # completes without a call.
    _n("drawn_views", "ui_engineer", (), ("drawnViews",), fanout="drawn_frames",
       note="the design's frames as React views with contracts"),
    # The journey the design draws, as a document the requirements are read
    # from: screens, what each action does and where it leads, what each
    # screen states as its rules.
    # A screen drawn for a phone and again for a desktop is one page: which
    # drawings are the same screen is decided once (`drawn.pairs`).
    # OPTIONAL: unpaired, a phone drawing is a page of its own. A pairing that
    # failed held the journey and the requirements back (DITANS, 2026-10-30).
    _n("drawn_pairs", "ui_engineer", ("drawn_views",), ("drawnPairs",), optional=True,
       note="the phone and desktop drawings of one screen, paired"),
    _n("drawn_flow", "ui_engineer", ("drawn_pairs",), (), kind="service",
       note="the drawn journey, written down for the requirements"),
    _n("requirements", "requirement", ("drawn_flow",), ("requirements",),
       delegates=(("requirements/design-evidence", "figma_intelligence"),)),
    # §51 puts Figma Intelligence upstream of domain, page, entity, workflow
    # and requirement inference — it is the evidence those work from, so it
    # runs beside `requirements` rather than after them. §48 bounds what it may
    # conclude: a design proves a screen exists, not who may use it, so this
    # node writes requirements *with their Figma evidence and a confidence*,
    # and §17 refuses the ones it cannot stand behind.
    #
    # Fans out over connected designs, so a prompt-only application resolves to
    # no subjects and the stage is absent work discovered from the document
    # rather than a flag asking whether to skip.
    #
    # ITS PART OF `requirements` IS THE ROWS A DESIGN EVIDENCES, each citing
    # the frame it rests on; `requirements` owns the section and names this
    # part as left to it.
    _n("figma_intelligence", "figma_intelligence", (), ("requirements/design-evidence",),
       fanout="design_sources",
       note="§48-§51; design evidence, not design decisions"),
    # THE DOMAIN REFERENCE, FIRST. What a practitioner expects of a product in
    # this sub-domain — screens, records, processes, rules, conventions,
    # benchmarks — written from the requirements before anything is modelled,
    # shown at the requirements' review, and held to by every model node
    # (`reference_coverage`): "industry-standard and relevant to its domain"
    # is measured against this, not guessed at.
    _n("domain_reference", "domain_intelligence", ("requirements",), ("domainReference",),
       note="what a practitioner expects of such a product; the model is held to it"),
    _n("application_model", "product_analysis",
       ("requirements", "figma_intelligence", "domain_reference"), ("product", "mobile"), defaulted=("mobile",)),

    # left branch — data
    # ENTITIES ARE NAMED ONCE AND DETAILED ONE AT A TIME. This node names the
    # entities and states the relationships between them — the part that
    # needs every entity in view — and no fields. Measured, the single call
    # that also wrote every field was 88s median and 276s with 28k output
    # tokens on a 21-entity model, and it is the second node on the critical
    # path: everything about data waits on it.
    # It owns `data.entities` and keeps each row's identity — name, table —
    # and leaves the rest of the row to the field author (`pin_entity_set`
    # drops any field it writes; `pin_entity_identity` puts the declared
    # identity back on the author's reply), and the fields a page asks for to
    # `content_fields`.
    _n("data_model", "data_model", ("application_model",), ("data.entities",),
       delegates=(("data.entities/fields", "entity_fields"),
                  ("data.entities/page-asked-fields", "content_fields")),
       note="the entity set and its relationships; fields come per entity"),
    # One call per declared entity, in parallel, each given the whole entity
    # set by name so a foreign key can name what it points at.
    _n("entity_fields", "data_model", ("data_model",), ("data.entities/fields",),
       fanout="entities", whole=True,
       note="fields, keys, enums, sensitivity and constraints, per entity"),
    # NO `database` NODE. It was one model call that wrote the same four
    # constants every time (`engine: postgres`, `provider: neon`, nothing
    # applied, nothing seeded), which no projection and no check read — the
    # tables come from `data.entities`. It sat on the path to the APIs at 75s
    # median and 9 minutes at p90. The section stays in the contract for the
    # documents that carry it.
    # Derived, not authored: mutations from workflows, reads from the data
    # engine, analytics from widgets. See services.blueprint.api_derivation.
    _n("apis", "api", ("entity_fields", "content_fields", "workflow_steps", "page_details", "analytics"), ("apis",),
       kind="service",
       note="endpoints are implied by entities + workflows + widgets"),
    # `codeMap` is a row per artifact, keyed by its id: this projection
    # records the entities and endpoints, and leaves the pages' rows and the
    # workflows' rows to the projections that write those files.
    _n("backend", "backend", ("apis",), ("codeMap",), kind="projection",
       delegates=(("codeMap/pages", "frontend"), ("codeMap/workflows", "integration"))),

    # right branch — experience
    _n("ux_architecture", "solution_architecture", ("application_model",),
       ("modules", "navigation")),
    # §37 — the design language, authored before anything composes against it.
    # It had owners (accessibility, figma_intelligence) but no node, so nobody
    # ever invoked them and `designSystem` stayed empty through every run —
    # which is also what blocks the theme-token projection.
    #
    # ONE WRITER. What the design agent proposes is laid under the two design
    # languages the person chose, read as this node's inputs when its reply
    # lands (`SETTLE`): the organisation's own (`brand_language`) and the
    # design connected to this application (`figma.projection`). They were
    # two service nodes writing the same keys after it, and a person's
    # restyle written by Smith was re-run over by both on the next change.
    _n("design_system", "accessibility", ("application_model",), ("designSystem",),
       delegates=(("designSystem/imagery-photos", "imagery"),),
       note="§37; must precede page design so composition has a language"),
    # THE PICTURES THE DESIGN NAMED, FOUND. The design agent writes what each
    # photograph is of; this looks them up (Unsplash, when the platform has a
    # key) so the page authors are handed URLs and credits, not queries.
    # Its part is the found photograph of each picture — `url`, `thumbUrl`,
    # `credit`; the `query` and `alt` are the design agent's.
    _n("imagery", "accessibility", ("design_system",), ("designSystem/imagery-photos",), kind="service",
       note="the design's photographs, found and credited; nothing without a key"),
    # THE PAGE SET IS DECIDED ONCE AND THE CONTRACTS ARE WRITTEN PER FEATURE.
    # This node answers the slot question — which features exist, which are
    # declined, and for each page its route, pattern, module and entity —
    # and nothing more. Measured, the single call that also wrote every
    # contract was the longest declaration of a build (120s median, 486s and
    # 52k output tokens on a 53-page app), and everything after it waited.
    # A workflow needs a page's id and route to say where it launches; a
    # contract's tasks and states it never reads. So `workflows` depends on
    # this node and runs beside `page_details`.
    #
    # ONE CALL UNTIL IT CANNOT BE. A design of hundreds of drawn screens is
    # declared a module at a time (`page_planner.page_set_parts`): one subject
    # per module the screens were drawn in, and one for the rest. Under
    # `SCREENS_PER_CALL` drawn screens the only subject is the whole set.
    # Whole: a module whose screens were never declared is not a smaller app.
    _n("page_contracts", "page_design", ("ux_architecture", "entity_fields"), ("pages",),
       fanout="page_set", whole=True,
       delegates=(("pages/contract", "page_details"), ("pages/sign-in", "auth_pages")),
       note="the page set: filled or declined per feature, routes decided"),
    # One call per feature — an entity's pages together, so a list and its
    # detail are written as one flow — each given the declared page set so
    # `navigatesTo` can name any page by an id that already exists.
    # Its part of `pages` is each declared page's contract — everything but
    # what the declaration pinned (`pin_page_identity` puts those back).
    _n("page_details", "page_design", ("page_contracts",), ("pages/contract",),
       fanout="page_features",
       note="the contracts: tasks, states, views, actions, widgets, per feature"),
    # SIGNING IN IS A PAGE. `/login` and `/signup` were template files the
    # build never saw — no contract, no design, not in the editor — so every
    # app opened on the same sign-in screen. Declared here, from the security
    # section, for every application with a sign-in: no agent decides whether
    # an app has a login page. The UI engineer then writes them like any page.
    # THE DATA MODEL GROWS TO SERVE THE SCREEN. A page's content plan may need
    # a field its entity lacks (what comes with a tool, its category); it is
    # proposed on the page and added here — before `workflows`, so the form
    # that creates the record asks for it.
    # Its part of `data.entities` is the fields a page asks for that the
    # entity lacks: added, never changing a field the author wrote.
    _n("content_fields", "data_model", ("page_details",), ("data.entities/page-asked-fields",), kind="service",
       note="fields the pages' content plans need, added to their entities"),
    # Its part of `pages` is the `auth` rows, whole; no feature writes them
    # (`_feature_groups`), and it declares only the ones still missing.
    _n("auth_pages", "page_design", ("page_details",), ("pages/sign-in",), kind="service",
       note="the sign-in and create-account pages, declared for every app with a login"),
    # THE ANALYTICS ARE DESIGNED ONCE, WITH THE WHOLE APPLICATION IN VIEW.
    # Every page's contract is written and every entity has its fields, so one
    # call can decide which pages carry numbers — the dashboard, a list's
    # summary strip, a record's history — and write each as a query of
    # measures by dimensions over columns that exist. It was a side effect of
    # `page_details`, one feature at a time, which is why a dashboard (a page
    # about every feature) so often came out empty. `page_layouts` and
    # `page_code` read what it writes; the Data Engine runs it live.
    _n("analytics", "analytics", ("page_details", "entity_fields", "content_fields", "workflows"), ("widgets",),
       note="KPIs, charts and breakdowns per page, as measures by dimensions"),
    # §34 — ONE TREE PER PAGE, FROM THE PAGE'S OWN CONTRACT. No model designs
    # a screen. A page's contract already says what it is for, which entity it
    # shows and which workflows launch from it, and the templates in
    # `template_page` turn exactly that into a tree — a list, a form, a record,
    # or a workspace for everything else — built against the checks a page is
    # held to, so every control runs something. A page bound to a drawn frame
    # is built from the drawing instead (`figma_layout`, also deterministic).
    #
    # This replaced six producers: a whole-app composition sketch, the A2UI
    # composer, UX Pilot, an LLM page author, the retry ladder between them and
    # the template as their last resort. They were the dominant cost and time of
    # a run (~102s a page, 44 pages) for pages the critic then passed none of.
    #
    # After `workflow_steps`, not `workflows`: a Form collects a workflow's
    # inputs, and the inputs are written with the steps.
    _n("page_layouts", "page_template",
       ("page_details", "auth_pages", "content_fields", "analytics", "workflow_steps", "design_system"),
       ("pageLayouts",), kind="service",
       note="§34; one tree per page from its contract, no model call"),
    # §34 — THE DESIGNED PAGE. The layout above is every page's floor; this is
    # the page as a UI engineer writes it — React against the app's UI kit, the
    # component library and an SDK typed from this document — compiled before
    # it is accepted (see `ui_engineer`). First one call decides the whole
    # app's direction, so thirty pages written apart read as one product.
    #
    # Both optional: a direction that fails leaves the engineer the defaults,
    # and a page whose code never compiles keeps its layout — the run is
    # degraded, never stopped. `install` because the compiler lives in the
    # app's node_modules; `workflow_steps` because a form collects inputs.
    _n("ui_direction", "ui_director",
       ("page_details", "design_system", "imagery"), ("composition",),
       optional=True, note="§34; the whole app's look and conventions, one call"),
    # THIS APPLICATION'S OWN PARTS, BEFORE ANY PAGE USES THEM. One call for the
    # whole app, between the direction and the pages: a page assembled from the
    # house kit is the page every other app has, and a page that invents its own
    # panel agrees with no other page. `install` because the kit is type-checked
    # like a page, against the compiler in the app's node_modules.
    _n("component_kit", "kit_engineer",
       ("ui_direction", "install"), ("componentKit",),
       optional=True, note="§34; the app's own parts and palette, one call"),
    _n("page_code", "ui_engineer",
       ("ui_direction", "component_kit", "page_layouts", "workflow_steps", "install",
        "app_flows"), ("pageCode",),
       fanout="pages", optional=True,
       note="§34; each page as React, type-checked against the app SDK"),
    # THE SAME PAGES, FOR THE PHONE. Beside `page_code`, never after it: both
    # read the same Blueprint page and write nothing the other reads, so they
    # run side by side. A fan-out with no subjects completes without calling
    # anything, which is what an application whose `mobile.native` is off gets.
    # `component_kit` is in that list for the same reason the rest of it is:
    # the two must have the SAME inputs or they stop being side by side, and
    # the phone would start a screen while the web's parts were still unwritten.
    # The native screens are built from the native kit, not this one.
    _n("native_code", "native_engineer",
       ("ui_direction", "component_kit", "page_layouts", "workflow_steps", "install",
        "app_flows"), ("nativeCode",),
       fanout="native_pages", optional=True,
       note="one React Native screen per page, against the native SDK and kit (opt-in: mobile.native)"),
    _n("frontend", "frontend", ("page_layouts", "page_code", "native_code"), ("codeMap/pages",), kind="projection",
       note="pattern templates + page contracts -> engine page schemas"),

    # §107 step 16 places workflow and rules alongside backend/API generation;
    # §28's diagram folds them into "Backend". Split out so each agent keeps
    # its own §30 boundary.
    # These depend on the data model, not on endpoints. The original edge ran
    # the other way, which became a cycle the moment endpoints were derived
    # *from* workflows — and the derivation is the correct direction: a
    # workflow describes what the business does, an endpoint is how it is
    # reached.
    # WORKFLOWS ARE DECLARED ONCE AND AUTHORED ONE AT A TIME. This node names
    # them — id, trigger, the page that launches each, the inputs it needs —
    # and nothing else. Measured, the single call that also wrote every step
    # was the longest node of a build (106s median, 576s worst, 42k output
    # tokens on a 35-workflow app) and sat on the critical path twice: pages
    # could not compose until it returned, and it could not start until
    # everything at its level had. A page needs a workflow's identity and
    # contract to wire a button, never its steps; `page_layouts` depends on
    # this node and not on `workflow_steps` for exactly that reason.
    _n("workflows", "workflow", ("entity_fields", "page_contracts", "content_fields", "integrations"), ("workflows",),
       delegates=(("workflows/steps", "workflow_steps"),),
       note="§107 step 16; declares each workflow's identity and contract"),
    # One call per declared workflow, in parallel, each given the node
    # catalog and one workflow to fill in. A step is a catalog node carrying
    # what that node declares it needs, refused at apply otherwise — the same
    # gate as before, now per workflow, so one refused workflow re-asks for
    # one workflow rather than for all thirty-five.
    # Its part is each declared workflow's steps, and an input a step needs
    # that the declaration lacks (`pin_workflow_identity` keeps the rest).
    _n("workflow_steps", "workflow", ("workflows", "api_reference"), ("workflows/steps",),
       fanout="workflows",
       note="§107 step 16; one authored step graph per declared workflow"),
    # THE PATHS BETWEEN THE SCREENS. With the screens and the processes
    # declared, each person's route to each of their goals: where they are,
    # what they do, which process does it, where it takes them. The page
    # writer is told each screen's hand-offs from it, so it waits on this.
    _n("app_flows", "page_design", ("page_details", "workflows", "security"), ("flows",),
       note="the paths people take through the app, screen to screen"),
    # AFTER THE WORKFLOWS ARE DECLARED: a prerequisite ("verified before
    # listing or buying") names the workflows it gates, and before `workflows`
    # there were none to name — 0l133sp2's KYC rule was refused for empty
    # `gates` and dropped on the retry, so nothing was enforced. Nothing waits
    # on rules but `integration` and `memory`, so this costs no time.
    _n("business_rules", "business_rules", ("entity_fields", "workflows"), ("businessRules",),
       note="§107 step 16; not a distinct box in §28"),
    _n("security", "security", ("entity_fields", "integrations"), ("security", "roles", "permissions"),
       note="§100; placed after the data model because permissions guard entities, and after the "
            "integrations because a sign-in through an identity provider names its `auth` row"),
    _n("integrations", "integration", ("application_model",), ("integrations",)),
    # WHAT EACH OUTSIDE SYSTEM'S DOCUMENTATION SAYS, before a step calls it.
    # The manual the person handed over reached the requirements and stopped
    # there; the author of the calls wrote them from memory. Kept beside the
    # Blueprint (`api_reference`), shown to `workflow_steps` and held against
    # every `http_call` step; nothing is written when nothing was documented.
    _n("api_reference", "integration", ("integrations",), (), kind="service",
       note="each outside system's documentation, read into a short reference for the step author"),
    # AND CALLED FOR REAL, where it can be: a reading step whose key is stored.
    _n("service_check", "integration", ("workflow_steps",), (), kind="service",
       note="one real read-only call per outside step whose key is stored, against what the workflow reads"),

    # join
    _n("integration", "backend",
       ("backend", "frontend", "workflow_steps", "business_rules", "security", "integrations"),
       ("codeMap/workflows",), kind="projection"),
    # NO `testing` NODE. It declared tests — names and file paths — that were
    # never written and never run; the one reader counted them against the
    # requirements. About a tenth of a build's spend for a number. Behaviour
    # is proven where it can be: the compiler on every coded page, the dry
    # run of every control's workflow, the build, the boot, and the page
    # review looking at each page as it renders.
    # §20 + §23 — both read off what the Blueprint already carries, so neither
    # is an agent. Placed after authoring and before verification, so the
    # verification report is made against a document that knows what it assumed.
    _n("memory", "memory", ("apis", "workflow_steps", "business_rules"),
       ("decisions", "completeness"),
       kind="service",
       note="§20 decision memory + §23 completeness, both derived"),
    _n("verification", "verification", ("memory",), (), kind="service"),
    # `npm install` reads the scaffold's package.json and the vendored
    # engines, which are the same for every application: it needs nothing an
    # agent writes. With no dependencies it starts with `requirements` and is
    # finished long before there is anything to compile. Measured at one to
    # three minutes, all of which used to sit at the end of the build.
    _n("install", "build", (), (), kind="projection",
       note="scaffold + engines + node_modules, before any agent replies"),
    # The build waits for the join and the install, and for nothing else.
    # `testing`, `memory` and `verification` write to the Blueprint, not to
    # the tree being compiled, so a compile that waited for them was waiting
    # for a report it does not read. §94's state walk still gates PREVIEW on
    # `verification` having run — see `smith.BUILD_WALK`.
    # NAMED FOR WHAT IT DOES. It was `preview`, and it previews nothing: no
    # server is left running and there is no URL at the end of it. What it
    # does is assemble the scaffold around the projected tree, compile it, and
    # prove it starts — which is why a reader asking "what is preview doing
    # here" was asking a fair question.
    _n("assemble", "build", ("integration", "install"), ("runtime",),
       kind="projection"),
    # NO `page_review` NODE. Each page is looked at as it is written, inside
    # `page_code` (`page_look`: rendered with sample data, judged on the
    # screenshots, sent back once). Looking at the BUILT application — the
    # database, every control pressed — is the user's call after the build,
    # taken as "Verify & fix" (`review_coded_pages`).
)}


def section_writers(nodes: Mapping[str, DagNode] = DAG) -> dict[str, list[tuple[str, str]]]:
    """``{section: [(node, what it writes there), …]}``, the owner first."""
    out: dict[str, list[tuple[str, str]]] = {}
    for key, node in nodes.items():
        for path in sorted(node.produces):
            out.setdefault(section_of(path), []).append((key, path))
    for rows in out.values():
        rows.sort(key=lambda r: ("/" in r[1], r[1]))
    return dict(sorted(out.items()))


def write_overlaps(nodes: Mapping[str, DagNode] = DAG) -> list[str]:
    """Every place two nodes would write the same thing. Empty is the rule.

    ONE WRITER PER SECTION. With two, an edit to what one wrote is undone by
    the other the next time it runs: a restyle Smith wrote into the design
    language was laid over again by the company's palette, which had been a
    node of its own after the design agent's. So a section has one owner —
    the one node that names it bare — and anyone else writes in it only a
    part the owner names as left to them, which no other node writes.
    """
    problems: list[str] = []
    owners: dict[str, list[str]] = {}
    parts: dict[str, list[str]] = {}
    for key, node in nodes.items():
        for path in node.produces:
            (parts if "/" in path else owners).setdefault(path, []).append(key)
    for section, keys in sorted(owners.items()):
        if len(keys) > 1:
            problems.append(f"{section}: {', '.join(sorted(keys))} each write the whole section")
    for path, keys in sorted(parts.items()):
        if len(keys) > 1:
            problems.append(f"{path}: written by {', '.join(sorted(keys))}")
        owner = owners.get(section_of(path)) or []
        if not owner:
            problems.append(f"{path}: no node owns {section_of(path)}")
            continue
        left_to = dict(nodes[owner[0]].delegates).get(path)
        for key in keys:
            if left_to != key:
                problems.append(f"{path}: {key} writes it, but {owner[0]} does not leave it to {key}")
    for key, node in nodes.items():
        given = [path for path, _ in node.delegates]
        for path in {p for p in given if given.count(p) > 1}:
            problems.append(f"{key} leaves {path} to more than one node")
        for path, to in node.delegates:
            if section_of(path) not in node.produces:
                problems.append(f"{key} leaves {path} to {to}, but does not own {section_of(path)}")
            if to not in nodes or path not in nodes[to].produces:
                problems.append(f"{key} leaves {path} to {to}, which does not write it")
    named = sorted(parts)
    for i, a in enumerate(named):
        for b in named[i + 1:]:
            if section_of(a) != section_of(b):
                continue
            pa, pb = a.split("/", 1)[1].split("."), b.split("/", 1)[1].split(".")
            if pa[:len(pb)] == pb or pb[:len(pa)] == pa:
                problems.append(f"{a} and {b} overlap")
    return problems


#: How a fanning-out node finds its subjects. Kept here rather than in the node
#: so the DAG stays a description of shape, not a place where documents are
#: read.
FANOUT: dict[str, Any] = {
    # §41 — one call per connected design. A prompt-only application has none,
    # which resolves to no subjects and completes the node without invoking
    # anything.
    "design_sources": lambda doc: [
        s["id"] for s in (doc.get("designSources") or []) if s.get("id")
    ],
    # A deferred module's screens are declared and not written (see `scope`).
    # An `audit_trail` page is the runtime's own screen (`project_audit`),
    # gated to the reviewers; nobody writes code for it.
    # An application that is the phone app alone (`mobile.surface` = native_only) writes no web pages: the web app is
    # only its backend, so no subjects and the node completes without calling anything — the same way `native_pages`
    # is empty for an app with no phone app.
    "pages": lambda doc: [
        p["id"] for p in (doc.get("pages") or [])
        if p.get("id") and p.get("status") != "DEPRECATED"
        and p["id"] not in _deferred_pages(doc)
        and str(p.get("pattern") or "") != "audit_trail"
    ] if _web_pages(doc) else [],
    # The same pages, one native screen each — only when the application asks
    # for a native app (`mobile.native.enabled`); none otherwise.
    "native_pages": lambda doc: native_page_subjects(doc),
    # §107 step 16 — one call per declared workflow.
    "workflows": lambda doc: [
        w["id"] for w in (doc.get("workflows") or [])
        if w.get("id") and w.get("status") != "DEPRECATED"
    ],
    # One call per declared entity.
    "entities": lambda doc: [
        e["id"] for e in ((doc.get("data") or {}).get("entities") or [])
        if isinstance(e, dict) and e.get("id") and e.get("status") != "DEPRECATED"
    ],
    # One call per feature: an entity's pages together, and a page that
    # belongs to no entity (a dashboard, a sign-in, a drawn screen with no
    # primary record) on its own.
    "page_features": lambda doc: page_features(doc),
    # Every frame of a design held as the specification, then its shell and
    # its shared components (`services/drawn/convert`).
    "drawn_frames": lambda doc: _drawn_subjects(doc),
    # The page set: ``[""]`` (one call) unless the drawn screens are too many
    # for one reply, then a module's screens at a time and the rest.
    "page_set": lambda doc: _page_set_parts(doc),
}


def _drawn_subjects(doc: Mapping[str, Any]) -> list[str]:
    from services.drawn.convert import COMPONENTS_KEY, frame_subjects, shell_subjects
    frames = frame_subjects(dict(doc))
    return [*frames, *shell_subjects(dict(doc)), COMPONENTS_KEY] if frames else []


def _drawn_present(doc: Mapping[str, Any], subject: str) -> bool:
    """A frame, the shell or the components are converted once their rows are."""
    from services.drawn.convert import COMPONENTS_KEY
    rows = [v for v in doc.get("drawnViews") or [] if isinstance(v, dict)]
    if subject == COMPONENTS_KEY:
        from services.drawn.components import FORMAT
        return any(v.get("kind") == "component" and v.get("format") == FORMAT for v in rows)
    return any(str(v.get("key")) == subject for v in rows)


def _page_set_parts(doc: Mapping[str, Any]) -> list[str]:
    from services.blueprint.page_planner import page_set_parts
    return list(page_set_parts(dict(doc)))


def _page_set_present(doc: Mapping[str, Any], subject: str) -> bool:
    """A page-set subject is declared once its pages are (see
    `page_planner.page_set_part_present`)."""
    from services.blueprint.page_planner import page_set_part_present
    return page_set_part_present(dict(doc), subject)


def _web_pages(doc: Mapping[str, Any]) -> bool:
    """False only when the application is the phone app alone."""
    from services.blueprint.app_target import web_pages_enabled
    return web_pages_enabled(doc)


def _deferred_pages(doc: Mapping[str, Any]) -> set[str]:
    from services.blueprint.scope import deferred_page_ids
    return deferred_page_ids(doc)


#: The most pages one `page_details` call writes.
#:
#: A FEATURE IS NOT A UNIT OF TIME. Subjects were an entity's pages together,
#: and the node is done when its slowest subject is: HippieKit's Product owned
#: eight pages while most features owned one to three, and every other feature
#: had been written for ten minutes when Product's second attempt landed
#: (2026-09-21, 1,417s into the run against the others' 780s). Three pages is
#: the size most features already are; a larger one is written in parts of
#: that size, side by side, each shown the whole page set so `navigatesTo`
#: still reaches across.
PAGES_PER_SUBJECT = 3

#: Separates a feature from its part: ``ENTITY-003~2``.
PART = "~"

#: Optional nodes that still wait for credit rather than ship their floor —
#: the pages, whose floor is a visibly older application (see `settle`).
PAUSE_ON_CREDIT: frozenset[str] = frozenset({"page_code"})


def _feature_groups(doc: Mapping[str, Any]) -> dict[str, list[dict]]:
    """Each feature's pages, in first-seen order: an entity's pages together,
    and a page that belongs to no entity on its own. An auth page is declared
    whole by `auth_pages` and belongs to no feature."""
    groups: dict[str, list[dict]] = {}
    held = _deferred_pages(doc)
    for page in doc.get("pages") or []:
        if not isinstance(page, dict) or not page.get("id") \
                or page.get("status") == "DEPRECATED" or page.get("pattern") == "auth" \
                or page["id"] in held:
            continue
        key = str((page.get("data") or {}).get("primaryEntity") or "") or str(page["id"])
        groups.setdefault(key, []).append(page)
    return groups


def _parts(pages: list[dict]) -> list[list[dict]]:
    """Pages in parts of at most PAGES_PER_SUBJECT, as even as they go."""
    n = -(-len(pages) // PAGES_PER_SUBJECT)
    size = -(-len(pages) // n) if n else 0
    return [pages[i:i + size] for i in range(0, len(pages), size)] if size else []


def page_subjects(doc: Mapping[str, Any]) -> dict[str, list[dict]]:
    """``{subject: its pages}`` — a feature, or ``feature~n`` for its n-th part."""
    out: dict[str, list[dict]] = {}
    for key, pages in _feature_groups(doc).items():
        parts = _parts(pages)
        if len(parts) == 1:
            out[key] = parts[0]
        else:
            for i, part in enumerate(parts, 1):
                out[f"{key}{PART}{i}"] = part
    return out


def page_features(doc: Mapping[str, Any]) -> list[str]:
    """The subjects `page_details` fans out over, in first-seen order."""
    return list(page_subjects(doc))


def feature_pages(doc: Mapping[str, Any], subject: str) -> list[dict]:
    """The declared pages one `page_details` subject is asked to write."""
    return page_subjects(doc).get(subject, [])


def page_subject_of(doc: Mapping[str, Any]) -> dict[str, str]:
    """``{page id: the subject that writes it}``."""
    return {str(p.get("id")): subject
            for subject, pages in page_subjects(doc).items() for p in pages}


def subjects_for(node: "DagNode", doc: dict) -> list[str]:
    """The subjects a node authors for. ``[""]`` means "once, for the app"."""
    if not node.fanout:
        return [""]
    resolve = FANOUT.get(node.fanout)
    if resolve is None:
        raise KeyError(f"node {node.key!r} declares unknown fanout {node.fanout!r}")
    return resolve(doc) or []


def pending_subjects(node: "DagNode", doc: dict) -> list[str]:
    """The subjects a fan-out node still has to author — resume is *continue*,
    not *redo*, at the subject grain too.

    A subject already present in the node's output section (a page with a
    composed ``pageLayouts`` row) is not re-run, so resuming a run that
    dropped-and-continued composes exactly the pages that failed, without
    re-spending on — or re-composing, and possibly changing — the ones that
    already succeeded. `page_layouts` is the dominant cost of a run and this is
    where re-running "the missing pages" stops meaning "all of them". A `fresh`
    run starts from an empty document, so nothing is present and every subject
    runs; a node that writes once (no per-subject row key) is unaffected."""
    subjects = subjects_for(node, doc)
    authored = _SUBJECT_AUTHORED.get(node.fanout)
    if authored is None:
        return subjects
    return [s for s in subjects if not authored(doc, s)]


class CyclicDag(ValueError):
    pass


def levels(nodes: dict[str, DagNode] = DAG) -> list[list[str]]:
    """Topological generations — each list may execute concurrently (§28).

    Raises rather than looping forever: a cycle in the build plan is a
    programming error that should surface at startup, not at 3am.
    """
    remaining = {k: set(v.depends_on) & set(nodes) for k, v in nodes.items()}
    out: list[list[str]] = []
    while remaining:
        ready = sorted(k for k, deps in remaining.items() if not deps)
        if not ready:
            raise CyclicDag(f"cycle among: {', '.join(sorted(remaining))}")
        out.append(ready)
        for k in ready:
            del remaining[k]
        for deps in remaining.values():
            deps.difference_update(ready)
    return out


def descendants(key: str, nodes: dict[str, DagNode] = DAG) -> set[str]:
    """Every node that transitively depends on ``key``."""
    found: set[str] = set()
    frontier = {key}
    while frontier:
        nxt = {k for k, n in nodes.items()
               if n.depends_on & frontier and k not in found}
        found |= nxt
        frontier = nxt
    return found


# ---------------------------------------------------------------------------
# §71 — impact analysis
# ---------------------------------------------------------------------------

def _entities(doc: dict) -> list[dict]:
    return doc.get("data", {}).get("entities", []) or []


#: Sections whose artifacts participate in the §19 Application Knowledge Graph.
GRAPH_SECTIONS: tuple[str, ...] = (
    "pages", "apis", "workflows", "businessRules", "components", "widgets",
    "tests", "roles", "permissions", "modules", "integrations", "requirements",
    "codeMap",
)


def refs_of(art: dict) -> set[str]:
    """The artifact IDs one artifact points at — one edge set, §19's graph.

    Deliberately module-level rather than a closure inside impact analysis.
    Traceability (§18) asks "what does REQ-034 reach" and impact analysis (§71)
    asks "what does changing ENTITY-008 disturb"; those are two directions
    through *the same* graph. Two copies of this function would let the two
    answers drift apart, and the drift would be invisible — impact analysis
    would skip regenerating something traceability still claimed was covered.
    """
    out: set[str] = set()
    for key in ("requirements", "decisions", "appliesTo", "verifies",
                "launchedFrom", "supportingEntities", "components", "pages",
                "permissions", "users"):
        out.update(art.get(key) or [])
    for key in ("entity", "permission", "module", "primaryEntity", "artifact"):
        val = art.get(key)
        if isinstance(val, str):
            out.add(val)
    data = art.get("data")
    if isinstance(data, dict):
        for key in ("primaryEntity",):
            if isinstance(data.get(key), str):
                out.add(data[key])
        out.update(data.get("supportingEntities") or [])
    for step in art.get("steps") or []:
        if isinstance(step, dict) and isinstance(step.get("entity"), str):
            out.add(step["entity"])
    return out


def graph_pool(doc: dict) -> list[tuple[str, dict]]:
    """Every graph-participating artifact as ``(section, artifact)``."""
    pool = [(s, a) for s in GRAPH_SECTIONS for a in (doc.get(s) or [])]
    pool += [("data.entities", e) for e in _entities(doc)]
    return pool


def impacted_artifacts(
    doc: dict, changed: Iterable[str], *, depth: int | None = None,
) -> set[str]:
    """Artifacts affected by a change, per §71.

    Walks reference edges, so a change to an entity reaches the endpoints that
    serve it, the pages that display it, the workflows that mutate it and the
    tests that cover them.

    ``depth`` bounds how many hops out it goes. ``None`` runs to a fixed point,
    which is the conservative answer and the default — for deciding what to
    *re-verify*, reaching too far only costs time.

    For deciding what to *show the user* and what to regenerate, the fixed
    point is useless. Measured on the ATS fixture: one entity reaches 100+
    artifacts, because every page belongs to a module and every module contains
    every other page, so the closure is nearly the whole application whatever
    you start from. §71's own example is five artifacts, and §72 exists to
    "avoid rebuilding the entire application for every user request" — an
    unbounded answer silently rebuilds it. Callers that need §71's shape pass a
    small depth.
    """
    affected = set(changed)
    frontier = set(affected)
    hops = 0

    while frontier and (depth is None or hops < depth):
        hops += 1
        nxt: set[str] = set()
        for _section, art in graph_pool(doc):
            art_id = art.get("id") or art.get("artifact")
            if not art_id or art_id in affected:
                continue
            if refs_of(art) & frontier:
                nxt.add(art_id)
        affected |= nxt
        frontier = nxt
    return affected


def sections_of(doc: dict, artifact_ids: Iterable[str]) -> set[str]:
    """Which Blueprint sections a set of artifacts lives in.

    Walks the same pool the graph does. Iterating a private list here instead
    would let a section be reachable by impact analysis but never selected for
    regeneration — the artifact would be reported as affected and then quietly
    not rebuilt.
    """
    wanted = set(artifact_ids)
    out: set[str] = set()
    for section, art in graph_pool(doc):
        if section == "codeMap":
            # Not authored by any node; it is what the projections emit.
            continue
        if art.get("id") in wanted:
            out.add(section)
    return out


# ---------------------------------------------------------------------------
# §72 — incremental DAG
# ---------------------------------------------------------------------------

#: §72's own enumeration of what an incremental change affects:
#:
#:     affected requirements, pages, components, entities, APIs, workflows,
#:     rules, tests, source files, database migrations
#:
#: plus the permissions §71's worked example lists under NEW, and the runtime
#: §70 rebuilds at the end of the pipeline.
#:
#: What it leaves out is the interesting part. ``product``, ``designSystem``,
#: ``modules``, ``navigation`` and ``integrations`` are the application's
#: *frame* — what it is, what it looks like, how it is organised, what it talks
#: to. §72 does not list them because adding a business rule does not change
#: any of them.
INCREMENTAL_SECTIONS: frozenset[str] = frozenset({
    "requirements", "pages", "components", "widgets", "pageLayouts",
    # A page's code follows its page: adding a page must give it one.
    "pageCode", "nativeCode",
    # A drawn view is one frame's, converted again when that frame changes.
    "drawnViews", "drawnPairs",
    "data.entities", "data.relationships",
    "data.constraints", "apis", "workflows", "businessRules", "tests",
    # The paths between the screens follow the screens and the processes.
    "flows",
    "codeMap", "database", "runtime", "roles", "permissions", "security",
})


def is_foundational(node: DagNode) -> bool:
    """True when re-running this node would re-author the application's frame.

    Derived from what the node produces rather than listed by name, so a node
    added to the DAG later classifies itself. ``pageLayouts`` counts as
    incremental — §72 says "components", and a composed page is a composition
    of them.

    Only meaningful for agent nodes; service and projection nodes are
    deterministic and cheap, and a projection that does not run leaves the
    application unbuilt.
    """
    return (
        node.kind == "agent"
        and bool(node.sections)
        and not (node.sections & INCREMENTAL_SECTIONS)
    )


def incremental_plan(
    doc: dict, changed: Iterable[str], *,
    also_sections: Iterable[str] = (),
    already_written: Iterable[str] = (),
) -> list[str]:
    """The sub-DAG needed for a change — §72's 'only affected artifacts'.

    Nodes producing an impacted section are re-run, plus everything downstream
    of them. Verification is always included: a change that skipped
    re-verification would leave the §75 matrix asserting a state that no longer
    holds.

    ``also_sections`` covers what §71 calls NEW. An artifact that does not exist
    yet has no section membership to discover, so a change that only *adds*
    things — "add a manager approval step" — would otherwise select an empty
    plan and regenerate nothing. The caller names the sections the new work
    lands in and they seed the plan alongside the impacted ones.

    Foundational nodes (:func:`is_foundational`) are reached only by being
    seeded — never by propagation. Without that, ``descendants`` makes every
    plan the whole DAG, because the graph is a chain::

        requirements -> application_model -> {design_system, integrations,
                                              ux_architecture} -> everything

    so adding one business rule re-authored the design language and the
    integrations list. Measured on ats-live: 19 of 22 nodes for a change that
    added two rules and a field.

    The cut is safe in this DAG's shape, not merely cheap. ``ux_architecture``
    produces ``navigation`` and runs *before* ``page_contracts`` — re-running
    it after a page changed would not see the new page anyway, because
    navigation is authored upstream of pages by construction. And when the
    frame really does move, Smith writes to those sections and the node is
    seeded directly.

    What this gives up is caught rather than lost: a gap between the frame and
    the artifacts is what the §75 matrix is for, and ``verification`` always
    re-runs. §76 flags it instead of a rebuild hiding it.

    ``already_written`` names sections this change has *just authored*. Their
    producing nodes are dropped from the plan; everything downstream stays,
    because downstream genuinely has to consume the new artifacts.

    This is a correctness rule, not an optimisation. When Smith writes a
    business rule from the user's own words (§20), re-running the
    ``business_rules`` agent over the same Blueprint has it re-author that
    section — and §20 is explicit that "future agents must respect accepted
    decisions unless deliberately changed". Regeneration is not a deliberate
    change. Without this, answering a question and having the answer quietly
    overwritten is a single turn away.
    """
    written = set(also_sections)
    # Seeded from what actually changed, NOT from the impact closure.
    #
    # `impacted_artifacts` answers "what might be affected" — the question §71
    # reports to the user. Seeding the plan from it conflates that with "this
    # section's owner must re-author its catalogue", and the two are different
    # claims. On ats-live, changing one component closes over to
    # {businessRules, components, modules, pages, tests, workflows}: a rule is
    # in there because it references a page that contains the component. That
    # made `business_rules` re-author the rule catalogue because a table was
    # made more compact — and `business_rules` depends only on `data_model`, so
    # a component is not one of its inputs at all.
    #
    # Directly: {components, pages}. Propagation to the nodes that really do
    # read those is what `descendants` is for.
    touched_sections = sections_of(doc, set(changed)) | written

    # Two seed rules, because "disturbed by" and "needs re-authoring" are not
    # the same claim.
    #
    # An incremental node is seeded by either: a page whose component changed
    # has to be re-contracted.
    #
    # A foundational node is seeded only by what the change *writes*. Impact
    # analysis reaches a MODULE because that module contains the page that
    # changed — a containment edge, not a dependency — and `sections_of` then
    # reports `modules` as touched. Seeding `ux_architecture` off that has it
    # re-author the module and navigation structure because a table was made
    # more compact. When the frame genuinely moves, Smith writes `modules` and
    # the node is seeded properly.
    seeds = {
        k for k, n in DAG.items()
        if n.sections & (written if is_foundational(n) else touched_sections)
    }
    plan: set[str] = set(seeds)
    for s in seeds:
        plan |= descendants(s)
    plan |= {"verification"} | descendants("verification")

    # Foundational nodes ride in only on their own seed, never on a descendant
    # edge. Filtering after the closure rather than during it keeps every other
    # node reachable *through* them — dropping `design_system` must not hide
    # `patterns`, which sits behind it.
    plan -= {k for k in plan - seeds if is_foundational(DAG[k])}

    # Drop the nodes whose entire output this change already wrote. Their
    # descendants were added above and stay.
    authored = set(already_written)
    if authored:
        plan -= {
            k for k, n in DAG.items()
            if n.sections and n.sections <= authored and n.kind == "agent"
        }

    order = [k for lvl in levels() for k in lvl]
    return [k for k in order if k in plan]


def _section(doc: Mapping[str, Any], path: str) -> Any:
    """Resolve a dotted ``produces`` path such as ``data.entities``."""
    cur: Any = doc
    for part in path.split("."):
        if not isinstance(cur, Mapping):
            return None
        cur = cur.get(part)
    return cur


def _ledger_gated_nodes(nodes: dict[str, DagNode]) -> set[str]:
    """Agent nodes a resumed run cannot judge from section content alone (D-07).

    Two agent nodes that write the SAME section and are INDEPENDENT of each
    other (no dependency path either way) — `requirements` and
    `figma_intelligence` both write `requirements` — cannot be told apart by
    "the section has content": whichever committed first fills it, and on a
    resumed run the other is read as done though it never ran, so its
    contribution is lost (or, when figma_intelligence commits first, the real
    `requirements` authoring is skipped).

    The core pairs are NOT affected: `entity_fields` depends on `data_model`
    (and carries a per-subject authored-check), `page_details` on
    `page_contracts`, `workflow_steps` on `workflows` — the dependency fixes the
    order and the authored-check tells the downstream node apart. Only a node
    with no authored-check that shares all its sections with an INDEPENDENT
    agent node is returned here; for those, the run ledger is the authority.
    """
    agent = {k: n for k, n in nodes.items() if n.kind == "agent" and n.sections}

    def _depends_via(a: str, b: str, seen: set[str] | None = None) -> bool:
        seen = seen or set()
        for d in nodes[a].depends_on if a in nodes else ():
            if d == b or (d not in seen and _depends_via(d, b, seen | {d})):
                return True
        return False

    gated: set[str] = set()
    for key, node in agent.items():
        if node.fanout and _SUBJECT_AUTHORED.get(node.fanout) is not None:
            continue  # a per-subject authored-check already disambiguates it
        prod = set(node.sections)
        for other, on in agent.items():
            if other == key:
                continue
            if prod <= set(on.sections) and not _depends_via(key, other) and not _depends_via(other, key):
                gated.add(key)
                break
    return gated


def nodes_recorded_done(output_dir: str | Path) -> set[str]:
    """Nodes the run ledger recorded as finishing — the authority on which node
    actually ran when a shared section cannot say (resume; QA D-07).

    Best-effort: an unreadable or absent ledger yields the empty set, which
    makes :func:`completed_nodes` fall back to its section-only judgement.
    """
    from services.blueprint.run_ledger import LEDGER_DIR

    out: set[str] = set()
    d = Path(output_dir) / LEDGER_DIR
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.jsonl")):
        try:
            for line in f.read_text("utf-8").splitlines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("event") == "node:done" and obj.get("node"):
                    out.add(str(obj["node"]))
        except (OSError, ValueError):
            continue
    return out


def completed_nodes(
    doc: Mapping[str, Any], nodes: dict[str, DagNode] = DAG,
    *, confirmed: set[str] | None = None,
) -> set[str]:
    """Agent nodes whose every produced section already has content.

    Resume means *continue*, not *redo*. A run that died at `testing` had
    already paid for fourteen agent nodes; re-executing them costs the same
    again, and — because a re-run appends to a section rather than replacing
    it — leaves the Blueprint larger each time rather than converging. One
    resumed run took requirements from 31 to 39 and pages from 30 to 34
    without being asked for a single new thing.

    Only ``agent`` nodes are eligible. Projections and services write files
    from what the Blueprint already says: they cost no tokens, they are
    deterministic, and re-running them is how a fix to a projection reaches
    disk at all. Skipping those would preserve the very output the fix was
    meant to replace.

    A node that declares no ``produces`` cannot be judged and so always runs.

    ``confirmed`` — the nodes the run ledger recorded as done (see
    :func:`nodes_recorded_done`). When given, a node whose completion cannot be
    judged from a shared section (:func:`_ledger_gated_nodes`) is done only if
    the ledger recorded it: this is the D-07 fix, so a build killed between two
    independent writers of one section resumes correctly instead of skipping the
    writer that had not run. Absent (the default), behaviour is unchanged, so
    every non-resume caller is untouched.
    """
    gated = _ledger_gated_nodes(nodes) if confirmed is not None else set()
    done: set[str] = set()
    for key, node in nodes.items():
        if node.kind != "agent" or not node.sections:
            continue
        if not all(_section(doc, path) for path in node.sections if path not in node.defaulted):
            continue
        # SHARED SECTION, RESUMED RUN: content is not proof THIS node ran (D-07).
        # A ledger-gated node is done only if the ledger recorded it — except a
        # fan-out with no subjects, which has nothing to author and so is
        # vacuously complete (figma_intelligence on a build with no design).
        if key in gated and key not in confirmed:
            has_work = bool(subjects_for(node, doc)) if node.fanout else True
            if has_work:
                continue
        # A FAN-OUT IS COMPLETE WHEN EVERY SUBJECT IS, NOT WHEN ANY IS.
        #
        # "The section has content" is the right test for a node that writes
        # once. For a node that writes once PER SUBJECT it is wrong by exactly
        # the failures: `page_layouts` ended a run with 4 of 15 pages composed
        # and 11 failed, this read the 4 as "pageLayouts has content" and
        # planned the next run without it — so `frontend` was built from a
        # four-page application and the eleven failed pages were never
        # retried. Resume-not-redo became resume-not-finish.
        #
        # Checked against the rows themselves rather than a count, because a
        # deprecated page leaves a layout behind and a count would call that
        # complete too.
        authored = _SUBJECT_AUTHORED.get(node.fanout)
        if node.fanout and authored is not None:
            if any(not authored(doc, subject) for subject in subjects_for(node, doc)):
                continue
        done.add(key)
    return done


def _code_present(doc: Mapping[str, Any], page_id: str) -> bool:
    """A page is written once it has its `pageCode` row."""
    return any(isinstance(row, dict) and str(row.get("page") or "") == page_id
               for row in doc.get("pageCode") or [])


def _native_present(doc: Mapping[str, Any], page_id: str) -> bool:
    """A page has its native screen once it has its `nativeCode` row."""
    return any(isinstance(row, dict) and str(row.get("page") or "") == page_id
               for row in doc.get("nativeCode") or [])


def native_page_subjects(doc: Mapping[str, Any]) -> list[str]:
    """The pages `native_code` writes a screen for: the pages the web writes
    code for, and only when the application is native (`mobile.native.enabled`).
    One-to-one — a page with a web screen has a native one. The sign-in and sign-up
    pages (at /login and /signup, where the native app's gate sends people) are
    written too, but only as a FRAME: the session cookie flow is the kit's
    `SignInForm` / `SignUpForm`, which the screen must place and cannot replace."""
    from services.blueprint.native_projection import AUTH_FILES, enabled
    if not enabled(doc):
        return []

    def route(p: Mapping[str, Any]) -> str:
        return "/" + str(p.get("route") or "").strip("/")

    from services.blueprint.map_first import covered_by
    from services.blueprint.native_projection import for_phone_roles
    folded = covered_by(doc)      # a page folded into a map-first screen is written as part of that screen
    # A PAGE ONLY A ROLE WITHOUT THE PHONE APP USES gets no phone screen: asking for one wrote twenty
    # screens for the restaurant's and the administrator's web pages that nothing ever showed (Zomato, 2026-11-16).
    return [p["id"] for p in (doc.get("pages") or [])
            if p.get("id") and p.get("status") != "DEPRECATED"
            and p["id"] not in _deferred_pages(doc) and p["id"] not in folded
            and str(p.get("pattern") or "") != "audit_trail"
            and for_phone_roles(dict(doc), p)
            and (str(p.get("pattern") or "") != "auth" or route(p) in AUTH_FILES)]


def _fields_present(doc: Mapping[str, Any], entity_id: str) -> bool:
    """A named entity is detailed once it carries fields. `data_model` and
    `entity_fields` both write `data.entities`; the declaration names and
    relates, the author fills in, and an entity with no fields is one the
    author has not reached."""
    return any(isinstance(e, dict) and e.get("id") == entity_id and bool(e.get("fields"))
               for e in (doc.get("data") or {}).get("entities") or [])


def _contracts_present(doc: Mapping[str, Any], subject: str) -> bool:
    """A declared page is authored once it carries its `states`: the
    declaration decides that a page exists and where, the contract says what
    it must handle, and `states` is the one field every contract declares
    ("empty and error states up front") that no declaration writes."""
    pages = feature_pages(doc, subject)
    return bool(pages) and all(bool(p.get("states")) for p in pages)


def _steps_present(doc: Mapping[str, Any], workflow_id: str) -> bool:
    """A declared workflow is authored once it carries steps. `workflows`
    and `workflow_steps` both write the `workflows` section, so "the section
    has content" is true the moment the first has run; what the second owes
    is the step graph, and that is what is checked."""
    return any(isinstance(row, dict) and row.get("id") == workflow_id
               and bool(row.get("steps"))
               for row in doc.get("workflows") or [])


#: For a fan-out node, whether one subject's artifact has been authored. Only
#: fan-outs that can be judged per subject are listed; one that cannot (a
#: design source's requirements carry `evidence`, not a source id) keeps the
#: section-level rule above, which is the behaviour every run had before this
#: existed.
_SUBJECT_AUTHORED: dict[str, Callable[[Mapping[str, Any], str], bool]] = {
    "pages": _code_present,
    "native_pages": _native_present,
    "workflows": _steps_present,
    "page_features": _contracts_present,
    "entities": _fields_present,
    "page_set": _page_set_present,
    "drawn_frames": _drawn_present,
}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

@dataclass
class TaskSpec:
    """One unit of work handed to an agent."""

    task_id: str
    node: str
    agent: str
    attempt: int = 1
    #: The artifact this call is for, when the node fans out. ``build_prompt``
    #: narrows the context to it, so a per-page call carries one page rather
    #: than eighteen.
    subject: str = ""
    #: Why the previous attempt was rejected. Rejecting a proposal only
    #: improves the next one if the next one is told what was wrong —
    #: otherwise a retry re-runs an identical prompt and reproduces the
    #: identical mistake, which is exactly what it did.
    feedback: str = ""
    #: What Smith is asking of this call beyond the node's standing task —
    #: a change to an artifact that already exists, and what to keep. Empty
    #: on a build; set when a conversation re-runs one node ("restyle the
    #: design system: primary colour green"). Feedback is about the last
    #: attempt; a brief is about this one.
    brief: str = ""
    #: What this subject currently has in the document, as
    #: ``({section, natural_key, body}, ...)`` — set only on an observer
    #: repair, so the author can EDIT its accepted answer rather than write
    #: it again (see ``artifact_patch``). Empty on a first pass and on a retry
    #: after a refusal, where there is no accepted answer to edit.
    current: tuple = ()
    #: An observer repair — a targeted fix against named findings, run one
    #: effort notch below the node's own (see ``executors.for_repair``).
    repair: bool = False
    #: The last try at a reply a check refused the same way twice, or until
    #: its attempts ran out: on the strongest model (``executors.escalated``).
    escalate: bool = False


@dataclass
class RunReport:
    completed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    #: Skipped node -> the dependencies that never completed. Kept beside
    #: ``skipped`` rather than folded into it so the list stays node keys a
    #: caller can test membership against.
    skipped_because: dict[str, str] = field(default_factory=dict)
    #: Failed node -> why. The reason was already being computed and then
    #: thrown away: the exception went into the retry's feedback and the report
    #: recorded only a name, so a rate limit and a malformed envelope looked
    #: identical. Four nodes failed consecutively on one run and there was
    #: nothing in the output to tell a transport fault from a content one.
    failed_because: dict[str, str] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)
    #: Failed node -> the refusal it could not get past. A check refused the
    #: author's work and the attempts ran out — or the same refusal came back
    #: twice, which no further asking changes. Kept apart from `failed`
    #: because it is the one failure that may be the platform's own: Refund
    #: And Chargeback's writer named every page's roles and the platform
    #: removed them before the check read them (2026-10-20). Recorded as an
    #: incident the cockpit shows, and said to the person as that.
    stuck: dict[str, str] = field(default_factory=dict)
    #: Node -> what the build settled for when a check's safe way through was
    #: taken on the last attempt (`AuthorRefusal.settle`), a line each.
    settled: dict[str, list[str]] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)
    #: Blocked node -> what it is waiting to be told. A node that STOPS TO ASK
    #: recorded only its name, and the question went into `change_requests`
    #: where nothing routed it anywhere.
    #:
    #: Measured: `data_model` returned four proposals at confidence 0.20 and
    #: §17 held them — "confidence 0.20 is below the clarification threshold of
    #: 0.40" — which is the policy working exactly as written. Everything
    #: downstream (database, page_contracts, workflows, page_layouts, frontend)
    #: was skipped, the run ended in 156 seconds, and the only trace anywhere
    #: was the word `data_model` in a list. Reconstructing the reason meant
    #: re-running the agent.
    #:
    #: A run that stops to ask and a run that stops dead must not look the
    #: same, which is this session's defect in its purest form: the system
    #: behaved correctly and said nothing.
    blocked_because: dict[str, str] = field(default_factory=dict)
    change_requests: list = field(default_factory=list)
    #: What the run corrected about itself, as {node, retired}. A change
    #: request that was ACTED ON rather than filed — see
    #: `services.blueprint.corrections`.
    corrections: list = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    #: Optional node -> why it failed, having been allowed through. The app
    #: SHIPPED WITHOUT IT: `testing` is verification, not the running app, so a
    #: failure there (a low credit balance, a transient fault) is recorded here
    #: rather than in `failed`, and does not hold a built application in `draft`.
    degraded: dict[str, str] = field(default_factory=dict)
    #: Node -> the observer's verdict on it (§73, closed at the node). Every
    #: agent node the observer watched has an entry, passing or not, so a
    #: report can be read for what was judged and not only for what failed.
    observed: dict[str, dict] = field(default_factory=dict)
    #: Labels the observer sent back to their author and then passed.
    repaired: list[str] = field(default_factory=list)
    #: Label -> what stayed wrong after every repair round. The artifact is
    #: flagged OUT_OF_SYNC (§76) and left as its author last wrote it; it is
    #: not a failure of the run, because nothing was lost — it is a divergence
    #: the report names rather than a repair the platform hid.
    unrepaired: dict[str, str] = field(default_factory=dict)
    #: Why the run stopped before its plan was done, when the API could not
    #: be paid rather than because anything went wrong with the work. Nothing
    #: authored is lost: what completed is in the Blueprint, what did not is
    #: in `skipped` with this reason, and the next run continues from there.
    paused_because: str = ""

    @property
    def ok(self) -> bool:
        return not self.failed and not self.blocked and not self.paused_because


import logging

logger = logging.getLogger(__name__)


def _run_id() -> str:
    """A run's own name. Time-ordered so `runs()` sorts newest-first without
    reading any of them."""
    import time as _t
    import uuid as _u

    return _t.strftime("%Y%m%d-%H%M%S", _t.gmtime()) + "-" + _u.uuid4().hex[:6]


def _landed(svc: Any, key: str, subject: str) -> str:
    """One line on what `subject` is now that it is written (see `landed`)."""
    from services.blueprint.landed import summarize_subject
    try:
        with svc.lock:
            return summarize_subject(svc.doc, key, subject)
    except Exception:  # noqa: BLE001 — a summary is a courtesy
        return ""


def _note(ledger: Any, method: str, *args: Any) -> None:
    """Record if there is a ledger. Never raise: the ledger describes the run,
    it does not get to end it.

    A bare `except` here hid the ledger's own bug — `node_done` took its second
    argument keyword-only, every call raised TypeError, and the ledger recorded
    plans and failures but never a start or a completion. A programming error
    in the recorder is not the same as the recorder being unavailable, so the
    first is logged and only the second is quiet.
    """
    if ledger is None:
        return
    try:
        getattr(ledger, method)(*args)
    except TypeError as exc:  # a wrong call is OUR bug, not a bad disk
        logger.warning("[ledger] %s(%s) rejected: %s", method,
                       ", ".join(map(repr, args))[:80], exc)
    except Exception:  # noqa: BLE001 — disk full, read-only volume, …
        pass


Executor = Callable[[TaskSpec], AgentResult]


#: Nodes that cannot work without the app's toolchain on disk: they compile
#: what they write before handing it back.
NEEDS_TOOLCHAIN: frozenset[str] = frozenset({"page_code", "native_code"})


def toolchain_ready(app_root: str | None) -> bool:
    """Is there a TypeScript compiler under ``app_root``?

    The same question `ui_engineer` asks before it compiles, asked early
    enough to do something about it."""
    import shutil

    if not app_root:
        return False
    return bool(shutil.which("tsc", path=str(Path(app_root) / "node_modules" / ".bin")))


def with_toolchain(order: Sequence[str], app_root: str | None) -> list[str]:
    """`install` back in the plan when something needs it and it is gone.

    A COMPLETED NODE IS NOT A PRESENT ARTIFACT. `install` produces no
    Blueprint section, so `completed_nodes` cannot judge it and
    `incremental_plan` never seeds it — it is foundational, reached only by
    being written to. That is right until its output stops existing: the app
    tree is re-projected by `frontend`/`backend`, and `node_modules` does not
    survive every such rewrite.

    On kkb5mzo3 (2026-11-02) `page_code` ran at 14:05 against a tree with no
    compiler and failed all 18 pages with "install has not run"; `assemble`
    reinstalled it at 14:15, ten minutes too late, and the run still reported
    18 of 19 nodes complete with nothing failed. The graph believed a node
    whose output had been deleted.
    """
    plan = list(order)
    # NO APP ROOT, NO CLAIM. A caller that projects nowhere (every unit test
    # of the scheduler, and `--dry-run`) has no tree to inspect and no tree to
    # install into; adding `install` there only makes it unrunnable and takes
    # its dependents down with it.
    if not app_root:
        return plan
    if "install" in plan or not any(n in NEEDS_TOOLCHAIN for n in plan):
        return plan
    if toolchain_ready(app_root):
        return plan
    logger.warning("[run] %s needs a compiler and there is none under %s — running `install` first",
                   ", ".join(n for n in plan if n in NEEDS_TOOLCHAIN), app_root)
    return ["install", *plan]


def _run(
    svc: BlueprintService,
    executor: Executor,
    *,
    plan: Sequence[str] | None = None,
    max_attempts: int = 2,
    commit: bool = False,
    user_request: str = "",
    app_root: str | None = None,
    observer: Callable[[dict], None] | None = None,
    observer_agent: Any = None,
    should_stop: Callable[[], bool] = lambda: False,
    show_first_page: bool = False,
) -> RunReport:
    """Execute a plan in dependency order.

    ``should_stop`` is asked before each round of the scheduler; when it says
    so the run pauses as for an outage — nothing new is sent, what is in
    flight lands, every node not started is skipped with the reason, and the
    report says ``paused_because`` — so a person's Stop ends a build at its
    next step instead of only closing the stream that watched it.

    ``show_first_page`` puts a person in the loop where only a model was.
    Pages fan out, so by the time anyone could look at one, eleven exist and
    looking is worth nothing. With it on, the first page is written and
    looked at ALONE and the run then pauses carrying its screenshot: a person
    sees what the whole application is about to be built like while changing
    it still costs one page. Resuming composes the rest — `pending_subjects`
    already skips what a prior run authored. Off by default, because an
    unattended build must never stop to ask.

    ``executor`` performs the actual agent call — injected so this module never
    depends on an LLM. Retries are bounded by ``max_attempts`` (§103: tasks must
    be retryable) and are safe because agent results are idempotent by natural
    key (§29 + the ID allocator).

    A node whose dependencies did not complete is **skipped**, not attempted.
    §28's whole point is that running downstream work on missing inputs is how
    a swarm produces confident nonsense.

    ``observer`` watches the run's ledger as it is written — every line that
    reaches disk reaches the observer first. That is how the virtual office
    animates: it reads this same account rather than keeping its own, so a node
    outcome recorded here cannot be missing from the picture.

    ``observer_agent`` is a :class:`services.blueprint.observer.Observer`, or
    nothing. With one, every agent node's outcome is judged the moment its
    last subject lands — on a worker, while the rest of the graph carries on —
    and a node the observer fails is sent back to its author with the findings
    before anything downstream starts (§73). Injected for the same reason the
    executor is: with no critic it costs nothing and calls no model, so the
    loop is testable; with one it is the same loop with a judgement in it.
    """
    order = list(plan) if plan is not None else [k for lvl in levels() for k in lvl]
    # A node that compiles needs a compiler; see `with_toolchain`.
    order = with_toolchain(order, app_root)
    in_plan = set(order)
    report = RunReport()
    done: set[str] = set()

    # THE ACCOUNT OF THIS RUN, ON DISK, AS IT GOES. `report` is complete and
    # then discarded when this returns, so a run that ends abnormally leaves
    # nothing to read. See services/blueprint/run_ledger.
    from services.blueprint.run_ledger import RunLedger

    ledger = RunLedger(svc.output_dir, _run_id(),
                       phase="build" if commit else "dry", observer=observer)
    ledger.planned(order)
    # WHERE AN EXECUTOR CAN FIND THE LEDGER. A page looked at as it is
    # written (`page_look`) happens inside the executor, which was built
    # before the run and has no ledger of its own; the run's is here for it.
    svc.run_ledger = ledger

    # A PULSE WHILE THE LONG STEPS RUN. page_layouts and the observer repair go
    # minutes between events, so the ledger fell silent and a live run looked
    # dead — a status poll showed no progress and a restart guard killed a build
    # that was still composing. A daemon heartbeat keeps the ledger's mtime
    # fresh while the run is alive, and stops with it. Best-effort throughout.
    import threading

    _hb_stop = threading.Event()

    def _heartbeat() -> None:
        while not _hb_stop.wait(_HEARTBEAT_SECONDS):
            try:
                ledger.heartbeat()
            except Exception:  # noqa: BLE001 — a pulse must not break the run
                pass

    _hb = threading.Thread(target=_heartbeat, name="forge-run-heartbeat",
                           daemon=True)
    _hb.start()

    # §28's graph declares which nodes are independent; `_execute` starts a
    # node the moment its in-plan dependencies are complete, recomputed there
    # because a plan is a subset and because a node that failed must never
    # release its dependents.
    try:
        return _execute(svc, executor, order, in_plan, report, done, ledger,
                        max_attempts=max_attempts, commit=commit,
                        user_request=user_request, app_root=app_root,
                        observer_agent=observer_agent, should_stop=should_stop,
                        show_first_page=show_first_page)
    except BaseException as exc:
        # THE LINE THAT WAS MISSING. A run that raises out of here used to
        # leave nothing at all — the report died with the call, the registry
        # forgot it after two minutes, and the only evidence was which
        # Blueprint sections had not been written. Three post-mortems started
        # from there and one of them reached the wrong conclusion.
        ledger.crashed(exc)
        raise
    finally:
        _hb_stop.set()


#: Nodes whose first subject a person is shown before the rest are written.
#: Only the page writer: the others fan out over contracts and fields, where
#: seeing one tells you nothing about the ten behind it.
SHOWN_FIRST: frozenset[str] = frozenset({"page_code"})


def _shot_of(app_root: str | None, subject: str) -> str:
    """The newest screenshot of this page, for the person the run paused for."""
    if not app_root or not subject:
        return ""
    # `.forge` sits BESIDE the app tree, not in it: app_root is <output>/app.
    out = Path(app_root).parent
    # By the round's number: as text, look-10 sorts before look-2.
    def round_of(shot: Path) -> int:
        tail = shot.parent.name.rpartition("-")[2]
        return int(tail) if tail.isdigit() else -1
    shots = sorted(out.glob(f".forge/look/{subject}/look-*/desktop.png"), key=round_of)
    return str(shots[-1]) if shots else ""


def _execute(
    svc: BlueprintService,
    executor: Executor,
    order: list[str],
    in_plan: set[str],
    report: RunReport,
    done: set[str],
    ledger: Any,
    *,
    max_attempts: int,
    commit: bool,
    user_request: str,
    app_root: str | None,
    observer_agent: Any = None,
    should_stop: Callable[[], bool] = lambda: False,
    show_first_page: bool = False,
) -> RunReport:
    """The scheduler. Split from `run` so the ledger can record a crash.

    EVENT-DRIVEN, NOT WAVES. A node starts the moment its own in-plan
    dependencies are done, and a subject goes round again the moment its
    proposal is rejected. The wave loop this replaces grouped nodes into
    topological levels and waited for the slowest call in a level before
    anything in the next level began — and, inside a level, held every retry
    until every first attempt had returned. Measured on a 23-page build, that
    left `page_layouts` at one to four calls in flight for the last 400 of its
    727 seconds: the width was 12, the shape of the loop spent it.

    Two things stay exactly as they were. Calls run on worker threads and
    NOTHING ELSE does: every apply, and every deterministic node, runs on this
    thread under the document's lock, so the Blueprint has one writer. And a
    node whose dependency did not complete is skipped, never attempted (§28).

    What changes is apply ORDER: results apply as they arrive. Ids come from
    natural keys (§12), so a re-run returns the same id whatever the order;
    what a fresh document numbers first is now whichever proposal landed
    first. The one place order still carries meaning is two nodes writing the
    same section — `requirements` and `figma_intelligence` both write
    `requirements` — and for those, :func:`_yields_to` holds the later node's
    results until the earlier one has finished, so their numbering is the
    plan's, not the network's.

    THE OBSERVER SITS BETWEEN "FINISHED" AND "DONE". A node whose calls have
    all landed is *finished*; with an observer it is not *done* — nothing
    downstream may start — until the observer has judged it and every
    subject it failed has been re-authored and judged again, or the rounds
    are spent and what is left is flagged. The judgement runs on a worker
    like any call, so the rest of the graph keeps moving; only the node's
    own dependents wait, which is exactly §28's rule. A declaration node
    whose section a later node is still authoring (`data_model` before
    `entity_fields`) is not judged on its own — the author is.
    """
    from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

    from services.blueprint.observer import (
        OBSERVER_AGENT, RepairTask, flag_unrepaired,
    )

    started: set[str] = set()
    finished: set[str] = set()
    runs: dict[str, _NodeRun] = {}
    futures: dict[Future, TaskSpec] = {}
    #: Results held back by :func:`_yields_to`, in arrival order.
    deferred: list[tuple[TaskSpec, Any]] = []
    #: Future -> "observe" | "repair" for the observer's own traffic; a
    #: future absent here is an ordinary call.
    kinds: dict[Future, str] = {}
    watches: dict[str, _Watch] = {}
    #: Set once the API says it cannot be paid: nothing new is sent, what is
    #: in flight is allowed to land, and the run ends with the reason.
    paused: list[str] = []
    #: Future -> the subjects an "observe" future is judging.
    judging: dict[Future, list[str]] = {}
    #: The "observe" futures that are a node's closing sweep.
    sweeps: set[Future] = set()
    rounds = int(getattr(observer_agent, "rounds", 1) or 1)

    def ready() -> list[str]:
        if paused:
            return []
        return [
            key for key in order
            if key not in started
            and {d for d in DAG[key].depends_on if d in in_plan} <= done
        ]

    def settle_optional(key: str) -> None:
        # AN OPTIONAL NODE NEVER HOLDS THE APPLICATION IN DRAFT. If it failed,
        # count it done anyway — its dependents (the deterministic tail:
        # memory, verification, preview) run, the run stays `ok`, and the
        # built app reaches `ready`. The failure is not hidden: it moves to
        # `degraded`, which the report still carries. `testing` is the case
        # that matters — verification, not the running app, and the last node
        # to spend the API.
        if not DAG[key].optional or key in done:
            return
        labels = [key] + [
            lbl for lbl in list(report.failed) if lbl.startswith(f"{key}:")
        ]
        for lbl in labels:
            if lbl in report.failed:
                report.failed.remove(lbl)
                report.degraded[lbl] = report.failed_because.pop(lbl, "")
        done.add(key)
        logger.warning(
            "[%s] optional node failed and was shipped without: %s",
            key, "; ".join(report.degraded.get(lbl, "") for lbl in labels)[:200],
        )

    def finish(pool: ThreadPoolExecutor, key: str) -> None:
        state = runs[key]
        finished.add(key)
        # NOT JUDGED WHEN NOTHING CAN BE DONE ABOUT THE VERDICT. A node whose
        # repair rounds are zero was still sent to the critic on every
        # subject, and the only thing the verdict could become was a note. On
        # a four-page build that was 4 of 29 observer calls, 13% of the
        # observer's cost and 105 seconds, with no repair behind any of them;
        # it grows with the page count. `page_layouts` is the node, and its
        # rounds were set to zero on measurement (149 composed pages judged,
        # none passed after repair). The page is still held to its contract
        # and its floor when it is composed — that is where its correctness is
        # enforced — and still checked by `verification` at the end.
        if key in watches and _applied(state):
            # Its subjects were judged as they landed; what is left is what
            # needs all of them — the graph checks and the coverage pass.
            observe(pool, key, _applied(state), mode="sweep")
            return
        if (observer_agent is not None
                and OBSERVER_ROUNDS_BY_NODE.get(key, 1) != 0
                and _watchable(key, state, order, in_plan, finished)):
            observe(pool, key, _applied(state))
            return
        if key in watches:
            # Judged early, then every subject failed: nothing to sweep.
            watches[key].authoring = False
            advance(pool, key)
            return
        complete(key)

    def judge_early(key: str, state: _NodeRun) -> bool:
        """Whether a fan-out subject is judged the moment it lands.

        ONE SLOW SUBJECT USED TO HOLD EVERY VERDICT. A node was judged when
        its last subject landed, so a feature written at 606s waited for one
        written at 1,417s before anyone looked at it, and its repair started
        after that (HippieKit, 2026-09-21: every page_details verdict at
        1,538s; workflow_steps the same at 2,161s). A subject's own judgement
        needs only its own output and the requirements its author was given,
        so it starts as soon as that output exists; what needs every subject
        waits for the sweep in `finish`."""
        return (observer_agent is not None
                and OBSERVER_ROUNDS_BY_NODE.get(key, 1) != 0
                and len(state.subjects) > 1
                and _watchable(key, state, order, in_plan, finished))

    def complete(key: str) -> None:
        state = runs[key]
        # Only a node that authored nothing at all has genuinely failed;
        # anything less is a partial result its dependents can still use —
        # unless the node is `whole`, where one missing subject is a hole
        # every dependent would build on.
        if state.subjects and state.failed and (
                len(state.failed) == len(state.subjects) or DAG[key].whole):
            # Every subject failed: the node authored nothing. Recorded with
            # the reasons, because "which of the eighteen stopped it, and why"
            # is the question the ledger exists to answer.
            reasons = [
                report.failed_because.get(f"{key}:{s}" if s else key, "")
                for s in state.failed
            ]
            _note(ledger, "node_failed", key,
                  "; ".join(f"{s}: {r}" if s and r else r for s, r in zip(state.failed, reasons) if r)[:600]
                  or f"{len(state.failed)} of {len(state.subjects)} subjects failed")
        elif key in SETTLE and (failure := _settle_inputs(svc, key)):
            report.failed.append(key)
            report.failed_because[key] = failure
            _note(ledger, "node_failed", key, failure)
        else:
            report.completed.append(key)
            _note(ledger, "node_done", key, len(state.subjects or []))
            done.add(key)
        settle_optional(key)

    def pump(pool: ThreadPoolExecutor, key: str) -> None:
        """Submit queued subjects up to the node's own width."""
        state = runs[key]
        # THE PILOT GOES ALONE. `warm` already sends the leader first, but it
        # releases the rest the moment the leader's reply STARTS streaming —
        # which is what makes the cache warm and what makes it useless as a
        # gate. Under `show_first_page` nothing else is sent until the leader
        # has landed.
        if state.gate and state.leader in state.pending and state.in_flight:
            return
        while state.queue and len(state.in_flight) < FANOUT_CONCURRENCY and not paused:
            subject = state.queue.pop(0)
            attempt = state.attempts.get(subject, 0) + 1
            state.attempts[subject] = attempt
            state.in_flight.add(subject)
            spec = TaskSpec(
                task_id=f"TASK-{key}{':' + subject if subject else ''}-{attempt}",
                node=key,
                agent=DAG[key].agent,
                attempt=attempt,
                subject=subject,
                feedback=state.feedback.get(subject, ""),
                current=state.current.get(subject, ()),
                escalate=subject in state.escalated,
            )
            leads = state.warm is not None and subject == state.leader and attempt == 1
            # After an outage, the re-send waits — on its worker, not here.
            delay = OUTAGE_BACKOFF_S * state.stalled.get(subject, 0)
            futures[pool.submit(carrying(_call_after), delay, executor, spec, state.warm, leads)] = spec

    def start(pool: ThreadPoolExecutor, key: str) -> None:
        started.add(key)
        capability_for(DAG[key].agent)  # §28: no unregistered agents
        node = DAG[key]
        if node.kind in ("service", "projection"):
            # Deterministic, and it mutates the document directly: run here,
            # on the one writing thread, never on a worker. A handler whose
            # work is a process rather than a computation hands back a future
            # (`install`), and the node is in flight until it lands.
            with svc.lock:
                pending = _run_deterministic(
                    svc, key, node, report=report, done=done,
                    app_root=app_root, ledger=ledger)
            if pending is not None:
                futures[pending] = TaskSpec(task_id=f"TASK-{key}", node=key,
                                            agent=node.agent)
                return
            finished.add(key)
            settle_optional(key)
            return
        # Only the subjects not already authored — a resume finishes the pages
        # a prior run dropped, not the ones it composed (see pending_subjects).
        subjects = pending_subjects(node, svc.doc)
        _note(ledger, "node_start", key, len(subjects))
        runs[key] = _NodeRun(subjects=subjects, pending=list(subjects),
                             queue=list(subjects))
        if len(subjects) > 1:
            runs[key].warm, runs[key].leader = threading.Event(), subjects[0]
            runs[key].gate = show_first_page and key in SHOWN_FIRST
        if not subjects:
            finish(pool, key)
            return
        pump(pool, key)

    def settle_deterministic(key: str, outcome: Any) -> None:
        finished.add(key)
        if isinstance(outcome, Exception):
            report.failed.append(key)
            report.failed_because[key] = _reason(outcome)
            _note(ledger, "node_failed", key, _reason(outcome))
        else:
            report.completed.append(key)
            _note(ledger, "node_done", key)
            done.add(key)
        settle_optional(key)

    def pause(reason: str) -> None:
        """Stop sending. Everything already landed stays; the run ends with
        the reason once what is in flight has come back."""
        if paused:
            return
        paused.append(reason)
        _note(ledger, "run_paused", "", reason)
        logger.warning("[run] paused: %s", reason)

    def settle(pool: ThreadPoolExecutor, spec: TaskSpec, outcome: Any) -> None:
        key = spec.node
        if DAG[key].kind != "agent":
            settle_deterministic(key, outcome)
            return
        state = runs[key]
        with svc.lock:
            verdict = _apply_subject(
                svc, key, state, spec.subject, outcome,
                attempt=spec.attempt,
                max_attempts=ATTEMPTS_BY_NODE.get(key, max_attempts),
                commit=commit, user_request=user_request,
                report=report, ledger=ledger,
            )
        state.in_flight.discard(spec.subject)
        if verdict == "paused":
            pause(f"{spec.node}{':' + spec.subject if spec.subject else ''}: {_reason(outcome)}")
            # The subject is not failed; it is still to do. Back in the queue
            # so the tail records it as pending, and the next run sends it.
            state.attempts[spec.subject] -= 1
            state.queue.append(spec.subject)
        elif verdict == "again":
            n = state.stalled[spec.subject] = state.stalled.get(spec.subject, 0) + 1
            state.attempts[spec.subject] -= 1           # the API's failure, not an attempt
            if n > OUTAGE_RETRIES:
                # The outage outlasted what we wait for. Now it is a failure,
                # in the API's own words — not an attempt, and not sent to
                # `_apply_subject`, which would read those words as one more
                # outage and send it round for ever.
                label = f"{key}:{spec.subject}" if spec.subject else key
                report.failed.append(label)
                report.failed_because[label] = f"the API failed this call {n} times: {_reason(outcome)}"
                state.failed.append(spec.subject)
                _note(ledger, "node_subject", key, spec.subject,
                      (state.subjects.index(spec.subject) + 1) if spec.subject in state.subjects else 0,
                      len(state.subjects or [""]), False)
            else:
                state.queue.append(spec.subject)
        elif verdict == "retry":
            state.queue.append(spec.subject)
        elif verdict == "applied" and judge_early(key, state):
            observe(pool, key, [spec.subject], mode="subjects")
        if state.gate and verdict == "applied" and spec.subject == state.leader:
            # THE PILOT HAS LANDED. It has been written and looked at; the
            # rest have not been sent. Stop here so a person sees what the
            # whole application is about to be built like, while changing it
            # still costs one page. Resuming sends the others —
            # `pending_subjects` skips this one.
            state.gate = False
            pause(f"{key}: {_shot_of(app_root, spec.subject) or spec.subject} is the first page "
                  "— look at it before the rest are built. Run again to carry on.")
        pump(pool, key)
        if not state.in_flight and not state.queue:
            finish(pool, key)

    # -- the observer's half ------------------------------------------------

    def observe(pool: ThreadPoolExecutor, key: str, subjects: list[str],
                *, final: bool = False, mode: str = "all") -> None:
        """Judge ``subjects`` of ``key`` on a worker, against the document as
        it is right now. The snapshot is taken here, under the lock, so the
        observer reads what the node finished with and not what the next
        apply writes. ``final``: the check after a subject's last repair,
        which the node does not wait for (see `advance`)."""
        w = watches.setdefault(key, _Watch(
            subjects=list(subjects),
            authored={k: set(v) for k, v in runs[key].authored.items()},
            authoring=mode == "subjects",
        ))
        for subject in subjects:
            # A subject that landed after the watch opened. Never overwrites:
            # after a repair this is the repair's answer.
            w.authored.setdefault(subject, set(runs[key].authored.get(subject, set())))
        if mode == "sweep":
            w.sweeping = True
        else:
            w.observing.update(subjects)
        if final:
            w.final.update(subjects)
        with svc.lock:
            snapshot = copy.deepcopy(svc.doc)
        fut = pool.submit(
            carrying(_observe_with_database), observer_agent, key, app_root, agent=DAG[key].agent,
            subjects=list(subjects), doc=snapshot,
            pending=_pending_sections(in_plan, finished),
            planned=_planned_sections(in_plan), user_request=user_request,
            subject_of=_subject_resolver(DAG[key], snapshot), mode=mode,
        )
        futures[fut] = TaskSpec(task_id=f"OBSERVE-{key}", node=key,
                                agent=OBSERVER_AGENT)
        kinds[fut] = "observe"
        judging[fut] = list(subjects)
        if mode == "sweep":
            sweeps.add(fut)

    def settle_observation(pool: ThreadPoolExecutor, key: str, obs: Any,
                           subjects: list[str], *, sweep: bool = False) -> None:
        w = watches[key]
        if sweep:
            w.sweeping = w.authoring = False
        else:
            w.observing.difference_update(subjects)
            w.final.difference_update(subjects)
        if isinstance(obs, Exception) and sweep:
            logger.warning("[%s] observer sweep failed: %s", key, _reason(obs))
            report.observed[key] = {"node": key, "ok": None, "error": _reason(obs)}
            advance(pool, key)
            return
        if isinstance(obs, Exception):
            # The observer's own failure is not the node's. Recorded, and the
            # subjects it was judging stand as their author left them.
            logger.warning("[%s] observer failed: %s", key, _reason(obs))
            report.observed[key] = {"node": key, "ok": None,
                                    "error": _reason(obs)}
            for subject in subjects:
                w.open.pop(subject, None)
            advance(pool, key)
            return
        _record_observation(report, ledger, obs)
        from services.blueprint.observer import CRITIC_EDGE as _CRITIC_EDGE
        # WHAT THIS NODE CANNOT FIX, SAID ONCE AND KEPT. Deferred findings
        # used to be counted and dropped. The ones the critic raised are the
        # useful kind — "no Patient entity is defined" — so they travel as
        # change requests to the report, where Smith and a person can read
        # them, instead of burning repair rounds on an author that cannot act.
        for f in getattr(obs, "deferred", ()) or ():
            if getattr(f, "edge", "") != _CRITIC_EDGE:
                continue
            key_ = (key, f.section, f.detail)
            if key_ in w.deferred_seen:
                continue
            w.deferred_seen.add(key_)
            report.change_requests.append({
                "section": f.section or "", "reason": f.detail,
                "raisedBy": f"observer:{key}"})
            _note(ledger, "deferred", key, f.section or "", f.detail)
        for subject in obs.subjects:
            label = f"{key}:{subject}" if subject else key
            if sweep:
                found = obs.findings.get(subject) or []
                if not found:
                    # The sweep did not judge the subject itself; its silence
                    # is not a pass.
                    continue
                if subject in w.awaiting or subject in w.observing:
                    # Being repaired or judged right now: these join the
                    # verdict that is on its way.
                    w.extra.setdefault(subject, []).extend(found)
                    continue
            elif w.extra.get(subject):
                obs.findings.setdefault(subject, []).extend(w.extra.pop(subject))
            if obs.findings.get(subject):
                # Did the round that just ran change anything at all? If a repair
                # already ran and came back with the IDENTICAL findings, the
                # re-author moved nothing — a second identical brief will not help
                # (a deterministic defect the agent cannot fix, e.g. a data-model
                # gap). Mark it stuck so `advance` flags it now instead of burning
                # the last round. Compared on identity, not count, so a real
                # re-author whose output merely shifted keeps its full rounds.
                prev = w.last.get(subject)
                if prev is not None:
                    before = prev.findings.get(subject, [])
                    if subject in w.edited:
                        # AN EDIT THAT LEFT A FINDING STANDING IS NOT STUCK —
                        # the rewrite has not been tried. The critic words
                        # the same finding differently each time, so a repeat
                        # is the same artifact and requirement, not the same
                        # text (dogfood bgjyuh1o: RULE-003 / REQ-005 twice,
                        # reworded, and the edit's second try was a condition
                        # that can never be true).
                        if _finding_keys(obs.findings[subject]) & _finding_keys(before):
                            w.rewrite.add(subject)
                    elif _finding_sig(obs.findings[subject]) == _finding_sig(before):
                        w.stuck.add(subject)
                    elif len(obs.findings[subject]) > len(before):
                        # WORSE THAN IT WENT IN. page_contracts went 26 -> 28
                        # -> 32 findings across its two rounds and was marked
                        # done; RefundExecution went 5 -> 2 -> 4 -> 5
                        # (kkb5mzo3, 2026-11-02). A rewrite that adds findings
                        # is trading one gap for another, and the next round
                        # trades again at full price.
                        w.stuck.add(subject)
                w.open[subject] = RepairTask(
                    node=key, agent=DAG[key].agent, subject=subject,
                    feedback=obs.brief(subject),
                )
                w.last[subject] = obs
                w.counts[subject] = len(obs.findings[subject])
            elif subject in w.open and not sweep:
                w.open.pop(subject)
                w.stuck.discard(subject)
                report.repaired.append(label)
        advance(pool, key)

    def _flag(key: str, subject: str, task: Any) -> None:
        """Leave a subject as its author last wrote it, flagged OUT_OF_SYNC."""
        obs = watches[key].last[subject]
        if watches[key].extra.get(subject):
            obs.findings.setdefault(subject, []).extend(watches[key].extra.pop(subject))
        with svc.lock:
            flag_unrepaired(svc, obs, subject)
        why = "; ".join(
            f"{f.edge}: {f.detail}" for f in obs.findings.get(subject, [])
        )[:600]
        report.unrepaired[task.label] = why
        _note(ledger, "unrepaired", key, subject, why)

    def advance(pool: ThreadPoolExecutor, key: str) -> None:
        """Move every subject on by itself: repair what is open, or flag it —
        once its rounds are spent, or as soon as a round leaves it no better
        (see `_Watch.stuck`) — and complete the node when nothing it waits
        on is left.

        SUBJECT BY SUBJECT, NOT ROUND BY ROUND. A round used to wait for its
        slowest repair before judging any of them, so one feature's rewrite
        held every other feature's verdict. Each subject now goes back to the
        critic the moment its own repair lands.

        THE LAST CHECK DOES NOT HOLD THE NODE. After a subject's final repair
        its verdict can only mark it repaired or flag it — nothing is sent
        back again — so no dependent can consume an outcome that is about to
        change (§28). The node completes as soon as only those checks are
        outstanding; they finish on their workers and write their flag.
        """
        w = watches[key]
        limit = OBSERVER_ROUNDS_BY_NODE.get(key, rounds)
        for subject in list(w.open):
            if subject in w.awaiting or subject in w.observing:
                continue
            task = w.open[subject]
            if paused:
                # Left as its author wrote it. Not flagged: nothing judged it
                # wrong after a repair, the API stopped answering.
                w.open.pop(subject)
                continue
            if subject in w.stuck or w.rounds.get(subject, 0) >= limit:
                # EARLY STOP, or rounds spent: flag rather than re-author
                # against a brief that has already failed.
                _flag(key, subject, w.open.pop(subject))
                w.stuck.discard(subject)
                continue
            dispatch_repair(pool, key, subject, task, limit)
        if not w.closed and not w.authoring and not w.sweeping \
                and not w.awaiting and w.observing <= w.final:
            w.closed = True
            complete(key)

    def dispatch_repair(pool: ThreadPoolExecutor, key: str, subject: str,
                        task: Any, limit: int) -> None:
        """Send one subject back to its author with the observer's brief."""
        from services.blueprint.artifact_patch import editable_artifacts
        w = watches[key]
        n = w.rounds[subject] = w.rounds.get(subject, 0) + 1
        # THE ACCEPTED ANSWER, SO THE REPAIR CAN EDIT IT. Read under the
        # lock from what this subject is currently recorded as having
        # written; after a landed repair that is the repaired output.
        with svc.lock:
            try:
                current = () if subject in w.rewrite else tuple(editable_artifacts(
                    svc.doc, DAG[key].sections,
                    w.authored.get(subject, set()),
                    output_dir=getattr(svc, "output_dir", None)))
            except Exception as exc:  # noqa: BLE001 — then it rewrites
                logger.info("[%s] no editable output for %s: %s",
                            key, subject, exc)
                current = ()
        spec = TaskSpec(
            task_id=f"TASK-{task.label}-observer{n}",
            node=key, agent=task.agent, attempt=n,
            subject=subject, feedback=task.feedback, current=current,
            repair=True,
        )
        _note(ledger, "repair", key, subject, n, limit, task.feedback)
        fut = pool.submit(carrying(_call), executor, spec)
        futures[fut] = spec
        kinds[fut] = "repair"
        w.awaiting.add(subject)

    def settle_repair(pool: ThreadPoolExecutor, spec: TaskSpec, outcome: Any) -> None:
        from services.blueprint.artifact_patch import was_edited
        key = spec.node
        w = watches[key]
        w.awaiting.discard(spec.subject)
        from services.blueprint.executors import api_outage
        if isinstance(outcome, Exception) and api_outage(outcome):
            # The API failed the repair call; the author was never asked.
            # The round is given back, and the subject waits for the API.
            w.rounds[spec.subject] = max(0, w.rounds.get(spec.subject, 0) - 1)
            if api_outage(outcome) == "credit":
                pause(f"{key}:{spec.subject} (repair): {_reason(outcome)}")
                w.open.pop(spec.subject, None)      # left as authored; not flagged
            advance(pool, key)
            return
        with svc.lock:
            refused, application = _repair_apply(
                svc, outcome, commit=commit, user_request=user_request, key=key, subject=spec.subject)
            if refused is None:
                # A REPAIR IS THE WHOLE ANSWER, NOT AN ADDENDUM. Ids come
                # from natural keys, so a re-authoring that renames a module
                # or re-spells a constraint's expression is a new artifact
                # beside the old one — measured live: three "Notes" modules
                # and every index constraint twice, which the observer then
                # rightly flagged and could not repair. What the subject
                # authored before and did not re-propose is retired here.
                now = _proposed_identities(outcome, application)
                # …BUT ONLY FOR WHAT IT ANSWERED. A repair whose reply held no
                # pages at all — the edit touched a section the node does not
                # write, and the rewrite came back without its own — retired
                # all seventeen of TCommerce's pages as "superseded"; the
                # product model then showed 0 screens and the build made two
                # (ihf6pjga, forge-v3, 2026-10-05). A section the repair said
                # nothing about is not one it replaced.
                answered = {ident[1] for ident in now}
                stale = {ident for ident in w.authored.get(spec.subject, set()) - now
                         if ident[1] in answered}
                kept = {ident[1] for ident in w.authored.get(spec.subject, set())} - answered
                if kept:
                    logger.warning("[%s] repair of %s returned nothing for %s — what was authored there stands",
                                   key, spec.subject, ", ".join(sorted(kept)))
                # …AND NEVER WHAT IS STILL IN USE. A rewrite that came back with
                # one role and one permission retired the other seven roles and
                # forty-five permissions while every screen still named them
                # (pah7lhfz, forge-v3 2026-10-20). What a live part of the
                # Blueprint points at is not superseded; it was left unsaid.
                in_use = _still_in_use(svc.doc, stale)
                if in_use:
                    logger.warning("[%s] repair of %s left out %d artifact(s) still in use — kept: %s", key,
                                   spec.subject, len(in_use), ", ".join(sorted(str(i[2]) for i in in_use))[:400])
                    stale = stale - in_use
                if stale:
                    _retire(svc, stale,
                            note=f"superseded by the observer's repair of "
                                 f"{spec.task_id}")
                w.authored[spec.subject] = now | {ident for ident in w.authored.get(spec.subject, set())
                                                  if ident[1] in kept}
                if was_edited(outcome):
                    w.edited.add(spec.subject)
                else:
                    w.edited.discard(spec.subject)
        if refused is not None:
            # The author's repair was refused; the original stands, and the
            # next round is told why. Nothing half-applied: apply validates
            # before it commits.
            task = w.open[spec.subject]
            w.open[spec.subject] = RepairTask(
                node=key, agent=task.agent, subject=spec.subject,
                feedback=f"{task.feedback}\n\nYour previous repair was "
                         f"rejected: {refused}",
            )
        else:
            # Verify again — the half of the loop that decides — for this
            # subject alone, now.
            limit = OBSERVER_ROUNDS_BY_NODE.get(key, rounds)
            # While its siblings are still being written, a repaired subject
            # is judged as it was the first time — on its own; the sweep
            # runs the graph checks once they have all landed.
            observe(pool, key, [spec.subject],
                    final=w.rounds.get(spec.subject, 0) >= limit,
                    mode="subjects" if w.authoring else "all")
        advance(pool, key)

    def flush(pool: ThreadPoolExecutor) -> None:
        """Apply what arrived, holding back what must wait its turn."""
        nonlocal deferred
        again: list[tuple[TaskSpec, Any]] = []
        for spec, outcome in deferred:
            if _yields_to(spec.node, order, started, finished):
                again.append((spec, outcome))
            else:
                settle(pool, spec, outcome)
        deferred = again

    pool = ThreadPoolExecutor(max_workers=WAVE_CONCURRENCY)
    try:
        while True:
            if not paused and should_stop():
                pause(STOPPED_BY_PERSON)
            # Start everything that can start, to a fixpoint: a service node
            # completes inline and may have readied its dependents.
            while True:
                due = ready()
                if not due:
                    break
                for key in due:
                    start(pool, key)
            flush(pool)
            if not futures:
                break
            landed, _ = wait(list(futures), return_when=FIRST_COMPLETED)
            for fut in landed:
                spec = futures.pop(fut)
                try:
                    outcome = fut.result()
                except Exception as exc:  # noqa: BLE001 — a deterministic node's own failure
                    outcome = exc
                kind = kinds.pop(fut, None)
                if kind == "observe":
                    settle_observation(pool, spec.node, outcome,
                                       judging.pop(fut, []),
                                       sweep=fut in sweeps)
                    sweeps.discard(fut)
                    continue
                if kind == "repair":
                    settle_repair(pool, spec, outcome)
                    continue
                deferred.append((spec, outcome))
            flush(pool)
    except BaseException:
        # A crash on this thread (a CapabilityViolation is the one that
        # surfaces by design) must not sit behind a dozen model calls still
        # in flight before `run` can record it: drop what is queued, leave
        # what is running to finish on its own, and let the ledger speak.
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)

    # Whatever never started is waiting on something that never completed.
    # Say which dependency stopped it. A plan that quietly drops eight of
    # eighteen nodes reads exactly like one that ran them: the `apis` node was
    # skipped for an unmet dependency during an incremental change and the
    # Blueprint simply kept the endpoints it already had, with nothing to
    # indicate the derivation never ran.
    for key in order:
        if key in done or key in report.failed:
            continue
        if paused:
            # Not a failure and not a dependency: the API stopped. Said so,
            # per node, and the next run picks these up where they stopped.
            state = runs.get(key)
            left = f" ({len(state.queue) + len(state.in_flight)} of {len(state.subjects)} subjects still to author)" \
                if state is not None and state.subjects != [""] else ""
            report.skipped.append(key)
            report.skipped_because[key] = f"paused: {paused[0]}{left}"
            ledger.node_skipped(key, report.skipped_because[key])
            continue
        if key in started:
            continue
        unmet = {d for d in DAG[key].depends_on if d in in_plan and d not in done}
        report.skipped.append(key)
        report.skipped_because[key] = ", ".join(sorted(unmet))
        ledger.node_skipped(key, ", ".join(sorted(unmet)))
    if paused:
        report.paused_because = paused[0]

    ledger.finish(report)
    return report


@dataclass
class _Watch:
    """One node's passage through the observer: what is open, what round."""

    subjects: list[str]
    #: Subject -> repair rounds dispatched for it so far.
    rounds: dict[str, int] = field(default_factory=dict)
    #: Subject -> the repair task it is waiting on (or about to be given).
    open: dict[str, Any] = field(default_factory=dict)
    #: Subject -> the observation that last failed it.
    last: dict[str, Any] = field(default_factory=dict)
    #: Subjects with a repair call out on a worker.
    awaiting: set[str] = field(default_factory=set)
    #: Subjects with a critic check out on a worker.
    observing: set[str] = field(default_factory=set)
    #: Of those, the checks after a last repair — the node does not wait.
    final: set[str] = field(default_factory=set)
    #: The node has completed; later verdicts only record and flag.
    closed: bool = False
    #: Subject -> identities the node's current answer for it consists of.
    authored: dict[str, set[tuple]] = field(default_factory=dict)
    #: Subjects a repair round left no better, so they are flagged now rather
    #: than burning the remaining round — the observer's biggest source of
    #: wasted re-authoring on hard apps (measured: NKit page_layouts).
    #:
    #: Two ways to be no better, and they are different claims:
    #:   * the SAME findings came back (identity) — a second identical brief
    #:     will not move a defect the agent cannot fix;
    #:   * MORE findings came back than went in — the rewrite is trading gaps
    #:     rather than closing them, and another round trades again.
    #: An answer that merely shifted, same count, keeps its full rounds.
    stuck: set[str] = field(default_factory=set)
    #: Subject -> how many findings its last verdict carried, to tell a round
    #: that converged from one that diverged.
    counts: dict[str, int] = field(default_factory=dict)
    #: Subjects whose last repair was an edit.
    edited: set[str] = field(default_factory=set)
    #: Subjects an edit left with a finding the observer had already sent.
    #: Their next repair rewrites in full: an edit that did not clear a
    #: finding once is not the tool to clear it the second time.
    rewrite: set[str] = field(default_factory=set)
    #: Findings already reported as deferred, so a second round's identical
    #: verdict does not repeat them in the report.
    deferred_seen: set[tuple] = field(default_factory=set)
    #: Judged as they land: the node's subjects are still being written, so
    #: it cannot complete however quiet its watch looks.
    authoring: bool = False
    #: The closing sweep (graph checks + coverage) is out on a worker.
    sweeping: bool = False
    #: Subject -> sweep findings that arrived while it was being repaired or
    #: judged; they join its next verdict.
    extra: dict[str, list] = field(default_factory=dict)


def _finding_sig(findings: Iterable[Any]) -> frozenset:
    """A verdict's findings, word for word."""
    return frozenset((f.edge, f.artifact_id, f.detail) for f in findings)


_REQUIREMENT_ID = re.compile(r"\b(REQ-\d+)\b")


def _finding_keys(findings: Iterable[Any]) -> frozenset:
    """What each finding is about — its edge, artifact and the requirement it
    cites first — so the same finding reworded still matches."""
    keys = set()
    for f in findings:
        req = _REQUIREMENT_ID.search(f.detail or "")
        keys.add((f.edge, f.artifact_id or f.section or "",
                  req.group(1) if req else (f.detail or "")))
    return frozenset(keys)


def _applied(state: _NodeRun) -> list[str]:
    """The subjects a node actually authored: given, not failed. A blocked
    subject is in ``failed`` too."""
    return [s for s in state.subjects if s not in state.failed]


#: The nodes whose outcome is also proven in a real database when judged.
DATABASE_CHECKED_NODES = frozenset({"entity_fields"})


def _observe_with_database(observer_agent: Any, key: str, app_root: str | None, **kw: Any) -> Any:
    """The observer's verdict, plus — for the data model — what a throwaway
    database said about its tables (`data_gate`). Filed like any finding, so a
    table the database refuses goes back to the entity's author with the
    database's own words, while nothing downstream is built on it yet."""
    if app_root and getattr(observer_agent, "output_dir", "") is None:
        observer_agent.output_dir = str(Path(app_root).parent)
    obs = observer_agent.observe(key, **kw)
    if key in DATABASE_CHECKED_NODES and app_root:
        from services.blueprint.data_gate import early_findings
        try:
            for f in early_findings(kw["doc"], app_root):
                observer_agent._file(obs, f, kw.get("subject_of"))
        except Exception as exc:  # noqa: BLE001 — a gate that cannot look says so
            logger.warning("[%s] database check could not run: %s", key, exc)
    return obs


def _watchable(key: str, state: _NodeRun, order: Sequence[str],
               in_plan: set[str], finished: set[str]) -> bool:
    """Whether the observer judges this node now.

    Not if it authored nothing this run — there is no outcome to judge. And
    not if a later node in the plan is still to write a section this one
    produces: `data_model` names the entities and `entity_fields` details
    them, and a declaration judged on its own would be sent back for the
    fields its author has not written yet. The author is judged instead, and
    its findings route to the same agent.
    """
    if not _applied(state):
        return False
    mine = set(DAG[key].sections)
    # Only a later AGENT defers the verdict: it is judged in this node's place.
    # A service node (`auth_pages`, `content_fields`) adds derived rows and is
    # never judged, so deferring to one judged nothing — adding `auth_pages`
    # silently took `page_details`, the observer's busiest node, off its watch.
    return not any(
        other != key and other in in_plan and other not in finished
        and DAG[other].kind == "agent" and DAG[other].sections & mine
        for other in order
    )


def _pending_sections(in_plan: set[str], settled: set[str]) -> set[str]:
    """Sections a node still to run in this plan will write."""
    return {s for k in in_plan if k not in settled for s in DAG[k].sections}


def _planned_sections(in_plan: set[str]) -> set[str]:
    return {s for k in in_plan for s in DAG[k].sections}


def _subject_resolver(node: DagNode, doc: Mapping[str, Any]) -> Any:
    """For a fan-out whose subject is not the artifact's own id, how a finding
    on an artifact finds the subject to re-author. `page_details` fans out
    per feature — an entity's pages together — so a finding on PAGE-004 is
    the feature that page belongs to."""
    if node.fanout == "page_set":
        from services.blueprint.page_planner import page_set_part_of
        return page_set_part_of(dict(doc)).get
    if node.fanout != "page_features":
        return None
    return page_subject_of(doc).get


def _record_observation(report: RunReport, ledger: Any, obs: Any) -> None:
    report.observed[obs.node] = obs.summary()
    for subject in obs.subjects:
        hits = obs.findings.get(subject, [])
        _note(ledger, "observed", obs.node, subject, not hits, len(hits),
              obs.critic)


def _subject_checks(key: str, outcome: Any, doc: dict, subject: str) -> None:
    """What only a fan-out subject can be held to: what it was given to
    answer. A drawn part of the page set places every frame of its slots
    (`agent_contract.check_part_frames`)."""
    if key == "page_contracts" and subject:
        from services.blueprint.agent_contract import check_part_frames
        check_part_frames(outcome, doc, subject)


def _repair_apply(
    svc: BlueprintService, outcome: Any, *, commit: bool, user_request: str,
    key: str = "", subject: str = "",
) -> tuple[str | None, Any]:
    """Apply one repair. ``(None, application)`` when it landed; otherwise
    ``(why it was refused, None)``.

    A refused repair leaves the original artifact exactly as it was — apply
    validates before it commits — so what the observer then flags is the
    author's last accepted answer, never a half-applied fix.
    """
    if isinstance(outcome, Exception):
        return _reason(outcome), None
    if outcome is None:
        return "the executor returned nothing", None
    try:
        _subject_checks(key, outcome, svc.doc, subject)
        application = apply_agent_result(
            svc, outcome, commit=commit, user_request=user_request,
        )
    except (BlueprintInvalid, AuthorRefusal) as exc:
        return _reason(exc), None
    if application.applied:
        return None, application
    return _asked(application), None


def _proposed_identities(result: Any, application: Any) -> set[tuple]:
    """What one accepted result consists of, as identities the document keeps.

    An id-bearing artifact is ``("id", section, id)``; a keyed-list row
    (a constraint, a relationship, a layout) is ``("keyed", section, key)``
    with the key the section is deduplicated on. Singletons merge and have
    no identity. Ids are read off ``application.artifacts``, which
    :func:`apply_agent_result` fills one per id-bearing proposal, in order.
    """
    from services.blueprint.service import KEYED_LIST_SECTIONS, SINGLETON_SECTIONS

    out: set[tuple] = set()
    ids = list(getattr(application, "artifacts", None) or [])
    i = 0
    for p in getattr(result, "proposals", None) or []:
        section = p.section
        if section in KEYED_LIST_SECTIONS:
            keys = KEYED_LIST_SECTIONS[section]
            out.add(("keyed", section, tuple(p.body.get(k) for k in keys)))
        elif section in SINGLETON_SECTIONS:
            continue
        else:
            if i < len(ids):
                out.add(("id", section, ids[i]))
            i += 1
    return out


_ARTIFACT_ID = re.compile(r"^[A-Z]+-\d{3,}$")


def _still_in_use(doc: dict, identities: set[tuple]) -> set[tuple]:
    """The id-bearing identities among `identities` that a live part of the
    document still points at — a screen's `users` naming a role, a role
    holding a permission. Worked to a fixed point: what is kept because it is
    in use keeps what IT points at. Keyed rows are not looked at."""
    candidates = {str(i[2]): i for i in identities if i[0] == "id"}
    kept: set[str] = set()
    while True:
        retiring = set(candidates) - kept
        used: set[str] = set()

        def walk(node: Any, depth: int = 0) -> None:
            if depth > 14:
                return
            if isinstance(node, dict):
                own = node.get("id")
                if isinstance(own, str) and own in retiring:
                    return                                   # a source that is going: not a user
                if str(node.get("status") or "").upper() in ("DEPRECATED", "REMOVED") and isinstance(own, str):
                    return
                for k, v in node.items():
                    if k == "id":
                        continue
                    if isinstance(v, str):
                        if _ARTIFACT_ID.match(v):
                            used.add(v)
                    else:
                        walk(v, depth + 1)
            elif isinstance(node, list):
                for item in node:
                    if isinstance(item, str):
                        if _ARTIFACT_ID.match(item):
                            used.add(item)
                    else:
                        walk(item, depth + 1)
        walk(doc)
        newly = (retiring & used) - kept
        if not newly:
            break
        kept |= newly
    return {candidates[k] for k in kept}


def _retire(svc: BlueprintService, identities: set[tuple], *, note: str) -> None:
    """Take a subject's superseded artifacts out of play.

    An id-bearing artifact is marked ``DEPRECATED`` with the note — every
    consumer already skips that status, and §22 lets it be revived. A keyed
    row has no status to carry, so it is removed. Saved once.
    """
    from services.blueprint.service import KEYED_LIST_SECTIONS

    for ident in identities:
        kind, section, key = ident
        if kind == "id":
            try:
                svc.set_status(str(key), "DEPRECATED", note=note)
            except Exception:  # noqa: BLE001 — already gone is already retired
                continue
        elif kind == "keyed":
            keys = KEYED_LIST_SECTIONS[section]
            if "." in section:
                parent, child = section.split(".", 1)
                bucket = (svc.doc.get(parent) or {}).get(child)
            else:
                bucket = svc.doc.get(section)
            if isinstance(bucket, list):
                bucket[:] = [
                    row for row in bucket
                    if not (isinstance(row, dict)
                            and tuple(row.get(k) for k in keys) == key)
                ]
    svc.save()


#: How long a fan-out's other calls wait for the first to make its cached
#: prefix readable before going anyway. Prefill on a 30k-token prefix takes
#: seconds; the bound is for a call that cannot signal (a transport that does
#: not stream) and for one that hangs, which must not hold the node.
PREFIX_WARM_WAIT_S = 30.0


def _call_after(delay: float, executor: Executor, spec: TaskSpec, warm: Any, leads: bool) -> Any:
    """`_call_warm` after a pause — the wait an outage earns, spent on the
    worker so the scheduler keeps settling everything else."""
    if delay > 0:
        import time as _time
        _time.sleep(delay)
    return _call_warm(executor, spec, warm, leads)


def _call_warm(executor: Executor, spec: TaskSpec, warm: Any, leads: bool) -> Any:
    """`_call`, with one call writing a fan-out's cache and the rest reading it.

    ONE CALL WRITES THE CACHE; THE REST READ IT. A cache entry is readable
    only once the response writing it has begun streaming, so a fan-out whose
    calls start together all WRITE the shared prefix at 1.25x and none reads
    it at 0.1x. HippieKit's rebuild (2026-09-22) paid that for every first
    call of page_details (35,649 tokens, ten times over) and workflow_steps
    (42,527, nine times): the warm-up that prevented it (b6588932) went with
    the wave scheduler it lived in (bda6f7a6). The first call goes alone; the
    others wait the seconds prefill takes, then run exactly as wide."""
    # Only an executor that WRITES a cache is worth waiting for: a fake or a
    # non-model executor returns in its own time, and holding its siblings
    # for it re-serialises the fan-out (test_applies_happen_one_at_a_time).
    if warm is None or not getattr(executor, "warms_prefix", False):
        return _call(executor, spec)
    if not leads:
        warm.wait(PREFIX_WARM_WAIT_S)
        return _call(executor, spec)
    from services.blueprint.executors import leading_prefix

    try:
        with leading_prefix(warm):
            return _call(executor, spec)
    finally:
        warm.set()      # however it ended, the others are not held for it


def _call(executor: Executor, spec: TaskSpec) -> Any:
    """One executor call on a worker thread. Calls, and nothing else.

    No apply happens here and no report is touched, which is what makes it
    safe to run this wide: the half that is network I/O is the half that
    parallelises, and the half that mutates the Blueprint stays on the
    scheduler's thread. An exception is a classified outcome (§102), not a
    crash; the scheduler decides whether it is a retry or a failure.
    """
    from services.build_usage import RunBudgetSpent

    try:
        return executor(spec)
    except RunBudgetSpent:
        # Not the node's failure: the run has spent what it may. Retrying or
        # repairing would only ask again; the run ends, saying why.
        raise
    except Exception as exc:  # §102 — a classified outcome, not a crash
        return exc


def _sections(node: DagNode) -> set[str]:
    """Top-level sections a node writes — `data.entities` is `data`."""
    return {p.split(".")[0] for p in node.sections}


def _yields_to(key: str, order: Sequence[str], started: set[str],
               finished: set[str]) -> bool:
    """Whether ``key``'s results must wait for an earlier node still running.

    Applies land in arrival order except between nodes that write the same
    section: there the plan's order is kept, because the id allocator numbers
    a fresh document's artifacts in the order proposals arrive, and two
    producers of `requirements` interleaving by network latency would number
    REQ-001 differently on every build. Only the earlier node in plan order
    holds the later one; a node never waits on something behind it, so this
    cannot deadlock.
    """
    mine = _sections(DAG[key])
    if not mine:
        return False
    for other in order:
        if other == key:
            return False
        if other in started and other not in finished \
                and _sections(DAG[other]) & mine:
            return True
    return False


def _settle_inputs(svc: BlueprintService, key: str) -> str:
    """Run a node's `SETTLE` step. Returns why it failed, or "" — a node whose
    own part could not be laid over its reply is not done, like a service
    node that raised."""
    try:
        with svc.lock:
            SETTLE[key](svc)
    except Exception as exc:  # noqa: BLE001 — classified, like any node outcome
        logger.warning("[%s] settling its inputs failed: %s", key, exc)
        return _reason(exc)
    return ""


def _run_deterministic(
    svc: BlueprintService,
    key: str,
    node: DagNode,
    *,
    report: RunReport,
    done: set[str],
    app_root: str | None,
    ledger: Any,
) -> "Any":
    """A service or projection node: deterministic, inline, one writer.

    Returns a :class:`concurrent.futures.Future` when the handler handed one
    back — its work is still running and the caller must wait for it before
    the node counts — and None otherwise."""
    # EVERY KIND OF NODE STARTS, not just the ones that call a model.
    # `node:start` was emitted for agent nodes only, so a service or
    # projection node that ran appeared in `done` and never in `started` —
    # and `explain` therefore listed it as still pending. A node that ran
    # reading as one that never began is the exact misreading this ledger
    # exists to prevent.
    _note(ledger, "node_start", key, 1)
    if node.kind == "service":
        handler = SERVICE_HANDLERS.get(key)
        if handler is None:
            report.blocked.append(key)
            _note(ledger, "node_blocked", key, "no service handler")
            return
        try:
            handler(svc)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            # A derived node that raises used to take the whole run with
            # it: the dispatch was unguarded, so one bad projection lost
            # every node behind it and the report said nothing at all.
            report.failed.append(key)
            report.failed_because[key] = _reason(exc)
            _note(ledger, "node_failed", key, _reason(exc))
            return
    else:
        projector = PROJECTION_HANDLERS.get(key)
        if projector is None or not app_root:
            # Deterministic, but not ported into this package yet. Blocked
            # rather than handed to a model: a model asked to fill codeMap
            # would invent plausible paths that pass validation, and
            # Blueprint<->Implementation would go green against files
            # nobody wrote.
            report.blocked.append(key)
            _note(ledger, "node_blocked", key, "no projection handler or app_root")
            return
        try:
            pending = projector(svc, app_root)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            report.failed.append(key)
            report.failed_because[key] = _reason(exc)
            _note(ledger, "node_failed", key, _reason(exc))
            return None
        from concurrent.futures import Future

        if isinstance(pending, Future):
            return pending
    report.completed.append(key)
    _note(ledger, "node_done", key)
    done.add(key)
    return None


#: Attempts a node gets before the run gives up on it, where two is not enough.
#:
#: `data_model` is BIMODAL, measured over six samples on byte-identical prompts:
#: four produced 18-20 entities at confidence 0.72-0.76, two produced a 900-char
#: two-entity stub at 0.10-0.20. Nothing landed in between, and no change to the
#: prompt moved it — three input variants scored the same.
#:
#: At a one-in-three stub rate the global budget of two clears 89% of the time,
#: and an EMR build lost the coin toss twice in a row: three runs, six of twenty
#: nodes, no application. Four attempts takes that to 98.8%.
#:
#: Per node rather than globally, because raising it for all twenty multiplies
#: the cost of nodes that fail deterministically — where a second attempt is
#: worth having and a fourth is just the same failure twice more.
ATTEMPTS_BY_NODE: dict[str, int] = {
    "data_model": 4,
    # One reply for every page's widgets: a refusal names several pages and
    # the edit that answers it can leave one; the third attempt is an edit.
    "analytics": 3,
}

#: Observer repair rounds per node, where the default (the observer's own
#: `rounds`) is wrong. A node at 0 is NOT JUDGED AT ALL: `finish` does not send
#: it to the critic, since a verdict nothing can act on only costs a call.
#: `entity_fields` is WATCHED again (2026-09-19, product decision): it was at 0
#: after 25 of 71 runs' send-backs passed only 4 times, most findings asking
#: for what only the whole data model can change — those now travel as change
#: requests (`observer:deferred`) rather than being repaired here. Tool Share
#: (036farqu) then shipped Tool with two columns and Member with none, and
#: nothing looked at it; a field author asked again about its own entity is
#: worth the calls.
#: `requirements`: 0 — a product decision (2026-09-17), taken for the time and
#: spend. It was the node the observer repaired best (14 of 15 sent back
#: passed), so what it caught now reaches later nodes and the terminal
#: `verification` unrepaired.
#: `integrations`: 0 — sent back once and flagged. Product decision the same
#: day, for time and spend.
#: `page_code`: 0 — a page's code is judged by the compiler before it is
#: accepted and by the reviewer on its screenshots (`page_look`, inside the
#: writer's loop); a critic reading the source had nothing either of those
#: does not see better, and its repair would be a rewrite neither had asked for.
#: `ux_architecture`: 0 — 17 of 19 failed the first look and 9 were repaired;
#: most findings judged what later nodes fill ("the module's pages array is
#: empty" before any page exists, an empty `initialRoute`, a missing citation),
#: and it sat on the critical path.
OBSERVER_ROUNDS_BY_NODE: dict[str, int] = {
    "requirements": 0,
    "integrations": 0,
    "page_code": 0,
    # Judged by the compiler and the looks, like `page_code`.
    "native_code": 0,
    "ux_architecture": 0,
    # A converted drawing is held to the drawing (`drawn.params.check`), not
    # to requirements that are written after it, from it: judged against them
    # the Promo codes view was sent back over a link to a screen left out of
    # the run (d6drawn, 2026-10-28), eight minutes for nothing.
    "drawn_views": 0,
    # Its answer can only name drawings that exist, each once (`drawn.pairs`).
    "drawn_pairs": 0,
}


#: Safe ways through taken in a row on one reply before giving up: a reply
#: refused by several checks settles each in turn.
SETTLE_ROUNDS = 6
#: Where a build keeps what it settled for, beside the Blueprint.
SETTLED_FILE = Path(".forge") / "settled.json"


def _settle(svc: BlueprintService, outcome: Any, exc: Exception, *, commit: bool,
            user_request: str) -> "tuple[Any, list[str]] | None":
    """Take the refusal's safe way through and apply the reply again; a second
    check refusing it may have its own. `(application, what was settled for)`,
    or None when some refusal on the way has no safe way through — the build
    then fails as it did, on that refusal."""
    said: list[str] = []
    walked: list[str] = []
    # The caller reports the exception IT holds — the first one — so the
    # blocker is written onto that object, not onto the one we end on.
    first = exc

    def blocked(why: str) -> None:
        first.blocked_by = why                                  # type: ignore[attr-defined]
        logger.warning("[orchestrator] no safe way through: %s%s", why,
                       f" (settled already: {'; '.join(walked)})" if walked else "")

    for round_ in range(SETTLE_ROUNDS):
        settle = getattr(exc, "settle", None)
        if not callable(settle):
            # WHICH REFUSAL HAD NO WAY THROUGH. A reply refused by several
            # checks settles each in turn, and the caller reports the FIRST
            # exception — so a settleable refusal was named as the cause while
            # the one that actually stopped the build was invisible. Claimsdesk
            # failed at `security` reporting InvalidAudit, whose way through
            # works on that exact input (2026-11-05); twenty minutes went on
            # reading the wrong check. The blocker goes in the message.
            blocked(_reason(exc))
            return None
        try:
            said += [str(s) for s in settle() or []]
            walked.append(type(exc).__name__)
            return apply_agent_result(svc, outcome, commit=commit, user_request=user_request), said
        except (BlueprintInvalid, AuthorRefusal, ContractViolation) as again:
            logger.info("[orchestrator] settled %s; now %s", type(exc).__name__, _reason(again)[:160])
            exc = again
        except Exception as broke:  # noqa: BLE001 — a fallback that breaks is no way through
            logger.warning("[orchestrator] a safe way through failed", exc_info=True)
            blocked(f"its safe way through raised {type(broke).__name__}: {broke}"[:300])
            return None
    blocked(f"still refused after {SETTLE_ROUNDS} safe ways through — {_reason(exc)}"[:300])
    return None


def _keep_settled(output_dir: Any, key: str, said: list[str]) -> None:
    """What this node settled for, kept beside the Blueprint (newest per node),
    so the hand-over can say it and every Smith turn hears it until it is dealt
    with. Never raises."""
    if not output_dir or not said:
        return
    path = Path(output_dir) / SETTLED_FILE
    try:
        held = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        if not isinstance(held, dict):
            held = {}
        held[key] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "settled": list(dict.fromkeys([*((held.get(key) or {}).get("settled") or []), *said]))[:40]}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(held, indent=1, ensure_ascii=False), "utf-8")
    except (OSError, ValueError):
        logger.debug("[orchestrator] settled record not kept", exc_info=True)


def settled_rows(output_dir: Any) -> dict[str, list[str]]:
    """Node -> what its builds settled for and nobody has fixed yet."""
    path = Path(output_dir or "") / SETTLED_FILE
    try:
        held = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): [str(s) for s in (v or {}).get("settled") or []]
            for k, v in (held.items() if isinstance(held, dict) else []) if isinstance(v, dict)}


def clear_settled(output_dir: Any, key: str) -> None:
    """A node's settlements, dealt with: the after-build fixing changed the
    application for them (`fix_to_green`). Never raises."""
    path = Path(output_dir or "") / SETTLED_FILE
    try:
        held = json.loads(path.read_text("utf-8"))
        if isinstance(held, dict) and held.pop(key, None) is not None:
            path.write_text(json.dumps(held, indent=1, ensure_ascii=False), "utf-8")
    except (OSError, ValueError):
        pass


def settled_for(output_dir: Any) -> list[str]:
    """Everything the builds of this application settled for, a line each."""
    path = Path(output_dir or "") / SETTLED_FILE
    try:
        held = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    return [str(s) for row in (held.values() if isinstance(held, dict) else [])
            if isinstance(row, dict) for s in row.get("settled") or []]


def _record_stuck(svc: BlueprintService, key: str, label: str, reason: str) -> None:
    """A build that could not get past a check, on the cockpit's record — with
    the fault's signature, so the same refusal in a second application is
    marked as recurring there (`services.incidents.record`)."""
    try:
        from services import incidents
        incidents.record("build_stuck", app=Path(svc.output_dir).name, detail=f"{label}: {reason}",
                         node=key, signature=incidents.signature("build_stuck", key, reason))
    except Exception:  # noqa: BLE001 — the record is a bonus to the run, never its end
        logger.debug("[orchestrator] stuck build not recorded", exc_info=True)


def _same_refusal(previous: str, reason: str) -> bool:
    """Whether `reason` is what the last attempt was already told.

    Compared on the words, ignoring spacing, because that is what the author
    reads. A reason that differs only in which page id it names is a different
    refusal and still worth another attempt.
    """
    said = " ".join(str(reason or "").split())
    if not said or not previous.strip():
        return False
    last = previous.rstrip().rsplit("\n", 1)[-1]
    return said in " ".join(last.split())


def accumulate_refusals(previous: str, attempt: int, reason: str) -> str:
    """The feedback for the next attempt: EVERY refusal so far, not the last.

    Fed only its latest refusal, the composer cycled: told a Table cannot run
    Create it rebound the row to Update; told a Table cannot run Update it
    dropped Delete; told Delete was missing it wired Delete to Create — four
    attempts on /master-data, each fixing the fault it was shown and undoing
    one it was no longer shown. Held to all of them at once, attempt two has
    everything attempt four learned."""
    line = f"- attempt {attempt}: {reason.strip()}"
    if not previous.strip():
        return ("Every refusal so far — the next reply must satisfy ALL of them "
                f"together, not trade one for another:\n{line}")
    return f"{previous.rstrip()}\n{line}"


#: How many model calls one fanning-out node keeps in flight. Pages are
#: genuinely independent — each call is given one page's brief and produces one
#: tree, reading nothing another page wrote — and a serial fan-out was the
#: dominant cost of a run: twenty-four pages at roughly seventy-five seconds
#: each is half an hour inside a single node.
#:
#: Raised from 6 on measurement. `page_layouts` averages 102s a page, and a
#: legislative platform declared 44 of them: at 6 wide that is 8 rounds and
#: ~14 minutes, the single largest block in a 40-minute build. At 12 it is 4
#: rounds and ~7.
#:
#: Not raised further, and this is the ceiling worth defending rather than the
#: number: past a dozen in flight the limit stops being this machine and starts
#: being the provider's, and a rate-limited page fails as an UNBUILT ROUTE —
#: `_unbuilt_pages` reports it, the run still succeeds, and the app 404s where
#: a page should be. Trading correctness for minutes is the wrong trade. If
#: several pages start failing at once, lower this: `RunReport.failed_because`
#: names the exception, so the report distinguishes transport from content.
#:
#: Enforced by submission, not by a semaphore: the scheduler hands a node its
#: next subject only when fewer than this many are in flight, so a waiting
#: subject waits in the node's own queue and never occupies one of the run's
#: worker threads doing nothing.
FANOUT_CONCURRENCY = 12

#: Seconds between ledger heartbeats while a run is alive. Short enough that a
#: status poll or a restart guard checking a ~90s freshness window always sees a
#: live run as live, long enough to add nothing meaningful to a run's I/O.
_HEARTBEAT_SECONDS = 20.0

#: How many model calls the whole run keeps in flight, across every node that
#: is ready at once. Four fanning-out nodes would otherwise open forty-eight
#: connections, which is how you find the provider's rate limit rather than
#: the machine's. Kept above :data:`FANOUT_CONCURRENCY` so a lone fan-out
#: still runs at full width, and low enough that several nodes share rather
#: than multiply. If a run starts failing several nodes at once, lower this:
#: ``RunReport.failed_because`` names the exception, so the report says
#: whether the cause was transport or content.
#:
#: The name predates the event-driven scheduler: there are no waves now, and
#: this is the size of the run's worker pool. Kept because callers and tests
#: import it by this name.
WAVE_CONCURRENCY = 14


@dataclass
class _NodeRun:
    """One agent node's progress: which subjects are queued, in flight, done."""

    #: Every subject the node authors for; ``[""]`` when it does not fan out.
    subjects: list[str]
    #: The subjects still to be called in the next round. Kept for
    #: :func:`_apply_round`, which applies one round in the given order.
    pending: list[str]
    #: Subject -> why its last attempt was rejected (§102).
    feedback: dict[str, str] = field(default_factory=dict)
    #: Subjects that exhausted their attempts.
    failed: list[str] = field(default_factory=list)
    #: Subjects waiting for a slot — first attempts and retries alike.
    queue: list[str] = field(default_factory=list)
    #: Subjects whose call is out on a worker thread.
    in_flight: set[str] = field(default_factory=set)
    #: Subject -> attempts made so far.
    attempts: dict[str, int] = field(default_factory=dict)
    #: Subjects given their last try on the strongest model (`escalate`).
    escalated: set[str] = field(default_factory=set)
    #: Subject -> the latest refused reply that HAD a safe way through, and its
    #: refusal: what the build settles for when a later try ends on a refusal
    #: with none, so the last try can never leave it worse off.
    settleable: dict[str, tuple] = field(default_factory=dict)
    #: Subject -> the identities its accepted proposals wrote (see
    #: :func:`_proposed_identities`). What a repair of that subject is
    #: measured against: anything here the repair does not re-propose is
    #: retired, because a repair is the subject's whole answer.
    authored: dict[str, set[tuple]] = field(default_factory=dict)
    #: Set once the first call's cached prefix is readable (see `_call_warm`);
    #: None for a node that does not fan out.
    warm: Any = None
    #: The subject whose first call writes that prefix.
    leader: str = ""
    #: Hold the fan-out until the leader has landed and a person has seen it.
    gate: bool = False
    #: Subject -> the proposals its last attempt made and the contract
    #: refused, as ``({section, natural_key, body}, ...)`` — what the retry
    #: EDITS rather than writes again (see the executor's `_edit_repair`).
    current: dict[str, tuple] = field(default_factory=dict)
    #: Subject -> how many times the API, not the author, failed its call.
    stalled: dict[str, int] = field(default_factory=dict)


#: How many times one subject's call is re-sent after the API failed it
#: (busy, timed out, dropped) before the run gives up on that subject. The SDK
#: already retries three times inside a call; this is the layer above, with a
#: pause between, for outages that outlast those.
OUTAGE_RETRIES = 3
#: The pause before re-sending, multiplied by the number of failures so far.
OUTAGE_BACKOFF_S = 20.0


def _apply_subject(
    svc: BlueprintService,
    key: str,
    state: _NodeRun,
    subject: str,
    outcome: Any,
    *,
    attempt: int,
    max_attempts: int,
    commit: bool,
    user_request: str,
    report: RunReport,
    ledger: Any = None,
) -> str:
    """Commit one subject's result. Returns ``"applied"``, ``"retry"``,
    ``"failed"`` or ``"blocked"``.

    A retry is left in ``state.feedback`` with the reason it was rejected.
    §102: a retry that is not told what went wrong is just the same request
    again.
    """
    total = len(state.subjects or [""])
    # A node that does not fan out has one empty subject, and its label is
    # just the node key — callers test membership by it.
    label = f"{key}:{subject}" if subject else key

    def _at() -> int:
        """One-based position in the node's subject list, for the record."""
        try:
            return (state.subjects or []).index(subject) + 1
        except ValueError:  # pragma: no cover — a subject not in its own list
            return 0

    def _rejected(reason: str, *, deterministic: bool = False) -> str:
        """The proposal was refused. Either it goes round again (§103), or
        this was the last attempt: the node's fallback composes the subject,
        or the subject is lost."""
        # THE SAME REFUSAL TWICE IS NOT WORTH PAYING FOR A THIRD TIME. A retry
        # earns its cost by telling the author something it did not know; a
        # refusal word for word identical to the last one tells it nothing,
        # and the next attempt is the same call with the same answer.
        #
        # ONLY WHERE THE ANSWER CANNOT CHANGE. A validator is a function of
        # what was proposed: refuse the same proposal the same way and it will
        # again. A CRASH is not — a provider timeout or a truncated reply is
        # the same message twice and a third call may well succeed — so an
        # exception still gets every attempt it is allowed.
        repeated = deterministic and _same_refusal(state.feedback.get(subject, ""), reason)
        state.feedback[subject] = accumulate_refusals(
            state.feedback.get(subject, ""), attempt, reason)
        if repeated and attempt < max_attempts:
            _note(ledger, "node_retry", key, subject, attempt, max_attempts,
                  f"refused the same way twice; not asking again — {reason}")
        if attempt >= max_attempts or repeated:
            report.failed.append(label)
            # The report's line is for reading; the retry above got the whole reason.
            report.failed_because[label] = reason[:400]
            state.failed.append(subject)
            if deterministic:
                report.stuck[label] = reason[:400]
                _record_stuck(svc, key, label, reason)
            _note(ledger, "node_subject", key, subject, _at(), total, False)
            return "failed"
        _note(ledger, "node_retry", key, subject, attempt + 1, max_attempts, reason)
        return "retry"

    if isinstance(outcome, Exception):
        # THE API'S FAILURE IS NOT THE AUTHOR'S ATTEMPT. A busy API, a dropped
        # connection or an account that cannot pay says nothing about what
        # was written, and charging it to the subject's attempts turned an
        # outage into a failed node (HippieKit, 2026-09-22: a page "failed"
        # for a low balance). The scheduler re-sends or pauses; see `settle`.
        from services.blueprint.executors import api_outage
        kind = api_outage(outcome)
        # An OPTIONAL node never holds the application, and that includes
        # for an account that cannot pay: what is required has landed, and
        # the app ships without the extra, recorded as degraded — the policy
        # `settle_optional` already states. Only a required node pauses…
        #
        # …AND THE PAGES. `page_code` is optional because a page that cannot
        # be written has a floor to stand on, not because the floor is as
        # good: Ferry Booking shipped twelve of its pages on it when the
        # account ran dry mid-build (2026-09-28), and nothing wrote them
        # afterwards. An outage says nothing about the page, so the build
        # waits for credit and writes it then — a resume codes exactly the
        # pages still without code.
        if kind == "credit" and (not DAG[key].optional or key in PAUSE_ON_CREDIT):
            return "paused"
        if kind == "transient":
            _note(ledger, "node_stalled", key, subject, _reason(outcome))
            return "again"
        state.current.pop(subject, None)
        return _rejected(_reason(outcome))

    try:
        _subject_checks(key, outcome, svc.doc, subject)
        application = apply_agent_result(
            svc, outcome, commit=commit, user_request=user_request,
        )
    except (BlueprintInvalid, AuthorRefusal, ContractViolation) as exc:
        # The author's refusals are outcomes here too. InvalidBusinessRule
        # escaped this path on 2026-09-06 and took a whole build down with
        # no end event written. ContractViolation — the §29 output contract,
        # raised by `result.validate()` — did the same on UAT on 2026-09-18:
        # an agent proposed the section `product.capabilities`, a field
        # inside a section it may write, and the whole turn died where one
        # subject should have been asked again.
        from services.blueprint.refusals import record_refusal
        proposals = list(getattr(outcome, "proposals", None) or [])
        record_refusal(svc.output_dir, subject or key, 0, proposals, _reason(exc))
        # WHAT WAS REFUSED IS WHAT THE RETRY EDITS. The proposals are kept
        # for the next attempt, which fixes the named faults in place rather
        # than authoring the whole subject again.
        # ...unless the fault is the ENVELOPE — a section that is not
        # writable, a key an edit may not change — which an edit cannot
        # reach. That retry rewrites, as before.
        state.current[subject] = () if isinstance(exc, ContractViolation) else tuple(
            {"section": p.section, "natural_key": p.natural_key, "body": p.body}
            for p in proposals if isinstance(getattr(p, "body", None), dict))
        # THE LAST ATTEMPT TAKES THE SAFE WAY THROUGH, when the check has one,
        # instead of stopping the build. The author was asked first (every
        # attempt before this one was refused as before); what ships is still
        # correct, only less complete, and what was settled for is said.
        if callable(getattr(exc, "settle", None)):
            state.settleable[subject] = (outcome, exc)
        final = attempt >= max_attempts or _same_refusal(state.feedback.get(subject, ""), _reason(exc))
        # FIRST, ASKED HARDER. A refusal the author could not get past is put
        # once more to the strongest model, with every refusal so far and the
        # refused reply to edit (`executors.escalated`), before anything is
        # settled for: what it writes is what was meant, and a settlement is
        # only the safe version of it.
        if final and subject not in state.escalated and DAG[key].kind == "agent":
            state.escalated.add(subject)
            state.feedback[subject] = accumulate_refusals(state.feedback.get(subject, ""), attempt, _reason(exc))
            _note(ledger, "node_retry", key, subject, attempt + 1, attempt + 1,
                  f"refused again; one last try on the strongest model — {_reason(exc)}")
            return "retry"
        took = _settle(svc, outcome, exc, commit=commit, user_request=user_request) if final else None
        if took is None and final and subject in state.settleable and state.settleable[subject][0] is not outcome:
            # THE LAST TRY NEVER ENDS WORSE. f7kxusg6's access step was nearly
            # right on its second try, and the strongest model's third ended
            # on nine format errors with no safe way through (2026-10-20): the
            # earlier reply, settled, is what ships.
            earlier, earlier_exc = state.settleable[subject]
            took = _settle(svc, earlier, earlier_exc, commit=commit, user_request=user_request)
        if took is None:
            # A validator's verdict on a proposal: deterministic, so the same
            # words twice mean the same words a third time. When a chain of
            # safe ways through stopped somewhere, say WHERE — the refusal the
            # caller holds is the first one, which is often not the blocker.
            stopped = getattr(exc, "blocked_by", "")
            why = _reason(exc)
            if stopped and stopped not in why:
                why = f"{why} — stopped by: {stopped}"
            return _rejected(why, deterministic=True)
        application, said = took
        report.settled.setdefault(label, []).extend(said)
        _note(ledger, "node_settled", key, subject, said)
        _keep_settled(svc.output_dir, key, said)
        if not application.applied and not application.needs_clarification:
            # WHAT WAS HELD BACK WAS THE WHOLE REPLY (a screen's only layout, a
            # reply of journeys): the subject is settled with nothing to write,
            # and what follows the build writes it.
            state.current.pop(subject, None)
            _note(ledger, "node_subject", key, subject, _at(), total, True)
            return "applied"

    if application.applied:
        state.current.pop(subject, None)
        report.artifacts.extend(application.artifacts)
        report.change_requests.extend(application.change_requests)
        _act_on(svc, key, application.change_requests, report, commit=commit)
        state.authored.setdefault(subject, set()).update(
            _proposed_identities(outcome, application))
        _note(ledger, "node_subject", key, subject, _at(), total, True, _landed(svc, key, subject))
        return "applied"
    # A STAGE THAT REFUSES ITS OWN WORK IS THE ONE WORTH LISTENING TO. The
    # calculator's `entity_fields` came back at confidence 0.35 saying the
    # entity should not exist — the correction belongs here, before the retry
    # asks the same impossible question again.
    retired = _act_on(svc, key, getattr(outcome, "change_requests", None),
                      report, commit=commit)

    # A SUBJECT THAT NO LONGER EXISTS IS NOT A SUBJECT TO RE-ASK ABOUT.
    #
    # The correction above is carried out and the retry then asked the same
    # agent for the same artifact anyway. On the calculator, `entity_fields`
    # spent 227 seconds concluding that CalculatorSession should not be a
    # table, said so, had the entity retired — and was immediately asked to
    # author its columns again. It produced a worse answer in 57 seconds, and
    # the observer then spent two repair rounds, 126 seconds, judging the
    # columns of a table the run had already agreed to remove.
    #
    # Retiring the subject IS the outcome. Nothing is left to write, and the
    # ledger records why rather than leaving a node that looks skipped.
    if subject and subject in retired:
        report.change_requests.extend(
            getattr(outcome, "change_requests", None) or [])
        _note(ledger, "node_subject", key, subject, _at(), total, True)
        return "applied"

    if application.needs_clarification or outcome.status == "blocked":
        if attempt < max_attempts:
            return _rejected(_asked(application))
        report.blocked.append(label)
        report.blocked_because[label] = _asked(application)
        report.change_requests.extend(application.change_requests)
        _note(ledger, "node_blocked", key, _asked(application))
        state.failed.append(subject)
        return "blocked"
    if attempt >= max_attempts:
        report.failed.append(label)
        report.failed_because.setdefault(
            label, "the agent returned a result that could not be applied")
        state.failed.append(subject)
        return "failed"
    return "retry"


def _apply_round(
    svc: BlueprintService,
    key: str,
    state: _NodeRun,
    results: dict[tuple[str, str], Any],
    *,
    attempt: int,
    max_attempts: int,
    commit: bool,
    user_request: str,
    report: RunReport,
    ledger: Any = None,
) -> list[str]:
    """Commit one round's results for one node, in the order its subjects were given.

    The scheduler applies subject by subject as results arrive; this applies a
    whole round at once and returns the subjects to retry. Kept for callers
    that have a round in hand rather than a stream.
    """
    retry: list[str] = []
    for subject in state.pending:  # given order, not completion order
        verdict = _apply_subject(
            svc, key, state, subject, results.get((key, subject)),
            attempt=attempt, max_attempts=max_attempts, commit=commit,
            user_request=user_request, report=report, ledger=ledger,
        )
        if verdict == "retry":
            retry.append(subject)
    return retry


def _act_on(svc: "BlueprintService", key: str, change_requests: Any,
            report: "RunReport", *, commit: bool) -> set[str]:
    """Carry out the corrections this node asked for (§30).

    Every agent could already say "the fault is in that section", and the run
    collected those and read none of them. Three agents on one build said a
    table should not exist; the run authored its columns anyway.

    Only on a committing run: a dry run must not change the document it is
    reporting on.
    """
    if not commit or not change_requests:
        return set()
    try:
        from services.blueprint.corrections import apply_corrections
        retired = apply_corrections(svc, change_requests, asked_by=key)
    except Exception as exc:  # noqa: BLE001 — a correction never fails a run
        logger.warning("[corrections] %s: %s", key, exc)
        return set()
    for artifact in retired:
        report.corrections.append({"node": key, "retired": artifact})
    # WHICH ONES WENT, not just that some did. A node whose own subject was
    # retired has nothing left to author, and the caller cannot know that from
    # a count.
    return {str(a) for a in retired}


def _asked(application: Any) -> str:
    """What a blocked node is waiting to be told, in one line.

    `apply_agent_result` already computes a precise reason — "confidence 0.20
    is below the §17 clarification threshold of 0.40" — and any questions the
    agent raised are in `change_requests`. Both were discarded: the report kept
    the node's name and nothing else, so the only way to learn why a run had
    stopped was to run the agent again and look.
    """
    reason = str(getattr(application, "reason", "") or "").strip()
    asks: list[str] = []
    for cr in getattr(application, "change_requests", None) or []:
        text = (cr.get("question") or cr.get("detail") or cr.get("summary")
                if isinstance(cr, dict) else str(cr))
        if text:
            asks.append(str(text))
    if asks:
        reason = f"{reason} — asks: {'; '.join(asks[:3])}" if reason else \
                 "; ".join(asks[:3])
    return (reason or "the agent declined without giving a reason")[:600]


#: How much of a refusal survives into the retry. It was 400 characters —
#: enough for a report line, and exactly wrong for a contract refusal that
#: names five pages: the agent was told the first two, fixed them, and was
#: failed for the third it never saw (nlwtcyz5 analytics, 2026-09-24). The
#: reason IS the repair instruction; the level map shortens it for display.
REASON_KEPT = 4000


def _reason(exc: Exception) -> str:
    """One line naming what went wrong — whole, so a retry is told all of it."""
    return f"{type(exc).__name__}: {exc}".replace("\n", " ")[:REASON_KEPT]


def _run_agent_subject(
    svc: BlueprintService,
    executor: Executor,
    key: str,
    node: DagNode,
    subject: str,
    *,
    max_attempts: int,
    commit: bool,
    user_request: str,
    report: RunReport,
    ledger: Any = None,
) -> str | None:
    """One agent call (with retries) for one subject.

    Returns ``"completed"`` or ``None``; a ``None`` means the caller must stop,
    because the node cannot be considered done. Retries are bounded by
    ``max_attempts`` (§103) and are safe because agent results are idempotent by
    natural key, so a retry updates the same artifact rather than adding one.
    """
    label = f"{key}:{subject}" if subject else key
    feedback = ""
    for attempt in range(1, max_attempts + 1):
        spec = TaskSpec(
            task_id=f"TASK-{label}-{attempt}", node=key,
            agent=node.agent, attempt=attempt, subject=subject,
            feedback=feedback,
        )
        try:
            result = executor(spec)
        except Exception as exc:  # §102 — one classified outcome, not a crash
            # Carried into the next attempt for the same reason an apply
            # rejection is: a retry that is not told what went wrong is just
            # the same request again — and one told only its latest refusal
            # trades faults (see `accumulate_refusals`).
            feedback = accumulate_refusals(feedback, attempt, str(exc))
            if attempt == max_attempts:
                report.failed.append(label)
                report.failed_because[label] = _reason(exc)
                return None
            continue

        try:
            application = apply_agent_result(
                svc, result, commit=commit, user_request=user_request,
            )
        except (BlueprintInvalid, AuthorRefusal) as exc:
            feedback = accumulate_refusals(feedback, attempt, str(exc))
            # A rejected proposal is an outcome, not a crash. This used to
            # escape and kill the whole run: one page whose tree failed
            # contract validation took the other seventeen with it, and the
            # traceback surfaced instead of a report. Nothing was written —
            # apply validates before it commits — so a retry is clean.
            if attempt == max_attempts:
                report.failed.append(label)
                report.failed_because[label] = _reason(exc)
                return None
            continue
        if application.applied:
            report.artifacts.extend(application.artifacts)
            report.change_requests.extend(application.change_requests)
            return "completed"
        if application.needs_clarification or result.status == "blocked":
            # RETRY BEFORE BLOCKING. `data_model` is bimodal on one real
            # Blueprint — six samples, byte-identical prompts: four gave
            # 18-20 entities at confidence 0.72-0.76, two gave a 900-char
            # two-entity stub at 0.10-0.20, nothing in between. Blocking on
            # the first low-confidence reply killed an EMR build and skipped
            # thirteen nodes when asking again had a two-in-three chance.
            #
            # No heuristic decides which it was: a stub asked to be re-run
            # in its own `change_requests` ("Re-run this stage with a clean
            # emission"), so "raised a question" does not separate them. A
            # real clarification survives the retry and blocks on the last
            # attempt carrying the same question; a stub usually does not.
            if attempt < max_attempts:
                feedback = _asked(application)
                continue
            report.blocked.append(label)
            report.blocked_because[label] = _asked(application)
            report.change_requests.extend(application.change_requests)
            _note(ledger, "node_blocked", key, _asked(application))
            return None
        if attempt == max_attempts:
            report.failed.append(label)
            report.failed_because.setdefault(
                label, "the agent returned a result that could not be applied")
            return None
    return None


def _run_verification(svc: BlueprintService) -> None:
    """The §75 matrix, flagging what it finds (§76). Repairs nothing."""
    from services.blueprint.verification import apply_findings, verify

    apply_findings(svc, verify(svc.doc))


def _project_data_layer(svc: BlueprintService, app_root: str) -> None:
    """Entities -> Drizzle modules, plus the manifests the engine reads.

    The mask manifest says which columns come back redacted, the append-only
    manifest which entities refuse a rewrite, and the ownership manifest which
    *rows* the actor may reach at all. They are projected together because the
    data engine reads all three, and it is the one place every read passes
    through — the API route and the server render call it directly, so a
    control that lived in the route would not cover the SSR path.
    """
    from services.blueprint.projection import (
        apply_data_projection, project_append_only_entities, project_audit, project_money, project_sign_in, project_tenancy,
        project_embedding_columns, project_ownership_rules,
        project_searchable_columns, project_sensitive_columns,
    )

    apply_data_projection(svc, app_root)
    from services.blueprint.projection import project_business_rules
    project_business_rules(svc.doc, app_root)
    project_sensitive_columns(svc.doc, app_root)
    project_searchable_columns(svc.doc, app_root)
    project_embedding_columns(svc.doc, app_root)
    project_append_only_entities(svc.doc, app_root)
    project_audit(svc.doc, app_root)
    project_money(svc.doc, app_root)
    project_tenancy(svc.doc, app_root)
    project_sign_in(svc.doc, app_root)
    project_ownership_rules(svc.doc, app_root)


def _project_frontend(svc: BlueprintService, app_root: str) -> None:
    """Everything the browser reads: page schemas, the route graph, the tokens."""
    from services.blueprint.projection import (
        apply_frontend_projection, project_brand_logo, project_design_tokens, project_pwa,
        project_middleware, project_public_resources, project_public_routes,
        project_nav_flow, project_root_route, project_shell, project_shell_identity,
    )

    # NO SECOND COMPOSER. A landing page whose composition is refused leaves no
    # layout, the projection writes no schema, and `/` 404s — reported by
    # `_unbuilt_pages` like any other missing route.
    #
    # `blueprint/landing_page` used to assemble one here from the navigation
    # tree, on the argument that the page a user ARRIVES on is different in
    # kind from a page they might reach. It ran once against a real Blueprint
    # and emitted props no component has (`text` on a Heading, `href` on a
    # Link), so the page could not render — and the refusal aborted this
    # function before `project_design_tokens`, leaving the whole application
    # unable to compile on a missing tokens.css. It turned one dead route into
    # no application, which is the trade it existed to prevent, reversed.
    #
    # The deeper objection is the one this codebase had already settled when it
    # removed the deterministic pattern stub: a stubbed page and a designed one
    # looking alike is unacceptable, and a second composer is a second answer
    # to "what does this screen look like". An honest 404 on the front door is
    # a defect anyone can see; a tile grid nobody authored is one they cannot.
    # THE LOOK FIRST, BECAUSE NOTHING ABOUT A PAGE CAN BREAK IT. The tokens and
    # the logo read the design system and nothing else. After the page
    # projection they shared its fate twice: once when a landing-page composer
    # threw (above), and again when a route with a camelCase param was refused
    # — HippieKit's green (#17B65C) never reached tokens.css, so the app ran on
    # the scaffold's near-black and every button came out the wrong colour.
    project_brand_logo(svc.doc, app_root)
    project_pwa(svc.doc, app_root)
    project_design_tokens(svc.doc, app_root)
    # THE FRAME, BESIDE THE TOKENS: the shell chrome and the sign-in
    # composition the design decided, written where the layout reads them.
    project_shell_identity(svc.doc, app_root)
    # THE EMAILS' LOOK, as the owner designed it (Blueprint `emails`).
    from services.emails.design import project_emails
    project_emails(svc.doc, app_root)
    # WHAT IS BUILT, NOT EVERYTHING DECLARED. A module the person chose not
    # to build yet keeps its screens in the Blueprint and gets no route, no
    # rail entry and no front door here (see `scope`). With nothing deferred
    # the view is the document itself.
    from services.blueprint.scope import built_view
    view = built_view(svc.doc)
    result = apply_frontend_projection(svc, app_root, doc=view)
    # THE DESIGNED PAGES, OVER THEIR FLOORS. The SDK they were compiled against
    # (the fixed half ships with the scaffold; the typed half is this
    # document), then each `pageCode` row as its route's page/load/view — a
    # static route segment, so it outranks the schema catch-all that still
    # serves the page's layout to the editor and to any page without code.
    from services.blueprint.app_sdk import project_code_pages
    from services.blueprint.ui_engineer import ensure_sdk

    ensure_sdk(svc.doc, Path(app_root))
    project_code_pages(view, app_root)
    # Who signs in and where a new account goes — read by signup and the SDK.
    from services.blueprint.account_model import project_account
    project_account(svc.doc, app_root)
    # A page A2UI authored and the planner cannot render is a defect, not an
    # acceptable loss. This projection wrote 23 schemas from 30 authored trees
    # and reported success: every collection page — /jobs, /customers, /bikes,
    # /parts, /invoices, /staff — failed on one bad prop and vanished. The app
    # built, deployed, and had no lists in it. plan_pages recorded every
    # reason; nothing between it and here ever read them.
    # THE REST OF THE APPLICATION IS NOT THIS PAGE'S TO LOSE. The raise below
    # used to come first, and these five never ran — so one page failing on one
    # bad prop cost the stylesheet, the route graph, the middleware and the
    # root route. The scaffold's `globals.css` imports `./tokens.css`
    # unconditionally and `project_design_tokens` is the only thing that writes
    # it, so the whole application stopped compiling:
    #
    #     ./src/app/globals.css
    #     Module not found: Can't resolve './tokens.css'
    #     GET / 500
    #
    # Not one broken page — no application at all, and an error naming a CSS
    # import rather than the page that caused it.
    #
    # None of these five reads the planning result. `project_design_tokens`
    # reads `designSystem`; nav_flow and root_route read the Blueprint's own
    # page list, which is unaffected by which of them the planner could render.
    # So they are run first and the refusal is raised after: the node still
    # fails, the retry still happens, and what the failure destroys is now the
    # page that failed rather than everything around it.
    project_nav_flow(view, app_root)
    # The rail itself, from the same tree the route graph was read from:
    # `shell.json` is what the scaffold's layout builds its sidebar from, and
    # nothing wrote it, so every rail was the flat fallback.
    project_shell(view, app_root)
    # The rail references `/brand/<digest>.<ext>`; this is what puts the file
    # there. After `project_shell`, so the two are read together, and before
    # the tokens for no reason but that the look belongs in one place.
    project_middleware(view, app_root)
    # The data route needs the same list the matcher was built from.
    project_public_resources(view, app_root)
    # The tools the app offers an assistant, from the same gates (`app_mcp`).
    from services.blueprint.app_mcp import project_app_mcp
    project_app_mcp(view, app_root)
    # …and a page the matcher lets through needs a door that is not inside
    # `(dashboard)`, whose layout redirects anyone without a session. After
    # the middleware, because the two are one statement about the same pages.
    project_public_routes(view, app_root)
    from services.blueprint.projection import project_public_nav
    project_public_nav(view, app_root)
    project_root_route(view, app_root)
    # Each page's title, description and whether search may list it, read from the same pages as
    # the middleware's public routes (`blueprint.seo`).
    from services.blueprint.seo import project_seo
    project_seo(view, app_root)

    # DROP-AND-CONTINUE, NOT DROP-THE-APPLICATION. A page whose authored tree
    # the planner cannot render is dropped — its route 404s — which is exactly
    # the outcome `_unbuilt_pages` already gives a page that never composed (see
    # the fan-out note: "the run still succeeds, and the app 404s where a page
    # should be"). Raising here instead failed the whole `frontend` node,
    # cascaded to `integration`/`testing`, and held the project in `draft` — no
    # Publish — over a handful of imperfect pages while forty others were ready
    # to ship. A frontend retry cannot fix these anyway: the tree is authored by
    # `page_layouts`, and re-planning the same tree fails the same way. Record
    # what was dropped so the run and the UI still name it, and let the node
    # succeed with the pages that DID plan.
    # A dropped page writes no schema, so it is already accounted for where a
    # never-composed page is: `runtime["pages"]` (the preview node's page_funnel
    # counts it as planned-but-not-served) and `_unbuilt_pages`, which is what
    # the run panel's "N pages did not build" is read from. Nothing new is
    # written to the closed Blueprint here — only a log line naming the reason,
    # which page_funnel does not carry.
    if result.get("failed"):
        logger.warning(
            "[frontend] %d authored page(s) could not be planned and were "
            "dropped (their routes 404): %s",
            len(result["failed"]),
            "; ".join(f"{f['page']}: {str(f['reason'])[:120]}"
                      for f in result["failed"][:6]),
        )
    # THE PHONE'S APP, BESIDE THE WEB'S: a native project in `<output>/native`,
    # written only when the application asks for one (`mobile.native`). It
    # follows the web in everything but the screens it holds, so its failing
    # costs the web nothing — logged and left for the check that every page has
    # its screen to say.
    try:
        from services.blueprint.native_projection import project_native
        project_native(svc.doc, svc.output_dir)
    except Exception as exc:  # noqa: BLE001 — additive: never the web app's loss
        logger.warning("[frontend] the native project was not written: %s", exc)
    # THE PHONE APP'S JOURNEYS: the Blueprint's flows as `journeys/journeys.native.json`, so a
    # native app is born with the file Verify & fix walks on its screens (written again at each
    # run, so an app built before this existed gets one too).
    try:
        from services.journey_verifier.native_app import write_native_journeys
        write_native_journeys(svc.output_dir, app_root)
    except Exception as exc:  # noqa: BLE001 — additive: never the web app's loss
        logger.warning("[frontend] the phone journeys were not written: %s", exc)
    # A DESIGN BUILT AS DRAWN brings its frame and its pictures (`services.drawn`).
    # Every app gets the wrapper the layout imports: the drawn frame, or the
    # pass-through that leaves the application's own.
    from services.drawn.project import project_drawn
    out = project_drawn(svc.doc, svc.output_dir, app_root)
    if out.get("shell") or out.get("assets"):
        logger.info("[drawn] projected %s", out)
    # THE APPLICATION'S OWN PARTS. The kit node already wrote these — the pages
    # could not have compiled otherwise — so this is the re-projection that
    # makes them survive: a rebuild from the Blueprint alone, and an undo.
    from services.blueprint.component_kit import project_component_kit
    if kit := project_component_kit(svc.doc, app_root):
        logger.info("[component_kit] projected %d file(s)", len(kit))


def _project_integration(svc: BlueprintService, app_root: str) -> None:
    """Everything the server reads: workflow definitions, connections, seed rows.

    The connections belong beside the definitions because they are read
    together: a `send_email` step and the service it sends through are one
    fact, and a step projected without it is the step that reports a send it
    never made.
    """
    from services.blueprint.projection import (
        project_business_rules, project_dispatches, project_integrations, project_seed,
        project_workflows,
    )

    # THE RULES, ONCE THEY EXIST. `backend` writes the rules file too, but it
    # waits only on `apis` and may run before `business_rules` has written a
    # rule — this projection waits on `business_rules`, so the app is handed
    # the rules the build actually authored. First, every rule the person
    # stated is in the list and every rule says where it came from.
    try:
        from services.business_rules import keep_stated_rules
        keep_stated_rules(svc)
    except Exception:  # noqa: BLE001 — the rules the build wrote still reach the app
        logger.exception("[blueprint] keeping the stated rules failed")
    project_business_rules(svc.doc, app_root)
    result = project_workflows(svc.doc, app_root)
    for entry in result["codeMap"]:
        svc.upsert("codeMap", entry, natural_key=entry["artifact"])
    project_dispatches(svc.doc, app_root)
    project_integrations(svc.doc, app_root)
    project_seed(svc.doc, app_root)
    svc.save()


def _project_integration_of_a_build(svc: BlueprintService, app_root: str) -> None:
    """The build's integration node: first, ONE RULE, NOT A RULE AND ITS COPY.
    A workflow's own yes/no step that says exactly what a business rule says
    (proven by the app's engine on sample saves) is taken out: the save step
    after it checks the rule itself, so changing the rule changes the workflow
    (services/rule_links). Only here, in the build that wrote the copies — a
    re-projection (catch-up, repair) writes what the document says and never
    changes the document behind a change record's back; an app built before
    this is offered its copies on its Business Rules tab, and they are handed
    over, recorded, when someone presses "Use the rules"."""
    before = svc.snapshot()
    try:
        from services.rule_links import fold_copies
        folded = fold_copies(svc.doc)
        if folded:
            said = "; ".join(f"{f['name']}: “{f['step']}” is now the rule {f['rule']}" for f in folded)
            # Recorded like any change: a version to go back to, and the diff
            # (PR #29 review: the build's fold was saved with no history).
            svc.commit(user_request="Build: workflow checks that repeated a business rule now follow the rule",
                       smith_interpretation=said, before=before,
                       affected=sorted({f["rule"] for f in folded} | {f["workflow"] for f in folded}))
            logger.info("[blueprint] %d workflow check(s) now follow their business rule: %s", len(folded), said)
    except Exception:  # noqa: BLE001 — the workflows as written still run
        logger.exception("[blueprint] linking workflow checks to their rules failed; the workflows stay as written")
        svc.doc = before
    _project_integration(svc, app_root)


#: Projection handlers, by node key. A node with no handler stays blocked —
#: which is the honest state for the projections not yet ported.
def _project_install(svc: BlueprintService, app_root: str) -> Any:
    """Lay down the scaffold and engines and install against them — on its
    own thread, handed back as a future, because this is minutes of `npm`
    and the scheduler thread is the document's one writer.

    Reads the document once, here, under the lock the scheduler holds; the
    thread touches files only.
    """
    from concurrent.futures import ThreadPoolExecutor

    from services.blueprint.assembly import install_dependencies, prepare_app_root

    short_id = (svc.doc.get("application") or {}).get("id", "forge")
    doc = copy.deepcopy(svc.doc)   # read once, under the lock; the thread never touches svc

    def work() -> int:
        prepare_app_root(app_root, project_short_id=short_id, doc=doc)
        return install_dependencies(app_root)

    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="forge-install")
    future = pool.submit(carrying(work))
    pool.shutdown(wait=False)  # the worker finishes the job; nobody blocks here
    return future


def _project_assemble(svc: BlueprintService, app_root: str) -> None:
    """Assemble the scaffold and engines around the projected application.

    Deliberately does not run ``app_emitter``'s repair cascade — see
    ``assembly.SUPERSEDED_REPAIRS`` for what each of those repaired and which
    projection makes it unnecessary.
    """
    from services.blueprint.assembly import (
        apply_assembly, page_funnel, verify_boot, verify_build,
    )

    assembled = apply_assembly(
        svc, app_root,
        project_short_id=(svc.doc.get("application") or {}).get("id", "forge"))
    # Assembly writes a tree; the build is what makes it an application. Kept
    # inside the node so a run that cannot compile fails here, where the reason
    # is a compiler error, rather than later when someone opens the directory.
    # The `install` node already installed when `node_modules` is there; a
    # missing directory means it did not run (no app_root at the time, a
    # resumed plan without it) and the build installs for itself.
    from pathlib import Path as _P
    from services.blueprint.assembly import check_route_tree
    from services.blueprint.executors import RunUsage, tiered_router
    from services.blueprint.ui_engineer import settle_code_pages

    # Every coded page compiled once more, now the tree is final; a page that
    # fails is rewritten from the compiler's errors or served by its layout.
    if svc.doc.get("pageCode"):
        settle_code_pages(svc, app_root, tiered_router().for_task("page_code", "ui_engineer"),
                          usage=RunUsage.for_app(svc, phase="build"))
    check_route_tree(app_root)
    # COMPILE, THEN PROVE — AND REPAIR WHAT THE PROOF FINDS. A compile or boot
    # failure is no app and stays fatal; a control that would refuse its first
    # click, or a table the database refuses, goes back to the step that owns
    # it (`build_repair`) and, if still wrong, is recorded as an issue while
    # the app ships — 0l133sp2 lost thirty minutes of generation to one form.
    from services.blueprint.build_repair import database_with_repair, dispatches_with_repair
    usage = RunUsage.for_app(svc, phase="build")
    issues: list[dict] = []
    result = verify_build(app_root, install=not (_P(app_root) / "node_modules").is_dir(), dispatches=False)
    result.setdefault("install", 0)
    result["dispatches"] = dispatches_with_repair(svc, app_root, issues, usage=usage)
    database = database_with_repair(svc, app_root, issues, usage=usage)

    # AND THEN IT HAS TO START. `next build` does not catch a route collision:
    # an app with two files resolving to "/" built clean, exit 0, full route
    # listing — and `next dev` refused to start. Every node had completed and
    # the first person to learn the application was broken was the person
    # running it.
    #
    # Booted AFTER the production build so the verified `.next` is what the
    # tree is left holding; the dev server writes its own and is stopped.
    # `entry` comes from the Blueprint rather than being assumed: "/" for a
    # single-page tool that IS the root, the entry page for an app whose root
    # forwards. Asserting a shape here would refuse a calculator for correctly
    # serving its own landing page.
    from services.blueprint.projection import _entry_route

    boot = verify_boot(app_root, entry=_entry_route(svc.doc) or "/")

    runtime = dict(svc.doc.get("runtime") or {})
    runtime["boot"] = boot
    runtime["build"] = {"install": result["install"], "build": result["build"],
                        "status": "passed" if not issues else "passed_with_issues"}
    runtime["issues"] = issues
    runtime["database"] = {k: v for k, v in database.items() if k in ("ok", "skipped", "rebuilt", "push", "seed")}
    # An unsubstituted placeholder does fail the build above — but as a
    # prerender error in a file nobody edited, which reads as a compiler
    # problem rather than as a substitution pass that did not run. Recorded
    # here so the run names the cause. Always written, empty included: a
    # missing key would mean the guard did not run, which is a different fact.
    runtime["placeholders"] = assembled.get("residualPlaceholders") or []
    # WHAT THE APPLICATION SERVES, AGAINST WHAT WAS PLANNED. `verify_build`
    # proves the tree compiles; it cannot notice that half the pages are not in
    # it. Two real builds went 53 -> 27 and 38 -> 23 and reported success,
    # because every node downstream of composition faithfully projected what
    # survived. Recorded on every run, `complete` included: a missing key would
    # mean the check did not run, which is a different fact from no shortfall.
    # Planned means planned to be built now: a deferred module's screens are
    # waiting by choice, not missing (see `scope`).
    from services.blueprint.scope import built_view
    runtime["pages"] = page_funnel(built_view(svc.doc), app_root)
    if runtime["pages"]["missing"]:
        logger.warning(
            "[assemble] %d of %d planned pages are not served: %s",
            len(runtime["pages"]["missing"]), runtime["pages"]["planned"],
            ", ".join(runtime["pages"]["missing"][:8]))
    svc.doc["runtime"] = runtime
    svc.save()


def review_coded_pages(svc: BlueprintService, app_root: str, *,
                       only: set[str] | None = None, emit: Any = None, asked: str = "") -> dict:
    """See `_review_coded_pages`; the review's model calls are written to the ledger."""
    from services.build_usage import usage_scope
    with usage_scope(agent="page_review", output_dir=str(getattr(svc, "output_dir", "") or ""), kind="review"):
        return _review_coded_pages(svc, app_root, only=only, emit=emit, asked=asked)


def _review_coded_pages(svc: BlueprintService, app_root: str, *,
                        only: set[str] | None = None, emit: Any = None, asked: str = "") -> dict:
    """Verify & fix for coded pages: judge each as it renders; have the weak
    ones rewritten. `only` narrows it to those page ids.

    A rewrite is compiled before it is committed, and the application is built
    again once any page changed. Should that build fail, the pages go back to
    what they were before the review and the tree is projected from them again
    — a review can only ever leave the application better or as it was."""
    import copy as _copy

    from services.blueprint.app_sdk import project_code_pages
    from services.blueprint.assembly import verify_build
    from services.blueprint.executors import RunUsage, tiered_router
    from services.blueprint.page_review import review_app

    router = tiered_router()
    client = router.for_task("page_review", "page_reviewer")
    with svc.lock:
        before = _copy.deepcopy(svc.doc.get("pageCode") or [])
    outcome = review_app(svc, app_root, client, usage=RunUsage.for_app(svc, phase="review"),
                         only=only, emit=emit, asked=asked)
    rewritten = [pid for pid, r in (outcome.get("pages") or {}).items() if r.get("rewritten")]
    if rewritten:
        try:
            verify_build(app_root, install=False)
        except Exception as exc:  # noqa: BLE001 — undone below, then reported
            with svc.lock:
                svc.doc["pageCode"] = before
                svc.save()
                project_code_pages(svc.doc, app_root)
            raise RuntimeError(f"the reviewed pages did not build; restored the pages as they were: {exc}")
    with svc.lock:
        runtime = dict(svc.doc.get("runtime") or {})
        runtime["pageReview"] = {pid: {"scores": r.get("scores"), "passed": r.get("passed"),
                                       "rewritten": r.get("rewritten")}
                                 for pid, r in (outcome.get("pages") or {}).items()}
        svc.doc["runtime"] = runtime
        svc.save()
    return outcome


PROJECTION_HANDLERS: dict[str, Any] = {
    "install": _project_install,
    "backend": _project_data_layer,
    "frontend": _project_frontend,
    "integration": _project_integration_of_a_build,
    "assemble": _project_assemble,
}


def _derive_apis(svc: BlueprintService) -> None:
    """The API surface follows from the Blueprint; it is not a design task."""
    from services.blueprint.api_derivation import apply_derived_apis

    apply_derived_apis(svc)


#: Deterministic node handlers, by node key.
def _record_memory(svc: BlueprintService) -> None:
    """§20 assumptions and §23 completeness, both derived from the document."""
    from services.blueprint.completeness import apply_completeness
    from services.blueprint.decision_memory import apply_decision_memory

    apply_decision_memory(svc)
    apply_completeness(svc)


def _compose_page_layouts(svc: BlueprintService) -> None:
    """§34 — a tree for every page that has none, from its drawn frame when
    it has one and its contract otherwise. A page that already has a layout
    keeps it: Smith's edits to a screen live there, and a page whose contract
    changes has its layout dropped by the change that changed it.

    Each page goes through `apply_agent_result` like any authored layout, so
    the catalog and completeness checks still hold it. A page refused there is
    logged and left without a layout, which `verification` reports."""
    from services.blueprint import figma_layout
    from services.blueprint.template_page import template_layout

    # A PHONE-ONLY APP HAS NO WEB PAGES TO LAY OUT. Only `page_code` (the model's pages) was emptied for it; this free node
    # still made a tree for every page, and the `frontend` projection turned each into a real web page: a full Shopping List
    # table at https://h5dgk5pm.vercel.app for an app that has no website (Cart Buddy, 2026-10-22).
    if not _web_pages(svc.doc):
        return

    have = {str(l.get("page")) for l in svc.doc.get("pageLayouts") or [] if isinstance(l, dict)}
    held = _deferred_pages(svc.doc)
    from services.drawn import binder as drawn_binder

    for page in list(svc.doc.get("pages") or []):
        pid = str(page.get("id") or "")
        if not pid or page.get("status") == "DEPRECATED" or pid in have or pid in held:
            continue
        if page.get("pattern") == "auth":
            continue            # its floor is the template's sign-in page, not a tree
        if drawn_binder.applies(svc.doc, page):
            continue            # its views are the drawing's own (`services.drawn`); nothing to lay out
        body = None
        try:
            drawn = figma_layout.compose(svc, page, app_root=Path(svc.output_dir) / "app")
        except Exception as exc:  # noqa: BLE001 — a design must never cost the page
            logger.warning("[page_layouts] %s: frame not usable: %s", pid, exc)
            drawn = None
        if drawn is not None:
            body = {"page": pid, "root": drawn["root"],
                    "dataSources": drawn["dataSources"],
                    "composedBy": str(drawn.get("provider") or "figma"),
                    **({"canvas": drawn["canvas"]} if drawn.get("canvas") else {}),
                    "rationale": f"built from its drawn frame {page.get('figmaFrame')} (§48)",
                    "requirements": list(page.get("requirements") or [])}
        body = body or template_layout(svc.doc, page)
        result = AgentResult(task_id=f"TASK-page_layouts-{pid}", agent=DAG["page_layouts"].agent,
                             proposals=[ArtifactProposal(section="pageLayouts",
                                                         natural_key=pid, body=body)],
                             confidence=1.0)
        try:
            apply_agent_result(svc, result, commit=True)
        except Exception as exc:  # noqa: BLE001 — one page never costs the others
            logger.warning("[page_layouts] %s refused: %s", pid, exc)


def _declare_auth_pages(svc: BlueprintService) -> None:
    """`/login` and `/signup` as `auth` pages, for an application with a
    sign-in that does not have them yet (see `account_model`)."""
    from services.blueprint.account_model import auth_page_bodies

    for body in auth_page_bodies(svc.doc):
        apply_agent_result(svc, AgentResult(
            task_id=f"TASK-auth_pages-{body['auth']}", agent=DAG["auth_pages"].agent, confidence=1.0,
            proposals=[ArtifactProposal(section="pages", natural_key=body["route"], body=body)]),
            commit=True)


def _add_content_fields(svc: BlueprintService) -> None:
    """The fields the pages' content plans propose, added to their entities
    (see `page_content`). Nothing to add is the normal case."""
    from services.blueprint.ids import IdAllocator
    from services.blueprint.page_content import entity_bodies_with_requested_fields

    bodies = entity_bodies_with_requested_fields(svc.doc)
    if not bodies:
        return
    try:
        alloc = IdAllocator.load(output_dir=svc.output_dir)
    except Exception:  # noqa: BLE001 — the name bound it
        alloc = None
    for body in bodies:
        key = (alloc.key_for(str(body.get("id"))) if alloc else None) or str(body.get("name"))
        apply_agent_result(svc, AgentResult(
            task_id=f"TASK-content_fields-{body.get('id')}", agent=DAG["content_fields"].agent,
            confidence=1.0,
            proposals=[ArtifactProposal(section="data.entities", natural_key=key, body=body)]),
            commit=True)


def _write_drawn_flow(svc: BlueprintService) -> None:
    """The drawn journey, kept as a document for the requirements (`drawn.flow`)."""
    from services.drawn.flow import write

    out = write(svc)
    if out:
        logger.info("[drawn] flow document: %s", out)


def _project_design_reference(svc: BlueprintService) -> None:
    """§47 — the connected design's own tokens. No-op without one.

    Deterministic (§116): published variables *are* the colour system and
    type scale, so a model asked to "extract" them can only paraphrase, and
    every paraphrase is a silent divergence from the design the user is
    holding us to."""
    from services.figma.projection import apply_design_reference

    apply_design_reference(svc)


def _project_company_language(svc: BlueprintService) -> None:
    """The organisation's design language, when this application is built in it.

    Deterministic for the same reason the connected design is: the palette
    was counted off the company's rendered site, and a model asked to honour
    a hex can only restate it, while a model asked to "apply the brand"
    returns a plausible neighbour of it.

    Two conditions, both read from the document rather than from a flag: the
    owner answered `company` at the approval gate, and a language was adopted
    into this build. Either missing is a no-op — an application whose owner
    chose `custom`, or whose organisation never finished discovery, keeps the
    design the agent authored.

    A shallow merge, deliberately. The company states colour, type, corners
    and density; the agent owns accessibility rules, responsive rules,
    interaction conventions and navigation approach, and those survive
    untouched because the overlay does not carry those keys.
    """
    from services.blueprint import brand_language

    choice = str((svc.doc.get("application") or {}).get("designLanguage") or "")
    if choice != "company":
        return
    overlay = brand_language.tokens(svc.output_dir)
    if not overlay:
        logger.info("[brand] designLanguage=company but nothing was adopted "
                    "into %s; the design agent's own system stands",
                    svc.output_dir)
        return

    # The personality line is rewritten rather than merged: the agent wrote
    # one explaining the palette IT chose, and leaving that beside a palette
    # it did not choose is a document that contradicts itself — which is
    # exactly what a later change would argue with.
    existing = svc.doc.get("designSystem") or {}
    company = overlay.get("_companyName") or "the company"
    overlay = {k: v for k, v in overlay.items() if not k.startswith("_")}
    overlay["visualPersonality"] = (
        f"{company}'s own design language, read from their website and chosen "
        f"by the owner for this application. "
        + str(existing.get("visualPersonality") or "")
    ).strip()

    # A plain merge onto the section, the way the Figma projection writes
    # its own — the precedence `_settle_design_system` expresses.
    current = svc.doc.get("designSystem") or {}
    svc.doc["designSystem"] = {**current, **overlay}
    svc.save()
    logger.info("[brand] projected %s over designSystem in %s",
                ", ".join(sorted(overlay)), svc.output_dir)


def _settle_design_system(svc: BlueprintService) -> None:
    """The design agent's proposal under the design languages the person chose.

    The order is the precedence. The company's language outranks what the
    platform recommended on its own, and a design the person attached to
    THIS application outranks the company default, because attaching one is
    a statement about this application specifically (§40, §53). Each is a
    shallow merge, so what neither states — accessibility, responsive and
    interaction rules — stays the agent's.
    """
    _project_company_language(svc)
    _project_design_reference(svc)


#: What an agent node reads besides its agent's reply, laid over that reply
#: once its last subject has landed and before anything that depends on it
#: starts — the node's own deterministic part, so the section keeps one writer.
SETTLE: dict[str, Any] = {
    "design_system": _settle_design_system,
}


def _find_imagery(svc: BlueprintService) -> None:
    """Fill the design's `imagery` entries from Unsplash (see `imagery`)."""
    from services.blueprint.imagery import fill_imagery

    out = fill_imagery(svc.doc, output_dir=svc.output_dir)
    if out.get("found"):
        svc.save()
    logger.info("[imagery] found=%s kept=%s empty=%s %s", out.get("found"), out.get("kept"),
                out.get("empty"), out.get("why") or "")


def _read_api_documentation(svc: BlueprintService) -> None:
    """Write `.forge/api-reference.json` from what the person handed over (see `api_reference`)."""
    from services.blueprint import api_reference

    refs = api_reference.write(svc.output_dir, svc.doc)
    logger.info("[api-reference] %d documented service(s)", len(refs))


def _check_services(svc: BlueprintService) -> None:
    """Call each reading `http_call` step whose key is stored (see `api_reference.probe`)."""
    from services.blueprint import api_reference

    results = api_reference.probe(svc.output_dir, svc.doc)
    logger.info("[service-check] %s", "; ".join(f"{r['workflow']}/{r['step']}: {r['ok']}" for r in results) or "no outside calls")


SERVICE_HANDLERS: dict[str, Any] = {
    "api_reference": _read_api_documentation,
    "service_check": _check_services,
    "imagery": _find_imagery,
    "page_layouts": _compose_page_layouts,
    "auth_pages": _declare_auth_pages,
    "content_fields": _add_content_fields,
    "drawn_flow": _write_drawn_flow,
    "verification": _run_verification,
    "apis": _derive_apis,
    "memory": _record_memory,
}


def build_plan_summary(doc: dict) -> dict[str, int]:
    """§26 — the countable shape of the build plan, for the user-facing plan
    review gate (§95 Gate 3)."""
    return {
        "pages": len(doc.get("pages") or []),
        "entities": len(_entities(doc)),
        "workflows": len(doc.get("workflows") or []),
        "businessRules": len(doc.get("businessRules") or []),
        "apis": len(doc.get("apis") or []),
        "roles": len(doc.get("roles") or []),
        "integrations": len(doc.get("integrations") or []),
        "tests": len(doc.get("tests") or []),
    }


@functools.wraps(_run)
def run(svc: BlueprintService, *args: Any, **kwargs: Any) -> RunReport:
    """`_run`, with the app's own skills (`services.skills`) bound for the
    build agents — and, through `carrying`, for the threads they fan out to."""
    from services import skills as owner_skills
    with owner_skills.bound(getattr(svc, "output_dir", None)):
        return _run(svc, *args, **kwargs)
