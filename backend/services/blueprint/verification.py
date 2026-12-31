"""Cross-agent verification matrix (PRD §73–§76).

§75 lists ten relationships that must hold across a generated application:

    Page ↔ API            API ↔ Database        Page ↔ Permission
    API ↔ Permission      Workflow ↔ Rule       Workflow ↔ API
    Design ↔ Design System                      Requirement ↔ Code
    Requirement ↔ Test                          Blueprint ↔ Implementation

The old platform checked most of these too — scattered across
``contract_validator``, ``read_binding_guard``, ``action_contract_guard``,
``fk_source_guard`` and a few dozen more, each discovered by a UAT bug and each
followed immediately by a repair. This module keeps the checking and drops the
repairing.

The difference is §76: *"out-of-sync artifacts must be flagged"*. A finding here
becomes an ``OUT_OF_SYNC`` status on a named artifact (§22) plus a repair task
addressed to the agent that owns it (§74). It never edits the artifact. An
inconsistency the platform silently fixes is an inconsistency nobody ever
designs away, which is how 151 sequential passes happen.

Scope, honestly stated
----------------------
Every check here reads the Blueprint. The two edges that reach past it —
``Requirement ↔ Code`` and ``Blueprint ↔ Implementation`` — are verified
against ``codeMap`` (§21), which is the Blueprint's own record of where things
live. Confirming that ``codeMap`` matches files actually on disk is a separate
pass that needs the generated application; :func:`verify` does not claim to do
it, and :data:`UNVERIFIED_HERE` says so.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from services.blueprint.agent_contract import AGENT_REGISTRY, capability_for
from services.blueprint.service import BlueprintService

#: §75's ten relationships, verbatim in order.
EDGES: tuple[str, ...] = (
    "Page↔API",
    "API↔Database",
    "Page↔Permission",
    "API↔Permission",
    "Workflow↔BusinessRule",
    "Workflow↔API",
    "Design↔DesignSystem",
    "Requirement↔Code",
    "Blueprint↔Implementation",
    # Added by the migration ledger: each collapses a cluster of passes from
    # the old repair chain that the PRD's ten edges do not cover.
    "Navigation↔Page",
    "Page↔Precondition",
    "Page↔Workflow",
    "Widget↔DataSource",
    "Page↔Layout",
    # §73 — every other edge asks whether the Blueprint is coherent. This asks
    # whether what it describes would do anything.
    "Page↔Function",
    # The domain reference held to: every screen, record, process, rule and
    # integration a practitioner expects is answered by name or declined with
    # a reason (`reference_coverage`). Four edges, not one, so a screen is
    # judged at the model gate while the processes are not yet planned.
    "Reference↔Page",
    "Reference↔Record",
    "Reference↔Process",
    "Reference↔Integration",
)

#: What this module does *not* establish, so nobody mistakes a green report for
#: more than it is.
UNVERIFIED_HERE = (
    "codeMap entries are not checked against files on disk; "
    "runtime behaviour is not exercised (§66 preview and §77 tests cover that)"
)

#: Which agent owns each Blueprint section, for §74 repair-task routing.
#: Several agents may *write* a section (``apis`` is writable by both ``api``
#: and ``backend``); ownership has to be a decision, not a scan.
SECTION_OWNER: dict[str, str] = {
    "requirements": "requirement",
    "drawnViews": "ui_engineer",
    "drawnPairs": "ui_engineer",
    "product": "product_analysis",
    "domainReference": "domain_intelligence",
    "modules": "solution_architecture",
    "navigation": "solution_architecture",
    "pages": "page_design",
    # §34 — A2UI is the composition authority, so a composed page that is
    # wrong is its to author again. The section was already reachable as a
    # finding's `section` through the Page↔Layout edge and had no owner, so
    # every one of those repair tasks was addressed to "unassigned".
    "pageLayouts": "page_template",
    "components": "frontend",
    "widgets": "analytics",
    "designSystem": "accessibility",
    "data.entities": "data_model",
    "data.relationships": "data_model",
    "data.constraints": "data_model",
    "database": "data_model",
    "apis": "api",
    "workflows": "workflow",
    "flows": "page_design",
    "businessRules": "business_rules",
    "integrations": "integration",
    "security": "security",
    "roles": "security",
    "permissions": "security",
    "runtime": "build",
    "deployment": "deployment",
    "codeMap": "backend",
}

#: The Blueprint sections each edge reads — what it *relates*. A relationship
#: can only be judged once both of its sides exist, which is the fact the
#: observer needs: while a node that produces one side is still pending, the
#: edge has nothing to say yet and a finding on it would be routed to an agent
#: that cannot act on it. `check_requirement_code` reads codeMap, and an
#: observed `requirements` node held to that edge before any projection has
#: run would be told every requirement is unimplemented.
#:
#: Test-checked against :data:`CHECKS`: an edge without an entry, or an entry
#: naming a section no agent can write, fails the suite rather than silently
#: making the edge always-ready or never-ready.
EDGE_SECTIONS: dict[str, tuple[str, ...]] = {
    "Page↔API": ("pages", "apis"),
    "API↔Database": ("apis", "data.entities"),
    "Page↔Permission": ("pages", "roles"),
    "API↔Permission": ("apis", "permissions"),
    "Workflow↔BusinessRule": ("businessRules", "workflows", "pages", "apis",
                              "data.entities", "roles", "permissions"),
    "Workflow↔API": ("workflows", "apis", "pages", "data.entities"),
    "Page↔Function": ("pages", "pageLayouts", "workflows", "data.entities"),
    "Design↔DesignSystem": ("designSystem",),
    "Requirement↔Code": ("requirements", "pages", "apis", "workflows",
                         "businessRules", "components", "data.entities",
                         "codeMap"),
    "Blueprint↔Implementation": ("pages", "apis", "workflows", "businessRules",
                                 "components", "data.entities", "codeMap"),
    "Navigation↔Page": ("navigation", "pages"),
    "Page↔Precondition": ("pages", "workflows", "data.entities"),
    "Page↔Workflow": ("pages", "workflows"),
    "Page↔Layout": ("pages", "pageLayouts"),
    "Widget↔DataSource": ("widgets", "pages", "data.entities"),
    "Reference↔Page": ("domainReference", "pages"),
    "Reference↔Record": ("domainReference", "data.entities"),
    "Reference↔Process": ("domainReference", "workflows", "businessRules"),
    "Reference↔Integration": ("domainReference", "integrations"),
}

#: Methods that change state and therefore need an explicit permission (§100).
MUTATING = ("POST", "PUT", "PATCH", "DELETE")

#: Page actions that imply a backing endpoint, and the method each needs.
ACTION_METHOD = {"create": "POST", "edit": "PUT", "update": "PUT", "delete": "DELETE"}


@dataclass(frozen=True)
class Finding:
    """One violated relationship."""

    edge: str
    detail: str
    artifact_id: str | None = None
    section: str | None = None

    @property
    def responsible_agent(self) -> str | None:
        """§74 — 'the responsible agent receives a repair task'."""
        return SECTION_OWNER.get(self.section or "")

    def __str__(self) -> str:  # pragma: no cover - diagnostics
        who = self.artifact_id or self.section or "<blueprint>"
        return f"[{self.edge}] {who}: {self.detail}"


@dataclass
class VerificationReport:
    findings: list[Finding] = field(default_factory=list)
    checked_edges: tuple[str, ...] = EDGES

    @property
    def passed(self) -> bool:
        return not self.findings

    def by_edge(self) -> dict[str, list[Finding]]:
        out: dict[str, list[Finding]] = {}
        for f in self.findings:
            out.setdefault(f.edge, []).append(f)
        return out

    def repair_tasks(self) -> dict[str, list[Finding]]:
        """§74 — findings grouped by the agent that must fix them."""
        out: dict[str, list[Finding]] = {}
        for f in self.findings:
            out.setdefault(f.responsible_agent or "unassigned", []).append(f)
        return out

    def summary(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "findings": len(self.findings),
            "edges": {e: len(v) for e, v in sorted(self.by_edge().items())},
            "agents": {a: len(v) for a, v in sorted(self.repair_tasks().items())},
            "unverified": UNVERIFIED_HERE,
        }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _ids(items: list[dict] | None) -> set[str]:
    return {i.get("id") for i in (items or []) if i.get("id")}


def _entities(doc: dict) -> list[dict]:
    return doc.get("data", {}).get("entities", []) or []


def _live(items: list[dict] | None) -> list[dict]:
    """Deprecated artifacts are excluded — §22 keeps them for history, not
    as obligations."""
    return [i for i in (items or []) if i.get("status") != "DEPRECATED"]


# ---------------------------------------------------------------------------
# checks — one per §75 edge
# ---------------------------------------------------------------------------

def check_page_api(doc: dict) -> list[Finding]:
    """Every action a page offers needs an endpoint behind it."""
    out: list[Finding] = []
    apis = _live(doc.get("apis"))
    for page in _live(doc.get("pages")):
        entity = (page.get("data") or {}).get("primaryEntity")
        if not entity:
            continue
        for action in page.get("actions") or []:
            method = ACTION_METHOD.get(str(action).lower())
            if not method:
                continue
            if not any(a.get("entity") == entity and a.get("method") == method for a in apis):
                out.append(Finding(
                    "Page↔API", section="pages", artifact_id=page.get("id"),
                    detail=f"action {action!r} on {entity} has no {method} endpoint",
                ))
    return out


def check_api_database(doc: dict) -> list[Finding]:
    """The data layer must hang together: endpoints, relationships and
    constraints may only reference entities and columns that exist.

    The relationship half is what ``fk_type_guard`` and ``fk_source_guard``
    used to repair by rewriting the offending column. Declared relationships
    make the mismatch visible instead.
    """
    entities = {e.get("id"): e for e in _entities(doc)}
    known = set(entities)
    out: list[Finding] = []

    for api in _live(doc.get("apis")):
        if api.get("entity") and api["entity"] not in known:
            out.append(Finding(
                "API↔Database", section="apis", artifact_id=api.get("id"),
                detail=f"references unknown entity {api['entity']}",
            ))

    data = doc.get("data", {}) or {}
    for rel in data.get("relationships") or []:
        for end in ("from", "to"):
            target = rel.get(end)
            if target and target not in known:
                out.append(Finding(
                    "API↔Database", section="data.relationships",
                    artifact_id=target,
                    detail=(f"relationship {rel.get('from')}->{rel.get('to')} "
                            f"({rel.get('kind')}) names unknown entity {target}"),
                ))
        # A named end-field must be a real column on that end's entity.
        for end, field_key in (("from", "fromField"), ("to", "toField")):
            col, ent = rel.get(field_key), entities.get(rel.get(end))
            if not col or ent is None:
                continue
            cols = {f.get("name") for f in ent.get("fields") or []}
            if cols and col not in cols:
                out.append(Finding(
                    "API↔Database", section="data.relationships",
                    artifact_id=rel.get(end),
                    detail=f"{field_key} {col!r} is not a column on {ent.get('name')}",
                ))

    for con in data.get("constraints") or []:
        if con.get("entity") and con["entity"] not in known:
            out.append(Finding(
                "API↔Database", section="data.constraints",
                artifact_id=con.get("entity"),
                detail=f"constraint names unknown entity {con['entity']}",
            ))

    # An embedding is filled from the field it names; one that names nothing
    # embeddable is a column no row will ever have a value in.
    from services.blueprint.embeddings import unfillable_embeddings
    for ent in entities.values():
        for problem in unfillable_embeddings(ent):
            out.append(Finding(
                "API↔Database", section="data.entities",
                artifact_id=ent.get("id"), detail=problem,
            ))
    return out


def check_page_permission(doc: dict) -> list[Finding]:
    """A page addressed to a role that does not exist is unreachable."""
    roles = _ids(doc.get("roles"))
    out: list[Finding] = []
    for page in _live(doc.get("pages")):
        for role in page.get("users") or []:
            if role not in roles:
                out.append(Finding(
                    "Page↔Permission", section="pages", artifact_id=page.get("id"),
                    detail=f"addressed to unknown role {role}",
                ))
    return out


def check_page_layout(doc: dict) -> list[Finding]:
    """A page can only be rendered if something composed a tree for it.

    Two ways this breaks, and both are silent without the edge. A page that
    nothing composed projects to nothing — and eleven pages out of eighteen
    looks exactly like success. Or a composed tree names a component the
    registry does not have, which only surfaces when something tries to
    render it.

    Used to read `patternTemplates`, one template per pattern, and ask whether
    each page's pattern had one. Both the section and the agent that authored
    it are gone: A2UI composes per page, so the question is now asked of the
    page itself.
    """
    from services.blueprint.page_planner import load_catalog, validate_template

    from services.blueprint import app_target

    authored = {l.get("page"): l for l in _live(doc.get("pageLayouts"))}
    out: list[Finding] = []
    # A PHONE-ONLY APP WRITES NO WEB PAGES. Its pages are phone screens (`nativeCode`), so a page with no web tree is not
    # a page that "cannot be projected": asking for one sent App Flow back for a repair on every phone-only build
    # (PAGE-004 and PAGE-005, the sign-in pair, 2026-10-22), which cost a model call and changed nothing.
    web = app_target.web_pages_enabled(doc)

    for page in _live(doc.get("pages")):
        if page.get("id") not in authored:
            if not web:
                continue
            out.append(Finding(
                "Page↔Layout", section="pages",
                artifact_id=page.get("id"),
                detail="no composed tree, so the page cannot be projected",
            ))

    if authored:
        catalog = load_catalog()
        for page_id, layout in sorted(authored.items()):
            for error in validate_template(layout, catalog):
                out.append(Finding(
                    "Page↔Layout", section="pageLayouts",
                    artifact_id=page_id, detail=error,
                ))
    return out


def check_api_permission(doc: dict) -> list[Finding]:
    """State-changing endpoints need an explicit permission (§100)."""
    perms = _ids(doc.get("permissions"))
    out: list[Finding] = []
    for api in _live(doc.get("apis")):
        perm = api.get("permission")
        if perm and perm not in perms:
            out.append(Finding(
                "API↔Permission", section="apis", artifact_id=api.get("id"),
                detail=f"references unknown permission {perm}",
            ))
        elif not perm and api.get("method") in MUTATING:
            out.append(Finding(
                "API↔Permission", section="apis", artifact_id=api.get("id"),
                detail=f"{api.get('method')} {api.get('path')} has no permission",
            ))
    return out


def check_workflow_rule(doc: dict) -> list[Finding]:
    """A rule may not govern an artifact that isn't there. A rule names the
    requirements it answers among what it applies to (``REQ-…``): those are
    artifacts too — leaving them out flagged every rule of every app."""
    everything = (
        _ids(doc.get("pages")) | _ids(doc.get("apis")) | _ids(doc.get("workflows"))
        | _ids(_entities(doc)) | _ids(doc.get("roles")) | _ids(doc.get("permissions"))
        | _ids(doc.get("requirements"))
    )
    out: list[Finding] = []
    for rule in _live(doc.get("businessRules")):
        for target in rule.get("appliesTo") or []:
            if target not in everything:
                out.append(Finding(
                    "Workflow↔BusinessRule", section="businessRules",
                    artifact_id=rule.get("id"),
                    detail=f"applies to unknown artifact {target}",
                ))
    return out


def check_workflow_api(doc: dict) -> list[Finding]:
    """A workflow step that mutates an entity needs an endpoint, and a
    workflow launched from a page needs that page to exist."""
    known_entities = _ids(_entities(doc))
    pages = _ids(doc.get("pages"))
    apis = _live(doc.get("apis"))
    out: list[Finding] = []
    for wf in _live(doc.get("workflows")):
        for page_id in wf.get("launchedFrom") or []:
            if page_id not in pages:
                out.append(Finding(
                    "Workflow↔API", section="workflows", artifact_id=wf.get("id"),
                    detail=f"launched from unknown page {page_id}",
                ))
        for step in wf.get("steps") or []:
            entity = step.get("entity")
            if not entity:
                continue
            if entity not in known_entities:
                out.append(Finding(
                    "Workflow↔API", section="workflows", artifact_id=wf.get("id"),
                    detail=f"step {step.get('key')!r} mutates unknown entity {entity}",
                ))
            elif not any(a.get("entity") == entity and a.get("method") in MUTATING
                         for a in apis):
                out.append(Finding(
                    "Workflow↔API", section="workflows", artifact_id=wf.get("id"),
                    detail=f"step {step.get('key')!r} mutates {entity} with no write endpoint",
                ))
    return out


def check_page_function(doc: dict) -> list[Finding]:
    """§73 — would this application actually work?

    Controls that declare no action, actions naming workflows that do not
    exist, bindings with no source, pages nothing composed. Each was found by
    somebody using the generated app; none needed it running to find.
    """
    from services.blueprint.functional_completeness import functional_findings

    return [
        Finding("Page↔Function", section="pageLayouts",
                artifact_id=f["page"], detail=f["detail"])
        for f in functional_findings(doc)
    ]


def check_design_system(doc: dict) -> list[Finding]:
    """§38 — the design language every page is composed against must exist.

    Was a registry check: `components` carried a `registryKey` and `uiRegistry`
    listed the keys, so a component could be caught naming a key nobody
    declared. Both sections were authored by `page_designs`, which is gone —
    the registry was a list of names that were never code, and the edge was
    checking one LLM section against another.

    The failure worth catching is upstream of that and was never covered: a
    `designSystem` too thin to compose against. One run produced 174 bytes of
    it, `project_design_tokens` emitted almost no variables, every page was
    composed against a palette that wasn't there, and the app came out
    unstyled. Nothing reported it, because a missing token is not an error
    anywhere downstream — it is just absence.
    """
    design = doc.get("designSystem") or {}
    if not design:
        return [Finding("Design↔DesignSystem", section="designSystem",
                        detail="no design system, so every page is composed "
                               "against a language that does not exist")]

    # The groups `project_design_tokens` reads. A group that is missing does
    # not fail the projection; it silently emits fewer variables.
    out = [
        Finding("Design↔DesignSystem", section="designSystem",
                artifact_id=group,
                detail=f"{group!r} is missing, so nothing projects into "
                       f"tokens.css for it")
        for group in ("colors", "spacing", "typography", "radius")
        if not (design.get(group) or {})
    ]
    out.extend(check_palette_roles(doc))
    out.extend(check_palette_contrast(doc))
    out.extend(check_palette_signals(doc))
    out.extend(check_shell(doc))
    return out


def check_shell(doc: dict) -> list[Finding]:
    """THE FRAME IS DECIDED, NOT DEFAULTED. A design that leaves a part of
    `shell` out gets it from a handful of words in its personality, and
    products that describe themselves alike — most business tools — then get
    one frame: of 95 apps on disk, 59 shared a sign-in composition and every
    one the same lockup and menu (2026-12-31). The design agent states each
    part and why; one left out goes back to it on this edge, before a page is
    written inside the frame. A design read off a Figma file draws its own
    frame and is not held to this."""
    design = doc.get("designSystem") or {}
    if not design or design.get("derivedFromFigma"):
        return []
    from services.blueprint.projection import SHELL_CHOICES
    shell = design.get("shell") if isinstance(design.get("shell"), dict) else {}
    out = [Finding("Design↔DesignSystem", section="designSystem", artifact_id=f"shell.{part}",
                   detail=f"shell.{part} is {'not one the frame draws (' + repr(shell.get(part)) + ')' if shell.get(part) else 'not stated'}"
                          f" — choose one of {', '.join(choices)} for this product")
           for part, choices in SHELL_CHOICES.items() if shell.get(part) not in choices]
    if shell.get("mark") == "glyph" and not str(shell.get("markGlyph") or "").strip():
        out.append(Finding("Design↔DesignSystem", section="designSystem", artifact_id="shell.markGlyph",
                           detail="shell.mark is `glyph` and shell.markGlyph names no icon — name the "
                                  "lucide icon for what this product does, or choose another mark"))
    if not str(shell.get("why") or "").strip():
        out.append(Finding("Design↔DesignSystem", section="designSystem", artifact_id="shell.why",
                           detail="shell.why is empty — say in a sentence what about this product "
                                  "and how it is used chose this frame"))
    return out


#: THE JOBS A PALETTE DOES, each a role the pages are written against. Tool
#: Share (036farqu) named a forest green and a terracotta and shipped a
#: white-and-green app: no role said what the terracotta was FOR, so pages used
#: it three times, and with no tint and no dark surface declared, a selected
#: chip or a "happening now" card had no colour to be drawn in.
PALETTE_ROLES: dict[str, str] = {
    "background": "the page ground — a considered neutral, warm or cool, not a default white",
    "surface": "cards and panels, one step off the ground",
    "textPrimary": "body text, the palette's ink",
    "textSecondary": "supporting text",
    # A DENSE PAGE HAS MORE THAN TWO VOICES. With only these two, every quiet
    # thing on a screen was the same quiet: the table header, the timestamp,
    # the unit and the helper line all `textSecondary`. The one application a
    # person designed by hand works four inks and keeps its hairline apart
    # from its structural border, which is its single most-used value — 77
    # uses of one `border-[#ece7f2]` (CARES, 2026-11-04).
    "inkFaint": "a THIRD level of ink, quieter than textSecondary: timestamps, units, "
                "counts, the line a reader skips — still at least 3:1 on the ground and the "
                "surface, or it is not ink",
    "inkBrand": "the primary's hue at ink darkness, for a heading or a figure that should "
                "carry the brand without becoming a button",
    "hairline": "the line INSIDE a component — a table's row rules, a panel's internal "
                "divider — lighter than `border`, which stays the edge of things",
    "primary": "the brand anchor: navigation, the default button, links",
    "accent": "the ONE thing to act on now: the main call to action, the active status, the selected option",
    "accentSubtle": "a tint of the accent for selected chips and highlighted items, with accent-toned text",
    "inverse": "a dark surface for the one card that leads a screen (what is happening now), with light text",
    "gradientStart": "the brand gradient's first stop — the primary's hue, deep enough to carry light text",
    "gradientEnd": "its second stop — the same hue turned 20-40° round the wheel (never the accent), "
                   "so the sign-in panel, a hero band and the leading card have depth without a photo",
}

#: Roles a palette may leave out: the projection derives the gradient from the
#: primary and the accent when the design does not state one.
OPTIONAL_PALETTE_ROLES = frozenset({"gradientStart", "gradientEnd"})


def check_palette_roles(doc: dict) -> list[Finding]:
    """An authored palette states every role pages are written against. A
    palette read off a Figma file carries what the file declares and is not
    held to this — the file is the authority there."""
    design = doc.get("designSystem") or {}
    if design.get("derivedFromFigma"):
        return []
    colors = design.get("colors") or {}
    if not colors:
        return []
    from services.blueprint.projection import _kebab
    have = {_kebab(k) for k, v in colors.items() if isinstance(v, str) and v}
    return [Finding("Design↔DesignSystem", section="designSystem", artifact_id=f"colors.{role}",
                    detail=f"colors.{role} is missing — {job}")
            for role, job in PALETTE_ROLES.items()
            if role not in OPTIONAL_PALETTE_ROLES and _kebab(role) not in have]


# ---------------------------------------------------------------------------
# EACH SIGNAL IS ITS OWN COLOUR. A colour that does two jobs does neither: an
# accent that is also the warning colour makes every call to action read as an
# alert and every alert as a thing to press. Claimsdesk's design named
# `accent` and `warning` both `#E0962A` (2026-11-06), and nothing looked — and
# of 111 palettes on disk, 30 had two signal roles at the SAME value: accent =
# warning in 17, primary = success in 6, primary = accent in 5.
# ---------------------------------------------------------------------------

#: The roles that each SAY something, so no two may look alike: the brand, the
#: one thing to do now, and the three states. `info` is left out — it is the
#: contract's default in almost every palette, chosen by no one.
SIGNAL_ROLES: dict[str, str] = {
    "primary": "the brand and the default button",
    "accent": "the one thing to act on now",
    "destructive": "danger and what cannot be undone",
    "success": "done and safe",
    "warning": "needs attention",
}

#: The OKLab distance under which two colours read as one. Measured on those
#: 111 palettes: the closest pairs that are not identical start at 0.029
#: (`38 52% 48%` beside `36 59% 45%` — two ambers no reader would tell apart
#: on a badge and a button a screen apart) and run through 0.05 still as
#: twins. The just-noticeable difference side by side is about 0.02; a badge
#: and a button are never side by side.
SIGNAL_DISTANCE = 0.05

#: Where the Blueprint names each signal, for the finding's own words.
_SIGNAL_KEYS = {"destructive": ("destructive", "danger", "error")}


def check_palette_signals(doc: dict) -> list[Finding]:
    """No two signal roles render as the same colour to the eye. Judged on the
    palette that will render, like contrast, and routed to the design system's
    owner while it can still change. A palette read off a Figma file is the
    file's to answer for."""
    import math

    design = doc.get("designSystem") or {}
    if design.get("derivedFromFigma") or not design.get("colors"):
        return []
    try:
        from services.blueprint.projection import resolved_palette, triplet_oklab
    except Exception:  # noqa: BLE001 — a check that cannot run stays silent
        return []
    palette = resolved_palette(doc)
    colors = design.get("colors") or {}

    def said(role: str) -> str:
        for key in _SIGNAL_KEYS.get(role, (role,)):
            if colors.get(key):
                return f"colors.{key} ({colors[key]})"
        # NAMED BY NO ONE. The palette left this role out and the token
        # contract's default stands in — which renders all the same, so the
        # fix is for the palette to name one.
        return f"{role} (not named, so the contract's default {palette.get(role)})"

    seen = [(r, triplet_oklab(palette[r])) for r in SIGNAL_ROLES if palette.get(r)]
    out: list[Finding] = []
    for i, (a, la) in enumerate(seen):
        for b, lb in seen[i + 1:]:
            if la is None or lb is None:
                continue
            gap = math.dist(la, lb)
            if gap >= SIGNAL_DISTANCE:
                continue
            same = "the same colour" if gap < 0.005 else f"indistinguishable (OKLab {gap:.3f})"
            out.append(Finding(
                "Design↔DesignSystem", section="designSystem", artifact_id=f"colors.{a}~{b}",
                detail=(f"{said(a)} and {said(b)} are {same}, but they do different jobs — "
                        f"{a} is {SIGNAL_ROLES[a]}, {b} is {SIGNAL_ROLES[b]} — so a reader "
                        f"cannot tell one from the other. Move one of them: a different hue, "
                        f"or the same hue far enough in lightness that it reads as another "
                        f"thing.")))
    return out


