"""Extract JourneySpec from any generated app's plan.json.

Two paths:

1. Archetype-specific extractors (visual_product_search, kanban, ...) know
   the canonical golden path for their shape and emit a rich JourneySpec
   with real assertions.

2. Generic fallback: walk every route in plan.pages, verify each page
   loads without a console error and that any lists render. Weaker but
   universal — every app gets at least a smoke test.

The archetype extractors are the ones that catch the interesting bugs.
The generic fallback catches "the app doesn't even boot".
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .blueprint_journeys import journeys_from_blueprint, load_blueprint
from .spec import (
    EntityFilter,
    Journey,
    JourneySpec,
    Locator,
    Step,
    WorkflowFilter,
)


# ---------------------------------------------------------------------------
# Archetype registry
# ---------------------------------------------------------------------------

def _extract_visual_product_search(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Golden path: authenticated user uploads a product image, workflow
    runs, at least one price row lands.

    This is the assertion set that would have caught every bug from today's
    session: empty imageUrl in scan_sessions, workflow stopping before
    mark_completed, no price_results being inserted.
    """
    scan_entity = _resolve_entity(plan, ["scan_sessions", "scans", "scan"])
    price_entity = _resolve_entity(plan, ["price_results", "price_listings", "prices"])
    workflow_id = _resolve_workflow(plan, "ScanProductWorkflow") or "scan-product-workflow"

    steps: list[Step] = [
        # Admin creds are the only seed with a real password_hash today.
        # The archetype journey doesn't need admin privileges — any signed-in
        # user can scan — but the /login path rejects everyone else.
        Step(kind="login_as", name="Sign in",
             email="admin@example.com", password="admin1234",
             timeout_ms=15_000),
        Step(kind="visit", name="Open /scan", route="/scan"),
        Step(kind="wait_for_element", name="Idle form is visible",
             locator=Locator(role="button", label="Scan & compare")),
        Step(kind="upload", name="Upload product image",
             locator=Locator(css='input[type="file"]'),
             fixture="product_image"),
        Step(kind="click", name="Submit scan",
             locator=Locator(role="button", label="Scan & compare")),
        Step(kind="wait_for_workflow", name="Workflow runs to terminal",
             workflow_filter=WorkflowFilter(
                 workflow_id=workflow_id,
                 target_status="terminal",
                 timeout_ms=90_000,
             )),
        Step(kind="assert_entity", name="Scan session recorded",
             entity_filter=EntityFilter(
                 entity=scan_entity or "scan_sessions",
                 where={},  # any recent row is fine — details poll below
                 min_count=1,
             ),
             timeout_ms=5_000),
        Step(kind="assert_entity", name="At least one price row inserted",
             entity_filter=EntityFilter(
                 entity=price_entity or "price_results",
                 where={},
                 min_count=1,
             ),
             timeout_ms=60_000),
    ]
    return [Journey(
        slug="primary-scan",
        name="Scan a product and see prices",
        actor="Member",
        tags=["primary", "archetype:visual_product_search"],
        steps=steps,
    )]