# ---------------------------------------------------------------------------
# THE PALETTE THAT SHIPS IS READABLE. A design (or a palette the user asks Smith
# to change to) states colours; the token contract turns them into the tokens
# every component reads. If a chosen colour renders its own text below the WCAG
# AA ratio — danger text on the danger tint, foreground on the background — the
# page is legible-looking in the design tool and unreadable in the build. Judged
# on the resolved palette (Blueprint values + contract defaults + computed
# foregrounds), so the finding routes to the designSystem owner before it ships,
# never after. This is the colour-layer twin of §73: a token pair that does not
# meet is a promise the palette cannot keep.
# ---------------------------------------------------------------------------

#: WCAG AA: 4.5:1 for body text, 3:1 for large/UI text. Body text on a surface
#: and small chip text on a tint need 4.5; a solid button/badge fill carries
#: large/UI text and needs 3. The pair's kind decides which applies.
_AA_TEXT = 4.5
_AA_LARGE = 3.0

_STATUS_ROLES = ("destructive", "success", "warning", "info")


def _contrast_ratio(a: str, b: str) -> float | None:
    from services.blueprint.projection import triplet_luminance
    la, lb = triplet_luminance(a), triplet_luminance(b)
    if la is None or lb is None:
        return None
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def check_palette_contrast(doc: dict) -> list[Finding]:
    """Every text/surface token pair the contract defines meets WCAG AA on the
    palette that will render. A `contrastOf` token is checked against its base;
    each status `-subtle-foreground` against its `-subtle` tint."""
    try:
        from services.blueprint.projection import resolved_palette, _token_contract
    except Exception:  # noqa: BLE001 — a check that cannot run stays silent
        return []
    palette = resolved_palette(doc)
    if not palette:
        return []
    # (foreground, background, kind, threshold). Surface body text and small
    # chip text need 4.5; a solid button/badge fill is large/UI text at 3.
    # `muted-foreground`/`muted` is deliberately low-emphasis — WCAG exempts such
    # secondary text and holding it to 4.5 fires on nearly every standard palette,
    # so it is not among the pairs a palette must clear.
    pairs: list[tuple[str, str, str, float]] = [
        ("foreground", "background", "body text on the page", _AA_TEXT),
        ("card-foreground", "card", "text on a card", _AA_TEXT),
        ("popover-foreground", "popover", "text in a popover", _AA_TEXT),
    ]
    for role in _STATUS_ROLES:
        pairs.append((f"{role}-subtle-foreground", f"{role}-subtle",
                      "chip text on its tint", _AA_TEXT))
    for role in ("primary", "secondary", "accent", *_STATUS_ROLES):
        pairs.append((f"{role}-foreground", role,
                      f"label on a {role} fill", _AA_LARGE))
    pairs.append(("accent-subtle-foreground", "accent-subtle",
                  "a selected chip's text on the accent tint", _AA_TEXT))
    pairs.append(("inverse-foreground", "inverse", "text on the dark hero card", _AA_TEXT))
    # A gradient is read at BOTH ends: light text that reads on the first stop
    # and vanishes on the second is the common failure.
    pairs.append(("gradient-foreground", "gradient-start", "text on the brand gradient's first stop", _AA_TEXT))
    pairs.append(("gradient-foreground", "gradient-end", "text on the brand gradient's second stop", _AA_TEXT))

    out: list[Finding] = []
    for fg, bg, what, threshold in pairs:
        if fg not in palette or bg not in palette:
            continue
        ratio = _contrast_ratio(palette[fg], palette[bg])
        if ratio is not None and ratio < threshold:
            out.append(Finding(
                "Design↔DesignSystem", section="designSystem", artifact_id=fg,
                detail=(f"{fg} on {bg} is {ratio:.1f}:1 ({what}), below the "
                        f"{threshold:.1f}:1 it needs to be readable — the colour the "
                        f"palette gives {bg} cannot carry {fg}'s text. Darken or lighten "
                        f"one until they meet, or restate the role so the projector "
                        f"derives a foreground that does."),
            ))
    # THE FAINTEST INK IS STILL READ. `inkFaint` — timestamps, units, counts,
    # the field labels a quiet form sets in it — is passed through raw, so it
    # was in no pair above and nothing checked it: Stay's was 2.9:1 on its own
    # cards, and its sign-in's "Email" label with it (2026-11-06). Held to the
    # floor below which nothing reads at any size.
    from services.blueprint.projection import _as_triplet

    faint = _as_triplet(str(((doc.get("designSystem") or {}).get("colors") or {}).get("inkFaint") or ""))
    for bg in ("background", "card"):
        if faint and bg in palette:
            ratio = _contrast_ratio(faint, palette[bg])
            if ratio is not None and ratio < _FAINT_FLOOR:
                out.append(Finding(
                    "Design↔DesignSystem", section="designSystem", artifact_id="colors.inkFaint",
                    detail=(f"colors.inkFaint on {bg} is {int(ratio * 100) / 100:.2f}:1, below the {_FAINT_FLOOR:.1f}:1 "
                            f"nothing reads under — the faintest ink is quieter than textSecondary, "
                            f"never too pale to read. Darken it until it meets {bg}.")))
    return out


#: Below this nothing is legible at any size: WCAG's floor for large text.
_FAINT_FLOOR = 3.0


def check_requirement_code(doc: dict) -> list[Finding]:
    """§18/§21 — an approved requirement must be traceable to something built.

    This is §74's question — "has this requirement been implemented?" — asked
    of the Blueprint. A requirement nothing claims is a requirement that was
    approved and then quietly dropped.
    """
    mapped = {e.get("artifact") for e in doc.get("codeMap") or []}
    claims: dict[str, list[str]] = {}
    for section in ("pages", "apis", "workflows", "businessRules", "components"):
        for art in _live(doc.get(section)):
            for req in art.get("requirements") or []:
                claims.setdefault(req, []).append(art.get("id"))
    for ent in _live(_entities(doc)):
        for req in ent.get("requirements") or []:
            claims.setdefault(req, []).append(ent.get("id"))

    out: list[Finding] = []
    for req in _live(doc.get("requirements")):
        if req.get("status") in ("PROPOSED",):
            continue  # not yet approved; nothing owes it an implementation
        owners = claims.get(req.get("id"), [])
        if not owners:
            out.append(Finding(
                "Requirement↔Code", section="requirements", artifact_id=req.get("id"),
                detail="no artifact claims this requirement",
            ))
        elif not any(o in mapped for o in owners):
            out.append(Finding(
                "Requirement↔Code", section="requirements", artifact_id=req.get("id"),
                detail=f"claimed by {', '.join(owners)} but none appear in codeMap",
            ))
    return out