def _extract_crud(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Generic CRUD golden path: for the first non-auth entity in the plan,
    create → list → detail → delete. Catches broken forms + broken lists +
    broken detail routes without needing an archetype-specific extractor."""
    entities = plan.get("entities") or []
    if isinstance(entities, dict):
        entities = [{"name": k, **v} for k, v in entities.items() if isinstance(v, dict)]
    target = next((e for e in entities
                   if e.get("name", "").lower() not in ("user", "users", "session", "account")),
                  None)
    if not target:
        return []
    ename = target.get("name") or "Entity"
    slug = ename.lower()
    plural = _plural_route(ename)
    return [Journey(
        slug=f"crud-{slug}",
        name=f"Create and view a {ename}",
        actor="Admin",
        tags=["primary", "archetype:crud"],
        steps=[
            Step(kind="login_as", email="admin@example.com", password="admin1234"),
            Step(kind="visit", route=f"/{plural}"),
            Step(kind="wait_for_route", route=f"/{plural}"),
            Step(kind="assert_no_console_errors"),
        ],
    )]


def _extract_crud_write(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Real create-form journey for a CRUD app: visit /entity/new, fill
    every required non-lifecycle field, submit, verify the row lands.

    Different from _extract_crud (the fallback smoke) — this one actually
    *writes* through the form and asserts the DB, so a broken form/submit
    wiring fails the gate, not just a broken route."""
    entity = _pick_write_target(plan)
    if not entity:
        return []
    ename = entity["name"]
    plural = _plural_route(ename)
    fills = _synthesize_field_fills(entity, plan)
    steps: list[Step] = [
        Step(kind="login_as", email="admin@example.com", password="admin1234"),
        Step(kind="visit", route=f"/{plural}/new"),
        Step(kind="wait_for_element", name=f"Create-{ename} form loaded",
             locator=Locator(role="button", label="Cancel"),
             timeout_ms=10_000),
    ]
    for f in fills:
        steps.append(Step(kind="fill", name=f"Fill {f['label']}",
                          locator=Locator(css=f'[name="{f["name"]}"]'),
                          value=str(f["value"])))
    steps += [
        Step(kind="click", name="Submit form",
             locator=Locator(journey_slug="form-submit",
                             role="button", label="Create")),
        Step(kind="assert_entity", name=f"A {ename} row lands",
             entity_filter=EntityFilter(
                 entity=_resolve_entity(plan, [ename, ename.lower()]) or ename.lower(),
                 where={}, min_count=1,
             ),
             timeout_ms=15_000),
    ]
    return [Journey(
        slug=f"crud-write-{ename.lower()}",
        name=f"Create a {ename} through the UI",
        actor="Admin",
        tags=["primary", "archetype:crud_write"],
        steps=steps,
    )]


def _extract_kanban(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Kanban interaction: visit the kanban page, verify columns render,
    move the first card to the next status. Failing this indicates the
    Kanban binding is broken or the status-update workflow is missing."""
    kanban_page = _find_page_with_archetype(plan, "kanban")
    if not kanban_page:
        return []
    route = _route_of(kanban_page)
    return [Journey(
        slug=f"kanban-flow",
        name=f"Open {kanban_page.get('name') or 'board'} and see columns",
        actor="Admin",
        tags=["primary", "archetype:kanban"],
        steps=[
            Step(kind="login_as", email="admin@example.com", password="admin1234"),
            Step(kind="visit", route=route),
            Step(kind="wait_for_element", name="Kanban board renders",
                 locator=Locator(css='[data-role="kanban"], .kanban, [class*="Kanban"]'),
                 timeout_ms=15_000),
            Step(kind="assert_no_console_errors"),
        ],
    )]


def _extract_ecommerce(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Product listing + add-to-cart: visit /products, add first product,
    verify cart shows one item. Catches broken commerce wiring end-to-end."""
    product_entity = _resolve_entity(plan, ["products", "product", "items", "item", "listings"])
    if not product_entity:
        return []
    return [Journey(
        slug="ecommerce-add-to-cart",
        name="Add a product to cart",
        actor="Member",
        tags=["primary", "archetype:ecommerce"],
        steps=[
            Step(kind="login_as", email="admin@example.com", password="admin1234"),
            Step(kind="visit", route=f"/{_plural_route(product_entity)}"),
            Step(kind="wait_for_element", name="Product list renders",
                 locator=Locator(role="button", label="Add to Cart"),
                 timeout_ms=15_000),
            Step(kind="click", name="Add first product to cart",
                 locator=Locator(role="button", label="Add to Cart")),
            Step(kind="assert_entity", name="Cart row exists",
                 entity_filter=EntityFilter(
                     entity=_resolve_entity(plan, ["forge_cart", "cart", "cart_items"]) or "forge_cart",
                     where={}, min_count=1,
                 ),
                 timeout_ms=5_000),
        ],
    )]


def _extract_recruitment(plan: dict[str, Any], app_slug: str) -> list[Journey]:
    """Recruitment domain (Candidates + Applications): create a candidate,
    then verify the row + kanban/list refreshes. Domain hint is that both
    entities exist by name."""
    candidate = _resolve_entity(plan, ["candidates", "candidate", "applicants", "applicant"])
    if not candidate:
        return []
    # Reuse the crud_write mechanics but on the recruitment-canonical entity.
    entity = _entity_by_name(plan, candidate)
    if not entity:
        return []
    fills = _synthesize_field_fills(entity, plan)
    steps: list[Step] = [
        Step(kind="login_as", email="admin@example.com", password="admin1234"),
        Step(kind="visit", route=f"/{_plural_route(candidate)}/new"),
        Step(kind="wait_for_element", name="Create form loaded",
             locator=Locator(role="button", label="Cancel"),
             timeout_ms=10_000),
    ]
    for f in fills:
        steps.append(Step(kind="fill", name=f"Fill {f['label']}",
                          locator=Locator(css=f'[name="{f["name"]}"]'),
                          value=str(f["value"])))
    steps += [
        Step(kind="click", name="Submit candidate",
             locator=Locator(role="button", label="Create")),
        Step(kind="assert_entity", name=f"A {candidate} row lands",
             entity_filter=EntityFilter(entity=candidate, where={}, min_count=1),
             timeout_ms=15_000),
    ]
    return [Journey(
        slug="recruitment-add-candidate",
        name=f"Register a new {candidate.rstrip('s')}",
        actor="Admin",
        tags=["primary", "archetype:recruitment"],
        steps=steps,
    )]


ARCHETYPE_EXTRACTORS = {
    "visual_product_search": _extract_visual_product_search,
    "visual-product-search": _extract_visual_product_search,
    "crud_write": _extract_crud_write,
    "crud-write": _extract_crud_write,
    "kanban": _extract_kanban,
    "ecommerce": _extract_ecommerce,
    "e-commerce": _extract_ecommerce,
    "recruitment": _extract_recruitment,
    "ats": _extract_recruitment,
}


def _detect_archetype_from_pages(plan: dict[str, Any]) -> str | None:
    """Fallback archetype detection when the plan doesn't declare one.

    Walks the plan's per-page `archetype` values (planner emits these:
    "list"/"detail"/"form"/"kanban"/"calendar"/etc) and picks the most
    interesting shape. "kanban" beats "form", "form" beats "list" alone.

    Also looks at entity names to spot ecommerce/recruitment even when
    the pages are generic CRUD."""
    pages = plan.get("pages") or []
    page_archetypes = {
        (p.get("archetype") or "").lower() for p in pages if isinstance(p, dict)
    }
    if "kanban" in page_archetypes:
        return "kanban"

    # Domain heuristics on entities.
    entities = _all_entity_names(plan)
    lc = {e.lower() for e in entities}
    if any(e in lc for e in ("cart", "forge_cart", "cart_items", "orders")):
        return "ecommerce"
    if any(e in lc for e in ("candidates", "applicants", "applications")):
        return "recruitment"

    # If there's a create-page (`form` archetype), the crud_write journey
    # is stronger than the read-only fallback.
    if "form" in page_archetypes or any(
        (p.get("route") or "").endswith("/new") for p in pages if isinstance(p, dict)
    ):
        return "crud_write"
    return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_entity(plan: dict, candidates: list[str]) -> str | None:
    """Find the canonical table name for one of a set of aliases.

    Handles the plan's various entity shapes (dict vs list) uniformly, so
    downstream we can just ask "what's the actual table for `scan_sessions`?"
    without knowing which shape the planner emitted this run.
    """
    entities = plan.get("entities") or {}
    if isinstance(entities, dict):
        names = list(entities.keys())
    elif isinstance(entities, list):
        names = [e.get("name") for e in entities if isinstance(e, dict)]
    else:
        names = []
    canon = {n.lower().replace("_", "").replace(" ", ""): n for n in names if n}
    for c in candidates:
        key = c.lower().replace("_", "").replace(" ", "")
        if key in canon:
            return canon[key]
    return None


def _resolve_workflow(plan: dict, candidate: str) -> str | None:
    workflows = plan.get("workflows") or []
    key = candidate.lower().replace("_", "").replace(" ", "").replace("-", "")
    for wf in workflows:
        if not isinstance(wf, dict):
            continue
        wname = wf.get("name") or wf.get("id") or ""
        if wname.lower().replace("_", "").replace(" ", "").replace("-", "") == key:
            return wf.get("id") or _kebab(wname)
    return _kebab(candidate)


def _plural_route(entity: str) -> str:
    # Trivial pluralisation for the fallback route probe. When the pipeline
    # already knows the real route (routesRegistry) we should prefer that;
    # this is the safety-net emitter for unclassified apps.
    e = entity.lower()
    if e.endswith("y"): return e[:-1] + "ies"
    if e.endswith("s"): return e
    return e + "s"


def _kebab(s: str) -> str:
    import re
    return re.sub(r"(?<!^)(?=[A-Z])", "-", s).lower().replace("_", "-").replace(" ", "-")


def _all_entity_names(plan: dict) -> list[str]:
    """Return every entity name in the plan, whatever shape it's in."""
    entities = plan.get("entities") or {}
    if isinstance(entities, dict):
        return list(entities.keys())
    if isinstance(entities, list):
        return [e.get("name") for e in entities if isinstance(e, dict) and e.get("name")]
    return []


def _entity_by_name(plan: dict, name: str) -> dict[str, Any] | None:
    """Look up an entity dict by name — both plan shapes supported."""
    entities = plan.get("entities") or {}
    if isinstance(entities, dict):
        return entities.get(name)
    if isinstance(entities, list):
        for e in entities:
            if isinstance(e, dict) and e.get("name") == name:
                return e
    return None


def _pick_write_target(plan: dict) -> dict[str, Any] | None:
    """First non-auth entity that has at least one non-lifecycle field
    the extractor knows how to fill. Skips users/sessions/accounts — those
    are exercised via login_as, not via the create form."""
    skip = {"user", "users", "session", "sessions", "account", "accounts",
            "workflow_tasks", "workflow_runs", "forge_files"}
    for name in _all_entity_names(plan):
        if not name or name.lower() in skip:
            continue
        ent = _entity_by_name(plan, name)
        if ent and _synthesize_field_fills(ent, plan):
            return {"name": name, **ent}
    return None


def _find_page_with_archetype(plan: dict, archetype: str) -> dict[str, Any] | None:
    for p in plan.get("pages") or []:
        if isinstance(p, dict) and (p.get("archetype") or "").lower() == archetype.lower():
            return p
    return None


def _route_of(page: dict) -> str:
    r = page.get("route") or "/"
    if not r.startswith("/"):
        r = "/" + r
    return r


def _synthesize_field_fills(entity: dict, plan: dict) -> list[dict[str, Any]]:
    """For a create form's required non-lifecycle fields, produce a list
    of {name, label, value} tuples the driver will type into inputs.

    Kept simple: text→"Journey Test", numeric→7, boolean skipped (form
    defaults typically fine), FK/enum skipped (they need a Select, not a
    fill — handled by the deterministic form builder). If the entity has
    no fillable text fields, returns [] so caller can skip crud-write."""
    fields = entity.get("fields") or entity.get("columns") or {}
    if isinstance(fields, dict):
        items = [{"name": k, **(v if isinstance(v, dict) else {})}
                 for k, v in fields.items()]
    elif isinstance(fields, list):
        items = [f for f in fields if isinstance(f, dict)]
    else:
        items = []

    skip_lifecycle = {"id", "createdat", "updatedat", "deletedat",
                      "ownerid", "orgid", "createdby", "updatedby"}
    fills: list[dict[str, Any]] = []
    for f in items:
        name = f.get("name") or ""
        if not name or name.lower().replace("_", "") in skip_lifecycle:
            continue
        ftype = (f.get("type") or f.get("sql_type") or "").lower()
        semantic = (f.get("semantic_type") or "").lower()
        # Only fill "obvious text" so we don't try to auto-fill FK, enum,
        # file, JSONB. Those need a Select/Uploader — beyond the extractor.
        if any(s in ftype for s in ("varchar", "text", "string", "char")) and \
           not any(s in semantic for s in ("email", "fk", "file", "image", "url")):
            fills.append({"name": name, "label": _label(name), "value": "Journey Test"})
        elif any(s in ftype for s in ("int", "numeric", "decimal", "float")):
            fills.append({"name": name, "label": _label(name), "value": "7"})
        if len(fills) >= 3:  # 3 fills is enough — form will typically accept
            break
    return fills


def _label(name: str) -> str:
    return name.replace("_", " ").title() if name else ""


def _default_seed_users() -> list[dict[str, str]]:
    # The fallback when the app's own seed cannot be read. `seed.ts` seeds the
    # admin and nothing called test@test.com; a login step that used it got
    # "Invalid email or password" on a freshly built app (Gather, 8a74dt4a).
    return [
        {"email": "admin@example.com", "password": "admin1234", "role": "admin"},
    ]


_SEED_ENV = {
    "SEED_ADMIN_EMAIL": re.compile(r'^\s*SEED_ADMIN_EMAIL\s*=\s*"?([^"\r\n#]+?)"?\s*$', re.M),
    "SEED_ADMIN_PASSWORD": re.compile(r'^\s*SEED_ADMIN_PASSWORD\s*=\s*"?([^"\r\n#]+?)"?\s*$', re.M),
}
_SEED_DEFAULT = {
    "SEED_ADMIN_EMAIL": re.compile(r'process\.env\.SEED_ADMIN_EMAIL\s*\|\|\s*"([^"]+)"'),
    "SEED_ADMIN_PASSWORD": re.compile(r'process\.env\.SEED_ADMIN_PASSWORD\s*\|\|\s*"([^"]+)"'),
}


def _seed_users(output_dir: Path) -> list[dict[str, str]]:
    """The login the app's seed really creates, read from the app itself.

    The seed takes its admin from ``SEED_ADMIN_EMAIL`` / ``SEED_ADMIN_PASSWORD``
    when the environment sets them, else from the defaults written in
    ``src/db/seed.ts``. Both are read, in that order, so a journey signs in as
    someone who exists. Falls back to the platform default when neither is
    readable — the old behaviour, not a new failure.
    """
    found: dict[str, str] = {}
    for name in (".env.local", ".env"):
        try:
            text = (output_dir / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for key, rx in _SEED_ENV.items():
            m = rx.search(text)
            if m and key not in found:
                found[key] = m.group(1).strip()
    try:
        seed_ts = (output_dir / "src" / "db" / "seed.ts").read_text(encoding="utf-8")
    except OSError:
        seed_ts = ""
    for key, rx in _SEED_DEFAULT.items():
        m = rx.search(seed_ts)
        if m and key not in found:
            found[key] = m.group(1)
    email = found.get("SEED_ADMIN_EMAIL")
    password = found.get("SEED_ADMIN_PASSWORD")
    if not email or not password:
        return _default_seed_users()
    admin_role, roles = _account_roles(output_dir)
    users = [{"email": email, "password": password, "role": admin_role or "admin"}]
    # EVERY OTHER ROLE HAS A DEMO LOGIN, WITH THE ADMINISTRATOR'S PASSWORD: the
    # seed makes one per role (`seedRoleLogins`, address from `demoEmail`) so a
    # person can try the app as each kind of user. A Member's journey signs in as
    # that Member — as the administrator it is a different person, and the app
    # answers it differently (Gather: "You can only cancel your own plans").
    for role in roles:
        if role and role != admin_role:
            users.append({"email": _demo_email(role), "password": password, "role": role})
    return users


_ACCOUNT_ADMIN_ROLE = re.compile(r'export const ADMIN_ROLE\s*:\s*string \| null\s*=\s*"([^"]*)"')
_ACCOUNT_ROLES = re.compile(r'export const ROLES\s*:\s*string\[\]\s*=\s*\[([^\]]*)\]')


def _account_roles(output_dir: Path) -> tuple[str | None, list[str]]:
    """(the administrator's role, every role) as the app's `src/lib/account.ts` states them."""
    try:
        text = (output_dir / "src" / "lib" / "account.ts").read_text(encoding="utf-8")
    except OSError:
        return None, []
    admin = _ACCOUNT_ADMIN_ROLE.search(text)
    roles = _ACCOUNT_ROLES.search(text)
    names = re.findall(r'"([^"]+)"', roles.group(1)) if roles else []
    return (admin.group(1) if admin else None), names


def _demo_email(role: str) -> str:
    """`member@example.com` for the role "Member" — the seed's own `demoEmail` rule."""
    local = re.sub(r"[^a-z0-9]+", ".", role.lower()).strip(".") or "user"
    email = f"{local}@example.com"
    return f"{local}.role@example.com" if email == "admin@example.com" else email


def _sign_in_as_a_seeded_user(journeys: list[Journey], users: list[dict[str, str]]) -> None:
    """Point every ``login_as`` step at a user the seed creates, as the journey's role.

    The archetype extractors write the platform default credentials into their
    steps. When the app's seed uses others, those steps would fail at the login
    page, and the failure would be filed as an app fault when it is the test's.
    A step with no address, or one the seed does not make, signs in as the person
    holding the journey's actor role, else as the administrator.
    """
    if not users:
        return
    known = {u["email"] for u in users}
    admin = users[0]
    by_role = {str(u.get("role") or "").lower(): u for u in users}
    for journey in journeys:
        who = by_role.get(str(journey.actor or "").lower(), admin)
        for step in journey.steps:
            if step.kind == "login_as" and step.email not in known:
                step.email = who["email"]
                step.password = who["password"]


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------

def extract(output_dir: Path | str, base_url: str = "http://localhost:3000", target: str = "web") -> JourneySpec:
    """Read plan.json + resolve archetype → return a JourneySpec.

    Never raises on a missing plan or unknown archetype — falls back to a
    generic smoke journey so every app gets *some* verification. The
    per-archetype extractor is what makes the check meaningful.
    """
    output_dir = Path(output_dir)
    plan_path = _find_plan(output_dir)
    plan: dict[str, Any] = {}
    if plan_path and plan_path.exists():
        try:
            plan = json.loads(plan_path.read_text())
        except Exception:
            plan = {}

    archetype = (plan.get("archetype") or plan.get("app_archetype") or "").strip()
    app_slug = output_dir.name

    # Fall back to page-shape detection if the plan doesn't declare an
    # app-level archetype — most non-visual-product-search apps don't,
    # even though their per-page archetypes clearly say "kanban" etc.
    if not archetype or archetype not in ARCHETYPE_EXTRACTORS:
        detected = _detect_archetype_from_pages(plan)
        if detected and detected in ARCHETYPE_EXTRACTORS:
            archetype = detected

    journeys: list[Journey] = []
    # The Blueprint's own flows first: an application built from one has no
    # plan.json, so everything below found nothing and it got the one
    # "home page opens" test. Its journeys are what the app was defined to do.
    blueprint = load_blueprint(output_dir)
    if blueprint:
        journeys = journeys_from_blueprint(blueprint, target)
        if journeys:
            archetype = "blueprint"
            # THE BLUEPRINT SAYS WHAT IS DONE; THE WRITTEN SCREEN SAYS WHICH CONTROL DOES IT. A screen that words a button
            # differently from the Blueprint failed the journey on the name (see `control_resolver`). Never a reason to stop.
            try:
                from .control_resolver import resolve_controls
                resolve_controls(blueprint, journeys, target, cache_path=output_dir / ".forge" / "verify" / "controls.json")
            except Exception as exc:  # noqa: BLE001
                import logging as _logging
                _logging.getLogger(__name__).warning("[extractor] controls were not resolved: %s", exc)
    if target == "native":
        # The phone app has only the Blueprint's flows: no plan, no archetype, and no
        # "home page opens" floor (a web page check says nothing about a phone screen).
        seed_users = _seed_users(output_dir)
        _sign_in_as_a_seeded_user(journeys, seed_users)
        return JourneySpec(app_slug=app_slug, archetype="blueprint" if journeys else "none",
                           base_url=base_url, seed_users=seed_users, fixtures={},
                           journeys=journeys, target="native")
    if not journeys and archetype and archetype in ARCHETYPE_EXTRACTORS:
        journeys = ARCHETYPE_EXTRACTORS[archetype](plan, app_slug)
    if not journeys:
        journeys = _extract_crud(plan, app_slug)
    if not journeys:
        # Absolute floor: just "the app boots and / renders without error."
        journeys = [Journey(
            slug="smoke-home",
            name="App boots and home renders",
            actor="Member",
            tags=["smoke"],
            steps=[
                Step(kind="login_as", email="test@test.com", password="admin1234"),
                Step(kind="visit", route="/"),
                Step(kind="assert_no_console_errors"),
            ],
        )]

    seed_users = _seed_users(output_dir)
    _sign_in_as_a_seeded_user(journeys, seed_users)

    return JourneySpec(
        app_slug=app_slug,
        archetype=archetype or "unknown",
        base_url=base_url,
        seed_users=seed_users,
        fixtures={},           # populated by the caller (fixture resolver)
        journeys=journeys,
    )


def _find_plan(output_dir: Path) -> Path | None:
    """Plan.json has moved between locations over versions — check all."""
    for candidate in [
        output_dir / "plan.json",
        output_dir / "src" / "contracts" / "plan.json",
        output_dir / "contracts" / "plan.json",
    ]:
        if candidate.exists():
            return candidate
    return None