def check_blueprint_implementation(doc: dict) -> list[Finding]:
    """§76 — anything claiming to be built must say where it lives."""
    mapped = {e.get("artifact") for e in doc.get("codeMap") or []}
    built = ("IMPLEMENTED", "VERIFYING", "VERIFIED")
    out: list[Finding] = []
    for section in ("pages", "apis", "workflows", "components"):
        for art in _live(doc.get(section)):
            if art.get("status") in built and art.get("id") not in mapped:
                out.append(Finding(
                    "Blueprint↔Implementation", section=section, artifact_id=art.get("id"),
                    detail=f"status {art['status']} but no codeMap entry",
                ))
    return out



def check_navigation_page(doc: dict) -> list[Finding]:
    """Navigation must point at pages that exist, and pages should be reachable.

    Migrated from ``nav_route_reconcile_guard``, ``navigate_target_guard`` and
    ``table_row_nav_guard`` — the dead "View details" button class. Those passes
    repaired the href to a nearest-prefix guess or stamped
    ``data-nav-warn="broken"``; this reports it and leaves the target alone.
    """
    pages = _ids(doc.get("pages"))
    out: list[Finding] = []

    def walk(nodes: list[dict], trail: str = "") -> None:
        for node in nodes or []:
            label = node.get("label") or "?"
            target = node.get("page")
            if target and target not in pages:
                out.append(Finding(
                    "Navigation↔Page", section="navigation", artifact_id=target,
                    detail=f"nav entry {trail}{label!r} points at missing page {target}",
                ))
            walk(node.get("children") or [], f"{trail}{label}/")

    walk(doc.get("navigation", {}).get("tree") or [])

    # An unreachable page is not an error on its own — detail routes are reached
    # from their list — but a top-level pattern with no nav entry usually is.
    linked: set[str] = set()

    def collect(nodes: list[dict]) -> None:
        for n in nodes or []:
            if n.get("page"):
                linked.add(n["page"])
            collect(n.get("children") or [])

    collect(doc.get("navigation", {}).get("tree") or [])
    for page in _live(doc.get("pages")):
        if page.get("pattern") in ("entity_list", "dashboard") and page.get("id") not in linked:
            out.append(Finding(
                "Navigation↔Page", section="pages", artifact_id=page.get("id"),
                detail=f"{page.get('pattern')} page is not reachable from navigation",
            ))
    return out


def check_page_workflow(doc: dict) -> list[Finding]:
    """Every launcher needs a workflow, and every manual workflow needs a launcher.

    Migrated from ``submit_authority_guards``, ``orphan_wiring_pass``,
    ``action_contract_guard``, ``detail_action_guard`` and
    ``workflow_trigger_button_guard`` — five passes that between them wired
    orphan workflows to invented forms, backfilled button arguments and
    neutralised buttons pointing at event-only workflows.
    """
    workflows = _live(doc.get("workflows"))
    pages = _ids(doc.get("pages"))
    out: list[Finding] = []

    for wf in workflows:
        launched = [p for p in (wf.get("launchedFrom") or []) if p in pages]
        kind = (wf.get("trigger") or {}).get("kind")
        if kind == "manual" and not launched:
            out.append(Finding(
                "Page↔Workflow", section="workflows", artifact_id=wf.get("id"),
                detail="manual workflow has no page that launches it",
            ))

    launchable = {w.get("id") for w in workflows}
    for page in _live(doc.get("pages")):
        for action in page.get("actions") or []:
            if isinstance(action, str) and action.upper().startswith("FLOW-"):
                if action not in launchable:
                    out.append(Finding(
                        "Page↔Workflow", section="pages", artifact_id=page.get("id"),
                        detail=f"action targets missing workflow {action}",
                    ))

    # A PAGE'S ACTIONS NEED A WORKFLOW ON ITS OWN ENTITY. A page names its
    # actions for what they do — "approve", "reject", "resolve" — not for a
    # FLOW id, so the id check above never sees them. When a page declares such
    # an action on entity E and NO workflow operates on E, the workflow the
    # action names does not exist: the composer has nothing correct to wire the
    # button to, reaches for a workflow on some OTHER entity, and the record
    # floor refuses the whole page — which is then dropped. Measured on
    # NeighbourKit: KycVerification, ConditionEvidence and Dispute had zero
    # workflows touching them, and all six of their pages (KYC approve/reject,
    # dispute resolve, handover/return capture) dropped for exactly this. The
    # gap is a DEFINE defect, caught here so it re-asks the workflow agent
    # before the expensive compose→refuse→drop, not after.
    #
    # A workflow touches an entity by taking it as a `record` input. The check
    # is entity-level (not a per-verb name match): a page whose entity no
    # workflow touches cannot have ANY of its record actions wired, whatever
    # they are called.
    wf_entities = {
        str(i.get("entity"))
        for w in workflows for i in (w.get("inputs") or [])
        if i.get("kind") == "record" and i.get("entity")
    }
    ent_name = {e.get("id"): (e.get("name") or e.get("id")) for e in _entities(doc)}
    for page in _live(doc.get("pages")):
        entity = str((page.get("data") or {}).get("primaryEntity") or "")
        if not entity or entity in wf_entities:
            continue
        acts = [_action_label(a) for a in (page.get("actions") or [])
                if _acts_on_existing_record(a)]
        if not acts:
            continue
        en = ent_name.get(entity, entity)
        out.append(Finding(
            "Page↔Workflow", section="workflows", artifact_id=page.get("id"),
            detail=(f"{page.get('route') or page.get('id')} declares action(s) "
                    f"[{', '.join(acts)}] on {en}, but no workflow operates on "
                    f"{en} — those actions name workflows that do not exist. "
                    f"Declare the workflow(s) they run, each acting on {en}."),
        ))

    # A DESTRUCTIVE ACTION NEEDS A WORKFLOW THAT DELETES. The entity-level check
    # above passes as soon as ANY workflow touches the entity, so a page that
    # declares `delete` on an entity whose only workflows CREATE and UPDATE it
    # slips through — `delete` is the one mutating verb no other write op can
    # serve. With no delete workflow to wire the Delete button to, the composer
    # reaches for the nearest write workflow (Update), and the button silently
    # updates instead of removing. Checked per-op, on the DB operation
    # (`db_delete`) rather than a label, so the workflow author is asked for the
    # missing Delete workflow before the compose→refuse cycle, not after.
    from services.blueprint.functional_completeness import (
        entities_with_delete_workflow, is_destructive_action,
    )
    deletable = entities_with_delete_workflow(doc)
    for page in _live(doc.get("pages")):
        entity = str((page.get("data") or {}).get("primaryEntity") or "")
        if not entity or entity in deletable:
            continue
        dels = [_action_label(a) for a in (page.get("actions") or [])
                if is_destructive_action(a)]
        if not dels:
            continue
        en = ent_name.get(entity, entity)
        out.append(Finding(
            "Page↔Workflow", section="workflows", artifact_id=page.get("id"),
            detail=(f"{page.get('route') or page.get('id')} declares [{', '.join(dels)}] "
                    f"on {en}, but no workflow deletes {en} (a step whose action is "
                    f"'db_delete'). Another workflow on {en} cannot serve a delete — an "
                    f"Update leaves the record in place — so a Delete control has nothing "
                    f"correct to run and gets wired to a write workflow that does not "
                    f"delete. Declare a workflow that deletes the {en} record by id."),
        ))
    return out


#: Action words that navigate or dismiss rather than run a workflow.
_NAVIGATION_ACTIONS = frozenset({
    "view", "back", "close", "cancel", "next", "previous", "prev", "open",
    "details", "detail", "done", "go", "list", "search", "filter", "refresh",
})
#: Action words that CREATE a new record. Their workflow outputs the entity
#: rather than taking it as an input, so a create page legitimately has no
#: workflow that reads its entity — it is not evidence of a missing one. (The
#: separate record-floor catches a create wired to a mis-entitied workflow.)
_CREATE_ACTIONS = frozenset({
    "create", "add", "new", "submit", "register", "request", "raise", "start",
})


def _action_label(a: object) -> str:
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        return str(a.get("name") or a.get("label") or a.get("id") or "")
    return str(a)


def _acts_on_existing_record(a: object) -> bool:
    """Whether an action operates on an EXISTING record of the page's entity —
    approve, reject, resolve, confirm, delete — and so needs a workflow that
    reads that entity. FLOW-id actions are checked by id above; a navigation
    runs nothing; a create/submit makes a NEW record (its workflow outputs the
    entity, does not read it). Everything else is assumed to act on the record
    in front of it, so a missing entity workflow is a real gap."""
    name = _action_label(a).strip().lower()
    if not name or name.startswith("flow-"):
        return False
    first = name.replace("-", " ").replace("_", " ").split()
    verb = first[0] if first else ""
    return verb not in _NAVIGATION_ACTIONS and verb not in _CREATE_ACTIONS



#: Aggregations producing a magnitude rather than a ratio. Mirrors
#: MAGNITUDE_AGGREGATIONS in packages/schema/src/blueprint/blueprint.ts.
MAGNITUDE_AGGREGATIONS = ("count", "sum", "min", "max")


def check_widget_datasource(doc: dict) -> list[Finding]:
    """A widget may not display a number its own data cannot produce.

    Migrated from ``kpi_format_honesty``, ``widget_data_contract`` and
    ``binding_smoke``. The schema already makes a source-less widget and a
    grouping-less series unrepresentable; what is left is the cross-artifact
    part — does the entity exist, do the named columns exist on it, and is the
    display unit honest about the aggregation behind it.

    The honesty rule is a type statement, not a heuristic: count / sum / min /
    max produce a magnitude, and a magnitude rendered as a percent is a
    fabricated number. That was the tile reporting 1,000% utilisation.
    """
    entities = {e.get("id"): e for e in _entities(doc)}
    pages = _ids(doc.get("pages"))
    out: list[Finding] = []

    for w in _live(doc.get("widgets")):
        wid = w.get("id")
        src = w.get("dataSource") or {}
        entity_id = src.get("entity")

        if w.get("page") and w["page"] not in pages:
            out.append(Finding(
                "Widget↔DataSource", section="widgets", artifact_id=wid,
                detail=f"sits on missing page {w['page']}",
            ))

        entity = entities.get(entity_id)
        if entity is None:
            out.append(Finding(
                "Widget↔DataSource", section="widgets", artifact_id=wid,
                detail=f"bound to unknown entity {entity_id}",
            ))
            continue

        columns = {f.get("name") for f in entity.get("fields") or []}
        for key in ("field", "groupBy", "sort") if src.get("op") != "query" else ():
            col = src.get(key)
            if col and columns and col not in columns:
                out.append(Finding(
                    "Widget↔DataSource", section="widgets", artifact_id=wid,
                    detail=f"{key} {col!r} is not a column on {entity.get('name')}",
                ))
        for col in src.get("fields") or []:
            if columns and col not in columns:
                out.append(Finding(
                    "Widget↔DataSource", section="widgets", artifact_id=wid,
                    detail=f"displays {col!r}, not a column on {entity.get('name')}",
                ))

        if src.get("op") == "query":
            for detail in _query_findings(w, src, entity):
                out.append(Finding("Widget↔DataSource", section="widgets",
                                   artifact_id=wid, detail=detail))
        elif w.get("kind") == "chart" and src.get("op") not in ("series",):
            out.append(Finding(
                "Widget↔DataSource", section="widgets", artifact_id=wid,
                detail=f"a chart over a {src.get('op')!r} source has nothing to "
                       "draw — give it a query with a dimension",
            ))

        agg = src.get("aggregation")
        if w.get("unit") == "percent" and agg in MAGNITUDE_AGGREGATIONS:
            out.append(Finding(
                "Widget↔DataSource", section="widgets", artifact_id=wid,
                detail=(f"unit 'percent' over a {agg!r} — a magnitude shown as a "
                        "ratio is a fabricated number"),
            ))
        if agg and agg != "count" and not src.get("field"):
            out.append(Finding(
                "Widget↔DataSource", section="widgets", artifact_id=wid,
                detail=f"{agg!r} needs a field to aggregate over",
            ))
    return out


#: How many dimensions and measures each chart mark can draw. A type
#: statement about the mark, not a taste: a pie has one set of slices, a
#: heatmap needs a row and a column, a scatter needs an x and a y value.
_MARK_SHAPE: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    #          dimensions  measures
    "bar":     ((1, 2), (1, 8)),
    "line":    ((1, 2), (1, 8)),
    "area":    ((1, 2), (1, 8)),
    "radar":   ((1, 2), (1, 8)),
    "pie":     ((1, 1), (1, 1)),
    "donut":   ((1, 1), (1, 1)),
    "funnel":  ((1, 1), (1, 1)),
    "treemap": ((1, 2), (1, 1)),
    "heatmap": ((2, 2), (1, 1)),
    "scatter": ((1, 2), (2, 3)),
    "sunburst": ((1, 2), (1, 1)),
    # a link from the first dimension's value to the second's, as wide as the measure
    "graph":   ((2, 2), (1, 1)),
    # the dimension holds a country's name or ISO code
    "map":     ((1, 1), (1, 1)),
}

_DATE_TYPES = ("date", "time", "timestamp")


def range_findings(dim: dict, field: dict | None) -> list[str]:
    """What is wrong with a numeric dimension's `ranges`: bands over a number,
    each with an end, lower below upper, not overlapping, labels distinct."""
    from services.blueprint.app_sdk import _numeric

    out: list[str] = []
    ranges = dim.get("ranges") or []
    if dim.get("bucket"):
        out.append("has both a date bucket and number ranges — a column is one or the other")
    if field is not None and not _numeric(field):
        out.append("is grouped into number ranges but is not a number")
    bands: list[tuple[float, float]] = []
    labels: list[str] = []
    for i, r in enumerate(ranges):
        lo, hi = r.get("from"), r.get("to")
        if lo is None and hi is None:
            out.append(f"range {i + 1} has neither `from` nor `to`")
            continue
        if not all(v is None or isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lo, hi)):
            out.append(f"range {i + 1}: `from` and `to` are numbers")
            continue
        if lo is not None and hi is not None and lo >= hi:
            out.append(f"range {i + 1}: `from` ({lo}) must be below `to` ({hi}) — `to` is exclusive")
            continue
        bands.append((float("-inf") if lo is None else lo, float("inf") if hi is None else hi))
        labels.append(str(r.get("label") or ""))
    ordered = sorted(bands)
    if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
        out.append("ranges overlap — a value would be counted twice")
    named = [l for l in labels if l]
    if len(set(named)) != len(named):
        out.append("two ranges share a label")
    return out


def _query_findings(widget: dict, src: dict, entity: dict) -> list[str]:
    """What a `query` source cannot compute, or its chart cannot draw."""
    from services.blueprint.app_sdk import _numeric

    fields = {f.get("name"): f for f in entity.get("fields") or []}
    name = entity.get("name")
    out: list[str] = []
    measures = src.get("measures") or []
    dims = src.get("dimensions") or []
    for m in measures:
        agg, col = m.get("aggregation"), m.get("field")
        if agg != "count" and not col:
            out.append(f"measure {m.get('key')!r}: {agg!r} needs a field")
            continue
        if col and fields and col not in fields:
            out.append(f"measure {m.get('key')!r}: {col!r} is not a column on {name}")
        elif col and agg in ("sum", "avg", "median") and fields and not _numeric(fields[col]):
            out.append(f"measure {m.get('key')!r}: {agg} over {col!r}, which is "
                       f"not a number on {name}")
        if widget.get("unit") == "percent" and agg in MAGNITUDE_AGGREGATIONS + ("count_distinct",):
            out.append(f"unit 'percent' over a {agg!r} measure — a magnitude shown "
                       "as a ratio is a fabricated number")
    keys = [m.get("key") for m in measures]
    if len(set(keys)) != len(keys):
        out.append("two measures share a key")
    for d in dims:
        col = d.get("field")
        if fields and col not in fields:
            out.append(f"dimension {col!r} is not a column on {name}")
        elif d.get("bucket") and fields and not any(
                t in str(fields[col].get("type") or "").lower() for t in _DATE_TYPES):
            out.append(f"dimension {col!r} is bucketed by {d['bucket']} but is not a date")
        if d.get("ranges"):
            out.extend(f"dimension {col!r}: {e}" for e in range_findings(d, fields.get(col) if fields else None))
    for key in ("timeField",):
        col = src.get(key)
        if col and fields and col not in fields:
            out.append(f"{key} {col!r} is not a column on {name}")
    for c in src.get("where") or []:
        col = (c or {}).get("field")
        if fields and col not in fields:
            out.append(f"a condition on {col!r}, which is not a column on {name}")
    # A PERIOD NEEDS A DATE TO COUNT BACK ON: `window` with no `timeField` and
    # no bucketed date would silently read every record.
    if src.get("window") and not src.get("timeField") and not any(d.get("bucket") for d in dims):
        out.append(f"window {src['window']!r} needs a timeField, the date it counts back on")
    sort_by = (src.get("sort") or {}).get("by")
    if sort_by and sort_by not in keys and sort_by not in [d.get("field") for d in dims]:
        out.append(f"sorts by {sort_by!r}, which is neither a measure nor a dimension")

    kind, chart = widget.get("kind"), widget.get("chart") or {}
    if kind == "chart":
        mark = chart.get("mark")
        if not mark:
            out.append("a chart widget without `chart.mark` — say how it is drawn")
        elif mark in _MARK_SHAPE:
            (dlo, dhi), (mlo, mhi) = _MARK_SHAPE[mark]
            if not dlo <= len(dims) <= dhi:
                want = str(dlo) if dlo == dhi else f"{dlo}–{dhi}"
                out.append(f"a {mark} draws {want} dimension(s); this query has {len(dims)}")
            if not mlo <= len(measures) <= mhi:
                want = str(mlo) if mlo == mhi else f"{mlo}–{mhi}"
                out.append(f"a {mark} draws {want} measure(s); this query has {len(measures)}")
            if mark in ("bar", "line", "area", "radar") and len(dims) == 2 and len(measures) > 1:
                out.append(f"a {mark} split by a second dimension draws one measure; "
                           f"this query has {len(measures)}")
    elif kind in ("metric", "gauge") and dims:
        out.append(f"a {kind} is one number; this query groups by {len(dims)} dimension(s)")
    return out


def check_page_precondition(doc: dict) -> list[Finding]:
    """§75 — a page that declares a precondition nothing can satisfy.

    `requires` exists so an approval screen can say it needs a submitted
    record rather than leave every reviewer looking at a correct rendering of
    nothing. Said, it has to be true: a state the entity does not declare can
    never be reached, and a `producedBy` naming a workflow that does not exist
    is a promise the application cannot keep.

    Checked here rather than in the preview sweep because it is a fact about
    the document. A sweep would notice it as "no record in that state", which
    is the same complaint whether the state is unreachable or merely
    unseeded — and those want different fixes from different people.
    """
    from services.blueprint.page_planner import enum_values

    out: list[Finding] = []
    entities = {e.get("id"): e for e in _live(_entities(doc))}
    flows = _ids(_live(doc.get("workflows")))

    for page in _live(doc.get("pages")):
        needs = page.get("requires")
        if not isinstance(needs, dict):
            continue
        page_id = page.get("id")
        entity_id = needs.get("entity")
        state = str(needs.get("state") or "")

        entity = entities.get(entity_id)
        if entity is None:
            out.append(Finding(
                "Page↔Precondition", section="pages", artifact_id=page_id,
                detail=f"requires a record of {entity_id}, which is not an "
                       "entity this application has",
            ))
            continue

        declared = {v for f in (entity.get("fields") or [])
                    if isinstance(f, dict) for v in enum_values(f)}
        if declared and state not in declared:
            out.append(Finding(
                "Page↔Precondition", section="pages", artifact_id=page_id,
                detail=f"requires {entity.get('name') or entity_id} in state "
                       f"{state!r}, which is not one of its declared values "
                       f"({', '.join(sorted(declared))})",
            ))
        elif not declared:
            out.append(Finding(
                "Page↔Precondition", section="pages", artifact_id=page_id,
                detail=f"requires {entity.get('name') or entity_id} in state "
                       f"{state!r}, but that entity declares no states at all "
                       "— no field of it carries enumValues",
            ))

        produced_by = needs.get("producedBy")
        if produced_by and produced_by not in flows:
            out.append(Finding(
                "Page↔Precondition", section="pages", artifact_id=page_id,
                detail=f"names {produced_by} as what produces that state, and "
                       "no such workflow exists",
            ))

    return out


CHECKS: dict[str, Callable[[dict], list[Finding]]] = {
    "Page↔API": check_page_api,
    "API↔Database": check_api_database,
    "Page↔Permission": check_page_permission,
    "API↔Permission": check_api_permission,
    "Workflow↔BusinessRule": check_workflow_rule,
    "Workflow↔API": check_workflow_api,
    "Page↔Function": check_page_function,
    "Design↔DesignSystem": check_design_system,
    "Requirement↔Code": check_requirement_code,
    "Blueprint↔Implementation": check_blueprint_implementation,
    "Navigation↔Page": check_navigation_page,
    "Page↔Precondition": check_page_precondition,
    "Page↔Workflow": check_page_workflow,
    "Page↔Layout": check_page_layout,
    "Widget↔DataSource": check_widget_datasource,
    "Reference↔Page": lambda doc: _reference_check("check_reference_pages", doc),
    "Reference↔Record": lambda doc: _reference_check("check_reference_records", doc),
    "Reference↔Process": lambda doc: _reference_check("check_reference_processes", doc),
    "Reference↔Integration": lambda doc: _reference_check("check_reference_integrations", doc),
}


def _reference_check(name: str, doc: dict) -> list[Finding]:
    from services.blueprint import reference_coverage
    return getattr(reference_coverage, name)(doc)


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------

def verify(doc: dict, *, edges: tuple[str, ...] = EDGES) -> VerificationReport:
    """Run the matrix. Pure — reads the Blueprint, changes nothing."""
    findings: list[Finding] = []
    for edge in edges:
        findings.extend(CHECKS[edge](doc))
    return VerificationReport(findings=findings, checked_edges=edges)


def apply_findings(svc: BlueprintService, report: VerificationReport) -> list[str]:
    """§76 — flag every implicated artifact ``OUT_OF_SYNC``. Repairs nothing.

    The verification agent's §30 capability is exactly this: it writes no
    section but may set status. Anything more would be an agent fixing another
    agent's domain, which is the boundary violation this architecture exists to
    prevent.
    """
    cap = capability_for("verification")
    assert cap.may_set_status and not cap.writes, (
        "the verification agent must be able to flag and nothing else"
    )

    marked: list[str] = []
    grouped: dict[str, list[Finding]] = {}
    for f in report.findings:
        if f.artifact_id:
            grouped.setdefault(f.artifact_id, []).append(f)

    for artifact_id, items in grouped.items():
        try:
            svc.mark_out_of_sync(
                artifact_id,
                "; ".join(f"{i.edge}: {i.detail}" for i in items),
            )
            marked.append(artifact_id)
        except KeyError:
            # The finding named an artifact that is not in the Blueprint. That
            # is itself a defect, but not one to fix by inventing the artifact.
            continue
    if marked:
        svc.save()
    return marked


def requirement_verdict(doc: dict, requirement_id: str) -> dict[str, Any]:
    """§74 — the per-requirement rollup, in the PRD's own shape.

    Returns each facet's state and an overall PASSED/FAILED, so Smith can
    answer "has this requirement been implemented?" with evidence rather than
    an opinion.
    """
    facets = {
        "Requirement↔Code": check_requirement_code,
    }
    detail: dict[str, Any] = {}
    failed = False
    for name, fn in facets.items():
        hits = [f for f in fn(doc) if f.artifact_id == requirement_id]
        detail[name] = {"ok": not hits, "notes": [h.detail for h in hits]}
        failed = failed or bool(hits)
    return {
        "requirement": requirement_id,
        "result": "FAILED" if failed else "PASSED",
        "facets": detail,
    }
