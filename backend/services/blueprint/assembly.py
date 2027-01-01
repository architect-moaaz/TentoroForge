"""Assemble a runnable app around what the projections already wrote.

The projections put the *application* on disk — schema modules, page schemas,
workflow definitions, the route graph, tokens, seed rows. None of that runs on
its own. Assembly adds the parts that are the same in every generated app: the
Next.js scaffold, and the engine packages vendored so ``npm install`` resolves
without a registry.

This deliberately reuses ``app_emitter``'s copy and vendoring and deliberately
does **not** reuse its repair cascade. That cascade — thirteen steps — exists
because the old chain's LLM output needed fixing before it would run:

    reconcile_db_schema_barrel     stale singular shadow schema files
    reconcile_user_fk_types        FK columns that could not hold a session id
    complete_light_theme           undefined --border falling back to currentColor
    ensure_nav_flow                a route graph reconstructed from the schemas
    normalize_component_aliases    "hallucinated component types"
    ensure_crud_pages              an "Add X" button that 404s
    reconcile_singleton_pages      pages navigated to but never emitted
    fix_schema_versions            schemaVersion the renderer did not accept
    _regenerate_route_registry     a registry rebuilt by scanning disk

Every one of those is a defect the Blueprint path cannot produce. The data
projection writes a single authoritative barrel; foreign keys come from declared
relationships with the entity's real key type; tokens come from ``designSystem``;
nav-flow is projected from ``navigation`` rather than inferred; components are
validated against the real registry before anything is written; pages come from
page contracts. Running the repairs anyway would not be harmless — the alias
step rewrites ``TableSortable`` to ``Table``, and ``TableSortable`` is a
registered component the planner emits on purpose.

What is kept is what is boilerplate rather than repair: the scaffold itself, the
vendored engines, a drizzle config in the format drizzle-kit actually accepts,
and a per-app auth secret.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Repairs from ``app_emitter`` that the Blueprint path makes unnecessary, and
#: the projection that makes each one so. Stated rather than merely omitted, so
#: dropping one is an argument someone can check.
SUPERSEDED_REPAIRS: dict[str, str] = {
    "reconcile_db_schema_barrel": "project_data_layer writes one barrel",
    "reconcile_user_fk_types": "FKs derive from declared relationships",
    "complete_light_theme": "project_design_tokens writes tokens.css",
    "ensure_nav_flow": "project_nav_flow writes it from navigation",
    "normalize_component_aliases": "templates validate against the real registry",
    "ensure_crud_pages": "pages come from page contracts; a gap is a Blueprint defect",
    "reconcile_singleton_pages": "same — synthesising a page hides the gap",
    "fix_schema_versions": "the planner emits the version the engine declares",
    "_regenerate_route_registry": "the frontend projection emits registry.ts",
}

#: Written by the projections; assembly must never overwrite them.
PROJECTED_PATHS: tuple[str, ...] = (
    "src/schemas", "src/contracts", "src/db/schema", "src/db/seed.json",
    "src/lib/workflows/definitions", "src/app/tokens.css",
    # WHO MAY RUN EACH WORKFLOW (`projection.project_launch_roles`). Assembly's
    # runtime injector clears `src/lib/workflows` of everything not listed here
    # and then writes an EMPTY roles file where none exists. Left off this list,
    # every build lost the real file, and the execute route let any signed-in
    # person run any workflow: a driver could approve their own account.
    "src/lib/workflows/launch-roles.ts",
    # The scaffold ships a middleware that gates everything; the projection
    # writes one from what each page declares. Assembly runs after projection,
    # so leaving this off the list silently restored the hardcoded gate and an
    # app with public pages had them quietly closed again.
    "src/middleware.ts",
    # `/` is owned by the scaffold's `(dashboard)/page.tsx`, inside the group
    # that carries the shell. `project_root_route` overwrites that file with a
    # redirect when no page claims `/`, and deletes any `src/app/page.tsx` an
    # older build left beside it — a root page outside the group resolves to
    # `/` too and renders without the sidebar.
    "src/app/(dashboard)/page.tsx",
    "src/lib/sensitive-columns.ts", "src/lib/searchable-columns.ts",
    "src/lib/embedding-columns.ts",
    # Every name each entity goes by (`projection.entity_alias_map`).
    "src/lib/entity-aliases.ts",
    # What each foreign key is shown as (`projection.fk_label_map`).
    "src/lib/fk-labels.json",
    # Who signs in (`account_model.project_account`).
    "src/lib/account.ts", "src/lib/account-table.ts",
    # The interface's languages (`languages.project_languages`).
    "src/lib/languages.ts",
    # Who may do what (`permission_matrix.project_permissions`): the matrix
    # App settings -> Permissions edits, read by the routes, the engine and the SDK.
    "src/lib/permissions.ts",
    "src/lib/append-only-entities.ts",
    # The owner's OWN records, loaded from a spreadsheet
    # (`services.smith.data_import`). Nothing in any scaffold layer writes
    # here, so this is not resolving a conflict — it is saying whose the
    # directory is, so that the day a copier decides it owns `src/db` it does
    # not take a business's customer list with it.
    "src/db/imports",
)

#: Files inside a projected directory that the *scaffold* still owns.
#:
#: `src/db/schema` holds two kinds of table. The projection writes one file per
#: business entity, and the scaffold ships the platform's own — the user table
#: auth.ts and the signup route import. Marking the directory projection-owned
#: is right for the first kind and deletes the second: the build failed on
#: `Can't resolve '@/db/schema/user'` because nothing ever wrote it and
#: assembly was told to keep its hands off the directory that would have.
#:
#: Directory-level ownership cannot express "these 28 files are generated and
#: this one is not", so the exception is stated by name.
SCAFFOLD_OWNED: tuple[str, ...] = ()

#: Scaffold files that are a DEFAULT for something a projection writes: copied
#: only when the projection did not write one.
#:
#: A third category, and it needs to be. `PROJECTED_PATHS` says "never touch",
#: which leaves nothing when the projection is skipped; `SCAFFOLD_OWNED` says
#: "always copy", and since assembly runs AFTER projection that would overwrite
#: the application's own palette with the neutral one every time.
#:
#: `globals.css` imports `./tokens.css` unconditionally, so a scaffold without
#: it does not build — and one page failing to plan was enough to skip the
#: projection and produce `Module not found: Can't resolve './tokens.css'` for
#: the whole application. The ordering fix stopped that particular trigger.
#: This stops the class: a template that imports a file it does not contain is
#: broken on its own terms, and a crash, a timeout, a partial run or an export
#: taken mid-build all reach the same place.
#:
#: The floor is a plain-looking application, not an unbuildable one.
SCAFFOLD_DEFAULTS: tuple[str, ...] = (
    "src/app/tokens.css",
    # THE APPLICATION'S SEAMS (`runtime_injector.APP_HOOK_FILES`): the engine and
    # the routes call them, the application writes them. The template's
    # default fills a hole and is never copied over the app's own.
    "src/lib/app-hooks/messages.ts", "src/lib/app-hooks/access.ts",
    "src/lib/app-hooks/email.ts", "src/lib/app-hooks/ai.ts", "src/lib/app-hooks/shell.ts",
    # The account files, when the projection did not run; and the sign-in
    # pages, which an `auth` page's code replaces — the template only fills
    # the hole, never overwrites the designed page (`app_sdk._AUTH_FLOORS`).
    "src/lib/account.ts", "src/lib/account-table.ts",
    # Where a person lands once signed in; the SDK's sign-in imports it.
    "src/lib/landing.ts",
    # Who is calling — a person or a platform key: the server SDK and the data
    # routes import it (`sync_app.API_KEY_FILES` keeps it current), and its
    # table is declared so the schema push keeps the keys.
    "src/lib/api-keys.ts", "src/db/schema/_forge_api_keys.ts",
    # A role's sign-in rules (the password rules read them) and the QR code
    # the SDK draws an authenticator's address as (2026-12-08).
    "src/lib/sign-in-rules.ts", "src/lib/qr.ts",
    # The interface's languages (`languages.project_languages`).
    "src/lib/languages.ts",
    "src/app/login/page.tsx", "src/app/signup/page.tsx",
    # The coded root page the catch-all imports (`app_sdk.ROOT_DIR`). The
    # projection writes it when `/` has code and the stub otherwise; this is
    # the stub for a tree the projection never reached.
    "src/app/_root/page.tsx",
    # The public frame's menu (`project_public_nav`); the frame imports it.
    "src/contracts/public-nav.ts",
    # The owner's mark, for the pages with no shell around them. `BrandMark.tsx`
    # imports it and the sign-in screen and every error page render that, so a
    # tree without this module does not compile — the same trap `tokens.css`
    # above was added for. `project_brand_logo` writes it on every build, with a
    # `null` body when no logo was given; this stands in when that projection
    # did not run at all.
    "src/contracts/brand.ts",
    # What the sign-in screen is composed as and what it says, for the same
    # reason and on the same terms: `login/page.tsx` and `signup/page.tsx`
    # import it, so a tree without it does not compile.
    # `project_shell_identity` writes it on every build; every field empty is
    # what an application that stated nothing keeps.
    "src/contracts/auth-identity.ts",
    # The owner's email design, which the workflow engine's `send_email`
    # imports: `project_emails` writes it on every build, `null` when nothing
    # is designed; this stands in when that projection did not run.
    "src/contracts/email-design.ts",
    # The drawn shell's wrapper (`services.drawn.project`): the layout imports
    # it, and the template's says `DRAWN_SHELL = false`. Overwritten at
    # assembly, a design's own sidebar and top bar never showed (d6drawn).
    "src/components/DrawnShell.tsx",
    # THE KIT PARTS A SCREEN IS BUILT FROM (2026-10-07): a page that imports
    # one must find it, in an application built before it existed. Their
    # packages arrive when a page first imports them (`ui_engineer.SDK_PACKAGES`).
    "src/components/ui/sheet.tsx", "src/components/ui/popover.tsx",
    "src/components/ui/dropdown-menu.tsx", "src/components/ui/tooltip.tsx",
    "src/components/ui/switch.tsx", "src/components/ui/scroll-area.tsx",
    "src/components/ui/calendar.tsx", "src/components/ui/command.tsx",
    # THE PLATFORM'S USERS TABLE IS A DEFAULT THE BLUEPRINT MAY EXTEND. The
    # projection emits `user.ts` for a Blueprint entity that maps to `users`
    # — the platform's columns as the platform declares them, then whatever
    # the Blueprint adds (`role`, `homePropertyId`). Listed as scaffold-OWNED,
    # this file was copied over that projection on every assembly, so an
    # application with eight approval roles shipped a users table with no
    # role column and every queue read as empty. A default fills the hole
    # when no entity claimed the table; it never replaces one that did.
    "src/db/schema/user.ts",
)

DRIZZLE_CONFIG = '''import { defineConfig } from "drizzle-kit";

export default defineConfig({
  schema: "./src/db/schema",
  out: "./drizzle",
  dialect: "postgresql",
  dbCredentials: { url: process.env.DATABASE_URL! },
  // The seed's own bookkeeping tables are created with raw SQL, outside the
  // schema; seen by push each turned every new table into a "created or
  // renamed from …?" prompt that no-one could answer (0l133sp2; the import log
  // after a data import, kkb5mzo3 2026-11-03).
  tablesFilter: ["!_forge_seed_meta", "!_forge_import_log"],
});
'''


#: Directories inside a template that are never part of a generated
#: application: build output, dependencies, and the scaffold's OWN tests.
#:
#: `__tests__` IS THE SCAFFOLD TESTING ITSELF, NOT THE APP TESTING ITSELF.
#: `src/hooks/__tests__/useAgentChat.test.tsx` was copied into every generated
#: app, and `tsconfig.json` excludes only `node_modules` — so `next build`
#: type-checked a file importing `vitest` and `@testing-library/react`, which
#: the standalone `package.json.tmpl` does not declare and never should. A
#: generated app gets its test suite from `services.test_suite_emitter`, which
#: writes `src/__tests__/generated/` AND injects the `vitest` devDependency
#: alongside it. That is the path by which an application comes to have tests;
#: the scaffold's own are for the scaffold.
_SKIP_DIRS = frozenset({"node_modules", ".next", "dist", ".git", "drizzle",
                        "__tests__"})


def skipped_by_scaffold(path: str | Path) -> bool:
    """True when nothing at `path` is copied into a generated application.

    Public because two callers outside this module have to agree with it: a
    test that reads the floor to work out which packages a generated app
    imports must skip exactly what the copy skips, or it reports a dependency
    the application never has. A second copy of the rule is a second copy that
    drifts.
    """
    return any(part in _SKIP_DIRS for part in Path(path).parts)


def fill_scaffold_defaults(app_root: str | Path) -> list[str]:
    """Copy each ``SCAFFOLD_DEFAULTS`` file the tree lacks, from the scaffold
    layers. What a refreshed SDK imports has to exist: ``client.tsx`` gained
    ``./auth``, which reads ``@/lib/account``, and an application built before
    the account model had no such file — its next editor check refreshed the
    SDK and left it unable to build. A default only fills a hole; a file the
    projection wrote, or the person's, is never touched."""
    out = Path(app_root)
    written: list[str] = []
    for layer in _template_dirs():
        if not layer.is_dir():
            continue
        for rel in SCAFFOLD_DEFAULTS:
            src = layer / rel
            dst = out / rel
            if src.is_file() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                written.append(rel)
    return written


def _template_dirs() -> list[Path]:
    """The scaffold layers, base first.

    The scaffold is two templates, not one. ``app-foundation`` is the base —
    the runtime the generated app is built on: ``src/lib/schema-page.tsx``
    (which the catch-all route imports), the data-engine bridge, the library
    registry, the UI components, the API routes. ``standalone-app`` is a
    seventeen-file overlay that adapts it into a standalone Next app.

    ``app_emitter`` copies only the overlay, which is why the catch-all route
    could not resolve ``@/lib/schema-page``: the file it imports lives in the
    layer underneath. Layering base-then-overlay is what actually produces a
    compiling app.
    """
    from services.app_emitter import _TEMPLATE_DIR

    return [_TEMPLATE_DIR.parent / "app-foundation", _TEMPLATE_DIR]


#: Scaffold files a template used to ship and no longer does; deleted from an
#: application on every assembly so the old copy cannot shadow the new shape.
RETIRED_SCAFFOLD_FILES: tuple[str, ...] = (
    "src/app/page.tsx",
    # The catch-all became OPTIONAL (`[[...slug]]`) so it serves "/" as well.
    # Next refuses a segment that is both required and optional at one level,
    # so an application assembled before that change must lose the old copy or
    # it will not build at all.
    "src/app/[...slug]/page.tsx",
    # A ROUTE GROUP IS NOT A PATH SEGMENT. `(dashboard)` contributes nothing to
    # the URL, so the scaffold's landing page inside it IS "/" — and with an
    # optional catch-all also serving "/", Next refuses to start:
    #
    #   You cannot define a route with the same specificity as a optional
    #   catch-all route ("/" and "/[[...slug]]")
    #
    # Measured on a generated master-data app: every node completed, the
    # projection was correct, and the dev server would not boot. The list
    # above retired `src/app/page.tsx` and stopped there, because that is
    # where a landing page usually sits; this template keeps its own one
    # directory deeper, inside the group.
    "src/app/(dashboard)/page.tsx",
)


def copy_scaffold(app_root: str | Path, *, project_short_id: str) -> list[str]:
    """Copy the scaffold layers in order, interpolating ``.tmpl`` files.

    Never touches anything under :data:`PROJECTED_PATHS` — those are the
    application, and the scaffold is only the shell it runs in. Later layers
    overwrite earlier ones, which is the point: the overlay wins.
    """
    from services.app_emitter import _interpolate, _TMPL_SUFFIX

    out = Path(app_root)
    out.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    for layer in _template_dirs():
        if not layer.is_dir():
            continue
        for src in layer.rglob("*"):
            if src.is_dir() or skipped_by_scaffold(src):
                continue
            rel = src.relative_to(layer)
            dst_rel = rel.with_suffix("") if rel.suffix == _TMPL_SUFFIX else rel
            # POSIX SPELLING, ALWAYS: the lists name paths with `/`. `str(Path)` is `src\middleware.ts` on
            # Windows, which matched none of them — the scaffold overwrote every projected file
            # (the middleware, the tokens, the schemas) and the app ran without what the Blueprint said.
            rel_s = dst_rel.as_posix()
            if (any(rel_s.startswith(p) for p in PROJECTED_PATHS)
                    and rel_s not in SCAFFOLD_OWNED
                    and rel_s not in SCAFFOLD_DEFAULTS):
                continue
            dst = out / dst_rel
            # A default only fills a hole. The projection ran first and its
            # output is the application's; this is what stands in when it did
            # not run at all.
            if rel_s in SCAFFOLD_DEFAULTS and dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if rel.suffix == _TMPL_SUFFIX:
                dst.write_text(_interpolate(src.read_text(encoding="utf-8"),
                                            project_short_id=project_short_id),
                              encoding="utf-8")
            else:
                shutil.copyfile(src, dst)
            written.append(rel_s)
    # WHAT THE SCAFFOLD NO LONGER SHIPS IS REMOVED. Copying only adds, so a
    # file a template retired stayed in every application built before: the
    # root page that redirected to a hard-coded /home sat beside the group's
    # index at "/", two pages at one path, until deleted here.
    for rel in RETIRED_SCAFFOLD_FILES:
        if rel in written:
            continue
        stale = out / rel
        if stale.is_file():
            stale.unlink()
    return written


#: Scaffold files carrying `{{…}}` placeholders. These are plain `.tsx`, not
#: `.tmpl`, so the copy step never touched them — and an unsubstituted
#: `{{app_name}}` is not inert text, it is a JSX expression that throws
#: `ReferenceError: app_name is not defined` the moment the page renders. The
#: error pages were the worst place for it: the app crashed while trying to
#: tell the user something had crashed.
EDGE_PAGES: tuple[str, ...] = (
    "src/app/not-found.tsx",
    "src/app/error.tsx",
    "src/app/forbidden.tsx",
    "src/app/loading.tsx",
    "src/app/maintenance.tsx",
    "src/components/EdgePageFrame.tsx",
)

#: Scaffold files carrying placeholders that are NOT `{{…}}`. `layout.tsx`
#: holds `__APP_LOCALE__` / `__APP_DIR__` — §11's interface language reaching
#: the document. Same failure as EDGE_PAGES and the same cause: a plain `.tsx`
#: the `.tmpl` copy step never reads. It is listed separately only because the
#: token spelling differs; the substitution pass below is one pass, not two.
PLACEHOLDER_PAGES: tuple[str, ...] = EDGE_PAGES + ("src/app/layout.tsx",)


def _landing_route(doc: dict) -> str:
    """Where "back to the app" should point.

    The same answer the root redirect gives — one function, because the 403
    page's "Return to the app" and `/` are two doors to the same place, and
    when this had its own copy the two read different keys of the navigation.
    """
    from services.blueprint.projection import landing_route

    return landing_route(doc)


def interpolate_edge_pages(app_root: str | Path, doc: dict) -> list[str]:
    """Substitute the scaffold's placeholders from the Blueprint.

    Runs on THIS path — the Blueprint pipeline assembles through
    `copy_scaffold`, never through `app_emitter.emit_standalone_app`, and
    `inject_runtime`'s callers are all in the legacy router. Anything a
    scaffold `.tsx` leaves unsubstituted ships literally.
    """
    from services.runtime_injector import _RTL_LANGUAGES  # one RTL list

    application = doc.get("application") or {}
    app_name = application.get("name") or "the app"
    initial = next((c for c in app_name if c.isalnum()), "A").upper()

    tag = str((doc.get("product") or {}).get("locale") or "").strip() or "en"
    base = tag.replace("_", "-").split("-")[0].lower()

    # WHERE "RETURN TO" GOES IS WHO IS ASKING. nav-flow carries the per-role
    # landing map (`initialFor`, written by `project_nav_flow` from the
    # Blueprint's `navigation.initialRoute`) and the signed-in front door
    # (`entries.authenticated`); the 403 page inlines the map and falls back
    # to the door. One route for everyone sent an administrator "back" to the
    # doctor's page and so straight back to the 403 (nlwtcyz5). The map is
    # read through the emitter's reader — the same one the root redirect
    # uses — so there is one per-role map, not two. Before nav-flow exists
    # (the scaffold is laid down at second zero and filled again on
    # assembly) the map is empty and the door is derived from the pages.
    from services.app_emitter import landing_for, landing_map_literal

    nav_flow: dict = {}
    nav_path = Path(app_root) / "src" / "contracts" / "nav-flow.json"
    if nav_path.is_file():
        try:
            loaded = json.loads(nav_path.read_text("utf-8"))
            nav_flow = loaded if isinstance(loaded, dict) else {}
        except Exception:  # noqa: BLE001
            nav_flow = {}
    # THE DECLARED LANDING COMES FIRST. `navigation.initialRoute.default` is
    # what the navigation agent writes and what "open on Master Data" changes;
    # the root redirect reads it, so the 403 page's fallback reads it too, or
    # the two doors part ways the moment the landing is changed. The signed-in
    # front door from nav-flow stands in when the Blueprint declares none.
    from services.blueprint.projection import declared_landing

    entries = nav_flow.get("entries") if isinstance(nav_flow.get("entries"), dict) else {}
    door = entries.get("authenticated")
    if declared_landing(doc):
        home_route = declared_landing(doc)
    elif isinstance(door, str) and door.startswith("/") and "[" not in door:
        home_route = door
    else:
        home_route = _landing_route(doc)

    values = {
        "{{app_name}}": app_name,
        "{{app_initial}}": initial,
        "{{home_route}}": home_route,
        "{{landing_for}}": landing_map_literal(landing_for(nav_flow)),
        "__APP_LOCALE__": tag,
        "__APP_DIR__": "rtl" if base in _RTL_LANGUAGES else "ltr",
    }
    # THE COLOUR THE BROWSER CHROME TAKES on a phone: the design's primary,
    # the same the manifest declares (`project_pwa`).
    try:
        from services.blueprint.projection import mobile_policy
        values["__THEME_COLOR__"] = mobile_policy(doc)["themeColor"]
    except Exception:  # noqa: BLE001 — no palette to read: a neutral dark
        values["__THEME_COLOR__"] = "#0f172a"

    out = Path(app_root)
    touched: list[str] = []
    for rel in PLACEHOLDER_PAGES:
        path = out / rel
        if not path.is_file():
            continue
        text = original = path.read_text("utf-8")
        for token, value in values.items():
            text = text.replace(token, value)
        if text != original:
            path.write_text(text, "utf-8")
            touched.append(rel)
    return touched


def relay_edge_pages(app_root: str | Path, doc: dict) -> list[str]:
    """Lay the edge pages down from the scaffold again and fill them from the
    Blueprint as it is now.

    The fill consumes the placeholders: once `{{home_route}}` has become
    "/nurse-registration" there is nothing left in the file for a later fill
    to find, so `interpolate_edge_pages` on a built app is a no-op however the
    navigation has changed since. A build never notices, because it copies the
    scaffold fresh every time; a change after the build does not copy the
    scaffold, and its 403 page kept returning people to whatever the landing
    was the day the app was built. This copies only :data:`EDGE_PAGES` — the
    files that carry a `{{home_route}}` — in scaffold order, later layer over
    earlier, and fills them; the rest of the scaffold is left as it stands.

    Returns the pages laid down, whether or not the fill changed them: a page
    re-laid from the scaffold is a page that was written.
    """
    out = Path(app_root)
    laid: list[str] = []
    for layer in _template_dirs():
        for rel in EDGE_PAGES:
            src = layer / rel
            if not src.is_file():
                continue
            dst = out / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            if rel not in laid:
                laid.append(rel)
    interpolate_edge_pages(out, doc)
    return laid


#: The auth scaffold files whose `ACCOUNT_TYPES` default the signup derivation
#: overwrites. Each ships with an empty array so a single-account app (and the
#: legacy pipeline, which never runs this step) builds unchanged; the Blueprint
#: path replaces the line in place when the app authored an account-type choice.
_SIGNUP_PAGE = "src/app/signup/page.tsx"
_SIGNUP_ROUTE = "src/app/api/auth/signup/route.ts"


def interpolate_signup_account_types(app_root: str | Path, doc: dict) -> list[str]:
    """Bake the signup page's account-type choices from the Blueprint.

    The scaffold signup form is name/email/password. When the Blueprint models
    a self-service account-type choice (crew member vs vessel owner), the app it
    describes is not that form — a new user picks which kind of account they are
    opening, and the app stores it. :func:`derive_signup_account_types` reads
    that choice off the Blueprint (the account entity's enum + the designed
    signup layout); here we write it into the two files that render and accept
    it. When there is no such choice the default empty array stands and signup
    is unchanged.
    """
    from services.blueprint.signup_actors import derive_signup_account_types

    options = derive_signup_account_types(doc, cache_dir=app_root)
    if not options:
        return []

    out = Path(app_root)
    touched: list[str] = []

    # The page renders label + description; the route only validates values, and
    # TS excess-property checks reject the richer object against `{value}[]`.
    page_literal = json.dumps(options, ensure_ascii=False)
    route_literal = json.dumps([{"value": o["value"]} for o in options], ensure_ascii=False)

    for rel, needle, literal in (
        (_SIGNUP_PAGE, "const ACCOUNT_TYPES: AccountType[] = [];",
         f"const ACCOUNT_TYPES: AccountType[] = {page_literal};"),
        (_SIGNUP_ROUTE, "const ACCOUNT_TYPES: { value: string }[] = [];",
         f"const ACCOUNT_TYPES: {{ value: string }}[] = {route_literal};"),
    ):
        path = out / rel
        if not path.is_file():
            continue
        text = path.read_text("utf-8")
        if needle not in text:
            continue
        path.write_text(text.replace(needle, literal, 1), "utf-8")
        touched.append(rel)
    return touched


def inject_runtime_layer(app_root: str | Path, doc: dict) -> dict[str, Any]:
    """Install the embedded runtime — workflows, rules, FEEL-lite, data engine.

    A third scaffold layer, and the one that makes the app *execute* rather
    than merely render: ``templates/runtime/`` copies into ``src/lib/`` and
    brings the workflow executor, the rules engine and the API routes that
    drive them. Without it the catch-all route cannot even resolve
    ``@/lib/error_reporter`` and every page 500s.

    This is installation, not repair — it ships fixed files the generated app
    imports — so unlike the repair cascade it belongs on the Blueprint path.
    """
    from services.runtime_injector import inject_runtime

    application = doc.get("application") or {}
    return inject_runtime(
        str(app_root),
        # The projections own these; the injector must install the engine
        # around them rather than over them.
        preserve=PROJECTED_PATHS,
        app_name=application.get("name"),
        domain=application.get("domain"),
        project_id=application.get("id"),
    )


#: Packages the vendored engine dist imports that are NOT npm packages — they
#: ship as loose TypeScript under ``src/lib/`` and are resolved by a webpack
#: alias in ``next.config.js``. ``_rewrite_vendored_deps`` drops them from the
#: dependency graph on purpose, and nothing then copied them, so every render
#: died on ``Can't resolve '@tentoroforge/feel-lite'``. Source -> destination,
#: relative to the workspace root and the app root respectively.
LOOSE_LIBS: dict[str, str] = {
    "frontend/src/lib/feel-lite": "src/lib/feel-lite",
}


def copy_loose_libs(app_root: str | Path) -> list[str]:
    """Copy the aliased non-npm libraries the engine dist imports."""
    workspace = Path(__file__).resolve().parents[3]
    out = Path(app_root)
    copied: list[str] = []
    for src_rel, dst_rel in LOOSE_LIBS.items():
        src = workspace / src_rel
        if not src.is_dir():
            continue
        dst = out / dst_rel
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        copied.append(dst_rel)
    return copied


def vendor_engines(app_root: str | Path) -> list[str]:
    """Vendor the engine stack: rebuild stale dist, copy package.json + dist."""
    from services.app_emitter import _vendor_engine_packages

    out = Path(app_root)
    _vendor_engine_packages(out)
    copy_loose_libs(out)
    vendor = out / "vendor"
    return sorted(str(p.relative_to(out)) for p in vendor.glob("*/*")) \
        if vendor.exists() else []


def database_name(project_short_id: str) -> str:
    """The database this project owns, and no other project's.

    ONE NAME FOR EVERY APPLICATION IS THE BUG THIS REPLACES. A constant
    `postgres://…/app` was written into every generated `.env.local`, so every
    application that read that file — `npm run dev`, drizzle-kit, the verify
    compose file, a deploy — opened the SAME database. A real run found a
    Figma-specification app reading an expense tracker's `users` table: the
    column its schema expected did not exist, `authorize()` threw, and the
    login page reported "Invalid email or password". A wrong database wearing
    a wrong-password mask.

    `run.sh` already derived a per-project name and said why it refused to
    trust the file::

        # Deliberately not read back from .env.local: assembly writes `/app`
        # there for every application, which is the value that put two apps in
        # one database.

    That is a workaround living in one of the several things that start an
    app, and it only protects the one. The name belongs where the file is
    written, so every reader of the file gets it. THE STRING MUST MATCH WHAT
    THE SCRIPT COMPUTES — `app_` plus the sanitised directory name — or the
    two paths would disagree and a script-started app would migrate one
    database while `npm run dev` read another.

    Postgres takes neither a leading digit nor a dash, which is what the
    prefix and the substitution are for; a short_id is already eight lowercase
    alphanumerics, so this only bites the uuid-named directories that predate
    short_id paths.
    """
    ident = re.sub(r"[^a-z0-9]", "_", str(project_short_id or "forge").lower())
    return f"app_{ident}"


def default_database_url(project_short_id: str) -> str:
    """The connection string for that database, on the conventional dev port.

    The port is a starting point, not a promise: `run.sh` picks a free one and
    rewrites both env files, because every generated app otherwise hardcodes
    5432 and collides with the second app to start.
    """
    return (f"postgres://postgres:postgres@localhost:5432/"
            f"{database_name(project_short_id)}")


def assemble(doc: dict, app_root: str | Path, *,
             project_short_id: str = "forge",
             database_url: str | None = None) -> dict[str, Any]:
    """Scaffold + vendored engines + the config the toolchain needs."""
    # Derived rather than defaulted: the project's identity is already a
    # parameter of this call, and a module-level constant is how every
    # application came to share one database.
    database_url = database_url or default_database_url(project_short_id)

    out = Path(app_root)
    scaffold = copy_scaffold(out, project_short_id=project_short_id)
    filled = interpolate_scaffold(out, doc)
    edge = [f for f in filled if f.startswith("src/") and "signup" not in f]
    signup_types = [f for f in filled if "signup" in f]
    runtime = inject_runtime_layer(out, doc)
    vendored = vendor_engines(out)
    loose = copy_loose_libs(out)

    (out / "drizzle.config.ts").write_text(DRIZZLE_CONFIG, "utf-8")

    # Next caches compiled output under `.next`, and a running dev server keeps
    # serving it. Re-assembling rewrites scaffold sources underneath that cache,
    # so a fixed file can keep failing exactly as it did before the fix — the
    # placeholder substitution landed on disk and the browser still showed
    # `ReferenceError: app_name is not defined`. Assembly changes the sources it
    # compiles from, so it invalidates the cache it invalidated.
    # BUT NOT THE DIRECTORY A RUNNING DEV SERVER IS SERVING FROM. Removing
    # `.next` whole while `next dev` was up took its manifests away, and the
    # served app answered "Internal Server Error" (`routes-manifest.json`
    # not found) after every rebuild until someone restarted it. The dev
    # server recompiles changed sources by itself; what goes stale is the
    # persistent compiler cache under `.next/cache` and the verification
    # build's own output, and those are what assembly clears.
    for stale in (out / ".next" / "cache", out / VERIFY_DIST_DIR):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)

    # A per-app secret, generated rather than templated — a shared one across
    # every generated app is a real vulnerability, not a nit.
    #
    # Written to `.env` as well as `.env.example`, because auth reads the real
    # file: without it NextAuth answers every route with a 307 to
    # `/api/auth/error?error=Configuration`, which looks like a routing bug and
    # is actually a missing secret. `.env` is only created if absent, so a
    # re-assembly never rotates a secret out from under a running app.
    # THE COMMENT ABOVE WAS THE INTENT; THE CODE ROTATED THE SECRET ANYWAY.
    # Both files were rewritten with fresh secrets on every assembly, so every
    # rebuild signed the user out with `JWT_SESSION_ERROR: decryption
    # operation failed` — a session issued under the old secret. An app keeps
    # its secrets across rebuilds; only an app that has none is given some.
    kept = existing_secrets(out)
    import base64

    from services.push_keys import VAPID_KEYS, generate_vapid
    vapid = {k: kept[k] for k in VAPID_KEYS if kept.get(k)}
    if len(vapid) != len(VAPID_KEYS):
        vapid = generate_vapid()
    env_body = (
        f"DATABASE_URL={database_url}\n"
        f"AUTH_SECRET={kept.get('AUTH_SECRET') or secrets.token_urlsafe(32)}\n"
        f"NEXTAUTH_SECRET={kept.get('NEXTAUTH_SECRET') or secrets.token_urlsafe(32)}\n"
        # THE CLOCK'S OWN KEY. The tick (`/api/cron/tick`) is outside the
        # sign-in gate and authenticates itself with this; the app's
        # self-ping and Vercel's cron both carry it. Kept across rebuilds
        # like the auth secrets, so a running schedule is not locked out.
        f"CRON_SECRET={kept.get('CRON_SECRET') or secrets.token_urlsafe(24)}\n"
        # THE KEY SENSITIVE FIELDS ARE ENCRYPTED WITH, and the push keys. Made
        # once and kept for the life of the app: a new encryption key makes
        # every sealed value unreadable, a new push pair orphans every device.
        # This file is rewritten whole on each assembly, and it carried neither
        # — no Blueprint-built app could encrypt, or sign a push (60v142ju).
        f"SENSITIVE_ENCRYPTION_KEY={kept.get('SENSITIVE_ENCRYPTION_KEY') or base64.b64encode(secrets.token_bytes(32)).decode('ascii')}\n"
        + "".join(f"{k}={kept.get(k) or vapid[k]}\n" for k in VAPID_KEYS)
        # What a rebuild must not wipe: where this app reports its assistant analytics, and the salt behind its people's anonymous codes.
        + "".join(f"{k}={kept[k]}\n" for k in INSIGHTS_KEYS if kept.get(k))
        # No NEXTAUTH_URL: pinning it to :3000 sent every post-login redirect
        # to a port the app is not served on. NextAuth infers the origin from
        # the request, which is correct for any port a preview lands on.
        + "AUTH_TRUST_HOST=true\n"
    )
    # THE VARIABLES A CONNECTED SERVICE READS, BY NAME AND WITH NO VALUE.
    # `.env.example` is the file a developer who exports this application
    # copies, and until now it said nothing about the email the app sends —
    # so the one thing standing between a run and a delivered message was
    # invisible outside the platform. The values come from the platform's
    # credential store (`services.env_writer` writes `.env.local`, a publish
    # writes the deployment's environment); an example file carries names.
    from services.blueprint.projection import connected_services

    for service in connected_services(doc):
        env_body += (
            f"\n# {service['name']} — carries this application's "
            f"`{service['action']}` steps. Set these on the platform under "
            "Settings \u2192 Integrations, or here for a local run.\n"
            + "".join(f"# {key}=\n" for key in service["keys"])
        )
    # AND EVERY OTHER SYSTEM THE APPLICATION DECLARES: a step reaches it with
    # `auth` naming one of these; a webhook from it is checked against one.
    from services.blueprint.projection import declared_services
    seen = {k for s in connected_services(doc) for k in s["keys"]}
    for declared in declared_services(doc):
        keys = [k for k in declared["keys"] if k not in seen]
        if keys:
            env_body += (f"\n# {declared['name'] or declared['slug']} — declared; set on the platform under "
                         "Settings \u2192 Integrations, or here for a local run.\n"
                         + "".join(f"# {key}=\n" for key in keys))
            seen.update(keys)
    (out / ".env.example").write_text(env_body, "utf-8")

    # Next.js gives `.env.local` precedence over `.env`, and the scaffold ships
    # one pointing at a shared development database. Copied verbatim, every
    # generated app would quietly write into the same tables as every other —
    # and the symptom is baffling: the schema is projected correctly, psql
    # confirms the columns exist, and the app still insists they do not,
    # because it is talking to a different database entirely.
    #
    # So the app's own connection is written to the file that actually wins.
    for name in (".env", ".env.local"):
        (out / name).write_text(env_body, "utf-8")

    # Last, after every writer above. A `{{token}}` surviving into a .tsx is a
    # JSX expression, so it compiles, passes both gates, and dies at prerender
    # — the guard reads the finished app and says so. It repairs nothing: a
    # finding here means a substitution pass did not run, and the pass is what
    # needs fixing.
    #
    # It existed already, validated over 8,612 emitted files, and its only
    # caller was the legacy router — so the pipeline that builds today was the
    # one flying blind. The report is written even when clean, so "no findings"
    # and "never ran" stay distinguishable.
    from services.residual_placeholder_guard import (
        apply_residual_placeholder_guard,
    )

    placeholders = apply_residual_placeholder_guard(out)
    # THE SHIPPED-FILE CONTRACT. The guard above reports; this refuses. A
    # token the templates carry and nothing filled is named, file and token,
    # and the assembly does not report success over it.
    refuse_unfilled_scaffold(out)

    return {
        "scaffold": len(scaffold),
        "vendored": vendored,
        "looseLibs": loose,
        "edgePages": edge,
        "signupAccountTypes": signup_types,
        "runtimeFiles": len(runtime.get("copied") or []),
        "runtimeErrors": runtime.get("errors") or [],
        "supersededRepairs": sorted(SUPERSEDED_REPAIRS),
        "residualPlaceholders": placeholders.get("findings") or [],
    }


#: The settings that tell an app where to send its assistant analytics (services/agent_runtime_install.py, templates/runtime/agents/
#: insights-shipper.ts). The salt makes every person's anonymous code: a new salt would split each person's history in two, so it is kept
#: for the life of the app like the auth secrets. The address, the key and the "include message text" choice are the builder's: a rebuild
#: must not wipe them either, or a live app silently stops reporting.
INSIGHTS_KEYS = ("FORGE_INSIGHTS_USER_SALT", "FORGE_INSIGHTS_URL", "FORGE_INSIGHTS_KEY", "FORGE_INSIGHTS_INCLUDE_TEXT")

_SECRET_KEYS = ("AUTH_SECRET", "NEXTAUTH_SECRET", "CRON_SECRET", "SENSITIVE_ENCRYPTION_KEY",
                "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT", *INSIGHTS_KEYS)


def existing_secrets(app_root: str | Path) -> dict[str, str]:
    """The auth secrets an assembled app already runs with, if any.

    Read from `.env.local` first because Next gives it precedence, then
    `.env`. A secret is the app's identity to every session it has issued;
    a rebuild that changes it logs everyone out.
    """
    root = Path(app_root)
    found: dict[str, str] = {}
    for name in (".env.local", ".env"):
        f = root / name
        if not f.exists():
            continue
        for line in f.read_text("utf-8").splitlines():
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if key in _SECRET_KEYS and value and key not in found:
                found[key] = value
    return found


# ---------------------------------------------------------------------------
# runtime / deployment / dependencies — facts about the assembled app
# ---------------------------------------------------------------------------

def describe_runtime(app_root: str | Path) -> dict[str, Any]:
    """§86 — what the assembled app actually runs on.

    Read off the scaffold rather than declared by an agent: the framework and
    node version are properties of the thing on disk, and an agent asked to
    state them would be guessing at a file it cannot see.
    """
    pkg_path = Path(app_root) / "package.json"
    pkg = json.loads(pkg_path.read_text("utf-8")) if pkg_path.exists() else {}
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    return {
        "framework": "nextjs" if "next" in deps else "node",
        "language": "typescript" if "typescript" in deps else "javascript",
        "packageManager": "npm",
        "nodeVersion": (pkg.get("engines") or {}).get("node") or ">=20",
    }


def describe_deployment(doc: dict, *, preview_url: str | None = None) -> dict[str, Any]:
    """§86–89 — where it goes, and how far along it is.

    ``preview`` and ``production`` are *states*, not URLs: §94's machine tracks
    whether a preview is stopped, starting, running or failed. Assembly only
    establishes that the app can be served — it does not claim a running
    preview, and it never claims a production deployment that has not happened.
    """
    deployment: dict[str, Any] = {
        "provider": "vercel",
        "preview": {"status": "running" if preview_url else "stopped"},
        "production": {"status": "none"},
    }
    if preview_url:
        deployment["preview"]["url"] = preview_url
    return deployment


def describe_dependencies(app_root: str | Path) -> list[str]:
    """Runtime dependencies of the assembled app, vendored ones included.

    Recorded so §83 export and §100 review have a real list rather than a
    remembered one.
    """
    pkg_path = Path(app_root) / "package.json"
    if not pkg_path.exists():
        return []
    pkg = json.loads(pkg_path.read_text("utf-8"))
    return sorted((pkg.get("dependencies") or {}).keys())


def apply_assembly(svc: Any, app_root: str | Path, *,
                   project_short_id: str = "forge",
                   preview_url: str | None = None) -> dict[str, Any]:
    """Assemble, then record what was assembled in the Blueprint."""
    result = assemble(svc.doc, app_root, project_short_id=project_short_id)
    # THE PEOPLE WHO LOG IN SURVIVE A REBUILD. Their roster is a project
    # ledger rather than a Blueprint section (people are data, not definition
    # — see `services.smith.accounts`), so nothing in `doc` would carry it
    # into a freshly assembled tree, and the six staff an owner set up would
    # quietly lose their accounts on the next build.
    try:
        from services.smith.accounts import project as project_accounts
        result["accountRoster"] = project_accounts(svc.output_dir, app_root)
    except Exception as exc:  # noqa: BLE001 — one file, not the assembly
        result["accountRoster"] = []
        logger.warning("[assembly] the account roster could not be projected: %s", exc)
    svc.doc["runtime"] = describe_runtime(app_root)
    svc.doc["deployment"] = describe_deployment(svc.doc, preview_url=preview_url)
    svc.doc["dependencies"] = describe_dependencies(app_root)
    svc.save()
    result["runtime"] = svc.doc["runtime"]
    result["deployment"] = svc.doc["deployment"]
    result["dependencies"] = len(svc.doc["dependencies"])
    return result


class BuildFailed(RuntimeError):
    """The assembled application does not compile."""


class DispatchesRefused(BuildFailed):
    """Controls the dry run proved would refuse their first click; `problems`
    carries each one (route, control, label, workflow, input, node, actionType,
    problem) for the build's repair round."""

    def __init__(self, message: str, problems: list[dict]):
        super().__init__(message)
        self.problems = problems


def page_funnel(doc: dict, app_root: str | Path) -> dict[str, Any]:
    """Planned pages against pages the application actually serves.

    A RUN THAT PLANS N PAGES AND SHIPS FEWER REPORTS SUCCESS. `page_layouts`
    completes with per-subject failures, every projection downstream faithfully
    projects what survived, `next build` compiles it, and the missing routes are
    discovered by a person clicking on them. Measured on two real builds:
    53 planned -> 27 composed, and 38 planned -> 23 composed. Both "succeeded".

    The projection is lossless — everything is lost at composition — so the
    honest place to state the shortfall is against the registry the app is
    actually served from, not against the Blueprint that intended it.

    Returns the counts and the missing routes rather than raising: whether a
    shortfall should end a run is the caller's decision, and `_project_assemble`
    records it either way. Reporting it is the part that was missing.
    """
    from services.blueprint.app_sdk import code_page_dir

    root = Path(app_root)
    # A RETIRED PAGE IS NOT A PLANNED PAGE. /doctor, retired during the
    # build, was counted as planned and reported "not served" (i3i950po).
    live = [p for p in (doc.get("pages") or [])
            if isinstance(p, dict) and p.get("route") and p.get("status") != "DEPRECATED"]
    # A PHONE-ONLY APP PLANS NO WEB ROUTES: its pages are phone screens, and a shortfall of web pages it was never meant to
    # have is not a shortfall ("4 of 7 planned pages are not served" on Cart Buddy, 2026-10-22).
    from services.blueprint import app_target
    if not app_target.web_pages_enabled(doc):
        live = []
    planned = {str(p.get("route")) for p in live}
    registry = root / "src" / "schemas" / "registry.ts"
    served: set[str] = set()
    if registry.exists():
        # The generated registry maps route -> loader, one `"<route>": () =>`
        # per line. Read rather than re-derived, so this cannot agree with the
        # Blueprint by construction and disagree with the app.
        served = set(re.findall(r'"([^"]+)":\s*\(\)\s*=>', registry.read_text("utf-8")))
    # A PAGE WRITTEN AS REACT IS SERVED BY ITS OWN FILE, NOT THE REGISTRY.
    # The registry lists the engine-rendered schemas; a coded page lives at
    # its directory under src/app with its view and load. Read off the tree,
    # like the registry, so a page whose code was never projected still
    # counts as missing. /login, /signup and /appointments were coded, on
    # disk and serving, and reported "not served" (i3i950po, 2026-09-25).
    coded = {str(r.get("page")): r for r in (doc.get("pageCode") or [])
             if isinstance(r, dict) and r.get("status") != "DEPRECATED"}
    by_code: set[str] = set()
    for page in live:
        if str(page.get("id")) in coded and (root / code_page_dir(page) / "view.tsx").is_file():
            by_code.add(str(page.get("route")))
    served |= by_code

    # A FALLBACK IS A ROUTE THAT ANSWERS, NOT A PAGE THAT WAS BUILT. The
    # placeholder `plan_pages` writes for a page nothing composed is
    # registered like any other schema, so the registry alone read a build
    # of 17 routes with 8 placeholders as "17 served, none missing" — the
    # exact shortfall this funnel exists to state, hidden by the fix that
    # keeps those routes from 404ing. The placeholder says what it is in
    # `meta.fallback`; a route serving one is counted as missing here. The
    # shape stays what `runtime.pages` accepts (§12: a new key is declared in
    # the contract first); which of the missing routes carry a placeholder
    # is in the projection's own `fellBack`.
    # A route whose page is written as React is served by that code, whatever
    # placeholder schema the projection also wrote for it: the coded route
    # file wins. /books, /login and /signup were coded, on disk and serving,
    # and counted missing for their placeholders (looktest0927, 2026-09-27).
    fallback = _fallback_routes(root / "src" / "schemas") - by_code
    missing = sorted((planned - served) | (planned & fallback))
    return {
        "planned": len(planned),
        "served": len((served & planned) - fallback),
        "missing": missing,
        "status": "complete" if not missing else "short",
    }


def _fallback_routes(schemas: Path) -> set[str]:
    """Routes whose projected schema is the honest placeholder."""
    out: set[str] = set()
    if not schemas.is_dir():
        return out
    for path in schemas.rglob("*.json"):
        try:
            schema = json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 — an unreadable file is not a placeholder
            continue
        if (isinstance(schema, dict) and schema.get("route")
                and (schema.get("meta") or {}).get("fallback")):
            out.add(str(schema["route"]))
    return out


_TOKEN_SHAPES = (re.compile(r"__[A-Z][A-Z_]+__"), re.compile(r"\{\{[a-z_]+\}\}"))
_TEXT_SUFFIXES = (".ts", ".tsx", ".jsx", ".js", ".json", ".css", ".mdx", ".md", ".html")


def scaffold_tokens() -> frozenset[str]:
    """Every placeholder the scaffold templates carry — read off the templates
    themselves, so a new token is in the contract the moment a template uses
    it, and a hand-kept list cannot fall behind."""
    found: set[str] = set()
    for layer in _template_dirs():
        if not layer.is_dir():
            continue
        for f in layer.rglob("*"):
            if f.is_dir() or skipped_by_scaffold(f):
                continue
            if f.suffix not in _TEXT_SUFFIXES and f.suffix != ".tmpl":
                continue
            try:
                text = f.read_text("utf-8")
            except Exception:  # noqa: BLE001
                continue
            for shape in _TOKEN_SHAPES:
                found.update(shape.findall(text))
    return frozenset(found)


def unfilled_scaffold_tokens(app_root: str | Path) -> list[str]:
    """``file:token`` for every scaffold placeholder still in a shipped file.
    A placeholder in a shipped file is a defect, not a cosmetic one:
    `{{app_name}}` inside JSX throws on every request, `__APP_NAME__` is
    the app's name on its own sign-in page."""
    tokens = scaffold_tokens()
    out: list[str] = []
    src = Path(app_root) / "src"
    if not tokens or not src.is_dir():
        return out
    for f in sorted(src.rglob("*")):
        if f.is_dir() or "node_modules" in f.parts or f.suffix not in _TEXT_SUFFIXES:
            continue
        try:
            text = f.read_text("utf-8")
        except Exception:  # noqa: BLE001
            continue
        for t in sorted(tokens):
            if t in text:
                out.append(f"{f.relative_to(app_root)}:{t}")
    return out


def refuse_unfilled_scaffold(app_root: str | Path) -> None:
    """Raise :class:`BuildFailed` naming every placeholder still shipped."""
    left = unfilled_scaffold_tokens(app_root)
    if left:
        raise BuildFailed(
            "the scaffold shipped with placeholders unfilled — "
            + "; ".join(left[:12]) + (" …" if len(left) > 12 else ""))


def interpolate_scaffold(app_root: str | Path, doc: dict) -> list[str]:
    """Every placeholder the scaffold ships, filled from the Blueprint — the
    edge pages' `{{app_name}}`/`{{home_route}}`, the chrome's `__APP_NAME__`,
    the sign-in panel's copy and image. Idempotent: a file with nothing left
    to fill is left alone.

    Called wherever the scaffold is laid down, because a scaffold file with a
    placeholder in it is not a scaffold file — `{{app_name}}` inside JSX is a
    ReferenceError on every request, and `__APP_NAME__` is the app's name on
    its own sign-in page. The install node copied the scaffold raw at second
    zero and only the preview node's assemble filled it; a run that failed
    between the two (a refused page) left the app that way.
    """
    from services.runtime_injector import (
        _substitute_app_name, _substitute_auth_copy, _substitute_auth_image,
    )
    out = Path(app_root)
    application = doc.get("application") or {}
    touched = interpolate_edge_pages(out, doc)
    # Before the auth-page tokens are substituted: this only rewrites the
    # ACCOUNT_TYPES default and leaves those tokens untouched.
    touched += interpolate_signup_account_types(out, doc)
    name, domain = application.get("name"), application.get("domain")
    if _substitute_app_name(out, name, domain):
        touched.append("__APP_NAME__")
    if _substitute_auth_image(out, domain):
        touched.append("__AUTH_IMAGE_URL__")
    if _substitute_auth_copy(out, name, domain):
        touched.append("__AUTH_COPY__")
    return touched


def prepare_app_root(app_root: str | Path, *, project_short_id: str = "forge",
                     doc: dict | None = None) -> list[str]:
    """Everything `npm install` needs and nothing the Blueprint decides.

    The scaffold's package.json and the vendored engine packages are the same
    for every application, so they can be laid down — and the dependencies
    installed against them — before a single agent has replied. `assemble`
    lays the same files again later, idempotently, around the projected app.

    ``doc`` fills the scaffold's placeholders in the same step, so no run —
    however it ends — leaves the app introducing itself as `__APP_NAME__`.
    """
    out = Path(app_root)
    written = copy_scaffold(out, project_short_id=project_short_id)
    if doc is not None:
        written += interpolate_scaffold(out, doc)
        refuse_unfilled_scaffold(out)
    written += vendor_engines(out)
    return written


#: Bare "npm"/"npx" never resolve under `subprocess.run`/`Popen` on Windows
#: without `shell=True` — there is no `.CMD` PATH-shim lookup, so every call
#: below raised `FileNotFoundError: [WinError 2]` on a Windows host. Resolved
#: once, at import time, rather than per call.
from services.proc_compat import group_kwargs, kill_group, tool  # noqa: E402

_NPM = tool("npm")
_NPX = tool("npx")


def install_dependencies(app_root: str | Path, *, timeout: int = 900) -> int:
    """`npm install`, on its own, so it can run from second zero of a build
    rather than at the end of one. Raises :class:`BuildFailed` on a non-zero
    exit, the same way `verify_build` does."""
    return verify_build(app_root, timeout=timeout, build=False)["install"]


class BootFailed(RuntimeError):
    """The application compiles and will not start."""


#: How long the first request may take: in `next dev` it is the entry page's
#: compile, which a busy host stretches (see `verify_boot`).
FIRST_COMPILE_S = 180


def _capped_env(env: dict) -> dict:
    from services.dev_servers import capped_env
    return capped_env(env)


def _app_env(root: str | Path, **extra: str) -> dict[str, str]:
    """The app's own environment, never the platform's (`preview.app_env`):
    these processes run code a model wrote and packages it installed."""
    from preview import app_env
    return app_env(root, **extra)


def verify_boot(app_root: str | Path, *, entry: str = "/",
                timeout: int = 120) -> dict[str, Any]:
    """Start the app and prove it serves its way in. Raise if it will not.

    `next build` DOES NOT CATCH THIS CLASS OF FAULT, which is the whole reason
    this exists. Measured: a generated app with two files resolving to "/" —
    the scaffold's landing page inside a route group, and the optional
    catch-all — built clean, exit 0, full route listing. `next dev` refused to
    start:

        You cannot define a route with the same specificity as a optional
        catch-all route ("/" and "/[[...slug]]")

    Every node had completed, the projection was correct, and the first person
    to learn the application was broken was the person running it. A gate that
    compiles is not a gate that boots.

    SHAPE-AGNOSTIC, DELIBERATELY. `entry` is where the Blueprint says a visitor
    comes in: "/" for a single-page tool whose only page is the root,
    "/add-data" for an app whose root merely forwards. Asserting a shape here —
    "the root must redirect", "something must serve /" — would refuse a
    calculator for correctly being its own landing page. What every
    application owes is the same: it starts, and its way in is served.

    ANY RESPONSE COUNTS AS SERVED. A 500 from an unreachable database, a 307 to
    a sign-in — both mean the server started and routed. This checks booting,
    not behaviour, and a database is not required to run it.
    """
    import signal
    import socket
    import subprocess
    import time
    import urllib.error
    import urllib.request

    root = Path(app_root)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    # ROOM FIRST: a dev server grows to gigabytes, so it starts only once the machine can take it. A wait that runs
    # out raises `dev_servers.SlotUnavailable` (the machine was busy), never `BootFailed`: the app is not at fault.
    from services import dev_servers
    dev_servers.wait_for_memory(dev_servers.TRIAL_FREE_MB, wait_s=dev_servers.BUILD_ROOM_WAIT_S, what="the boot check")
    started = time.monotonic()
    # ITS OWN PROCESS GROUP, BECAUSE `npm` IS NOT THE SERVER. `npm run dev`
    # spawns `next dev`, which spawns `next-server`, and all of them inherit
    # this pipe. Terminating npm alone leaves the grandchildren running and
    # HOLDING THE PIPE OPEN — so every read below waits for an EOF that cannot
    # come, and the build node blocks for ever with no CPU, no subprocess of
    # its own to see, and nothing written to the ledger. That is exactly how a
    # run went silent after a clean build. Killing the group ends the whole
    # tree and closes the pipe with it.
    proc = subprocess.Popen(
        [_NPM, "run", "dev", "--", "--port", str(port)],
        cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, env=_capped_env(_app_env(root, BROWSER="none")),
        **group_kwargs(),
    )
    from services import dev_servers
    dev_servers.track(proc.pid, port=port, root=root, kind="boot-check")

    def _kill_tree() -> None:
        for force in (False, True):
            kill_group(proc, force=force)
            try:
                proc.wait(timeout=10)
                return
            except subprocess.TimeoutExpired:
                continue

    def _stop() -> str:
        """End the whole tree, then read what it said. Never unbounded."""
        _kill_tree()
        try:
            out, _ = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            # The pipe is still held by something this could not kill. Its
            # output is not worth hanging a build for.
            return "(the application did not release its output)"
        return out or ""

    try:
        listening = False
        while time.monotonic() - started < timeout:
            if proc.poll() is not None:
                # IT DIED RATHER THAN SERVED. This is the route-collision case:
                # Next prints the conflict and exits, so there is never a port
                # to connect to. Its own words are the reason.
                #
                # Read through `_stop`, which bounds it. A bare
                # `proc.stdout.read()` here waits for EOF on a pipe a
                # surviving grandchild may still hold, and npm exiting says
                # nothing about whether `next-server` did.
                raise BootFailed(
                    "the application exited instead of starting: "
                    + _last_error(_stop()))
            with socket.socket() as s2:
                s2.settimeout(1)
                if s2.connect_ex(("127.0.0.1", port)) == 0:
                    listening = True
                    break
            time.sleep(0.5)

        if not listening:
            raise BootFailed(
                f"the application did not listen within {timeout}s: "
                + _last_error(_stop()))

        url = f"http://127.0.0.1:{port}{entry if entry.startswith('/') else '/' + entry}"
        # THE FIRST REQUEST IS THE COMPILE. `next dev` compiles a page when it
        # is first asked for, and on a host compiling two other apps at once
        # (load 10 on four cores) that took longer than the 60 s this allowed:
        # Lifestyle App listened, compiled, and its build ended "did not
        # answer: timed out" with nothing wrong in it (forge-v3, 2026-10-09).
        # The compile gets FIRST_COMPILE_S, and a timeout is asked once more
        # while the process is still alive; a refusal or a dead process is
        # still the failure it always was.
        status = None
        for attempt in (1, 2):
            try:
                with urllib.request.urlopen(url, timeout=FIRST_COMPILE_S) as reply:
                    status = reply.status
                break
            except urllib.error.HTTPError as exc:
                status = exc.code          # 4xx/5xx still means it routed
                break
            except Exception as exc:  # noqa: BLE001
                timed_out = isinstance(exc, TimeoutError) or "timed out" in str(exc)
                if attempt == 1 and timed_out and proc.poll() is None:
                    continue
                raise BootFailed(
                    f"{url} did not answer: {exc}; " + _last_error(_stop())) from exc

        return {"port": port, "entry": entry, "status": status,
                "seconds": round(time.monotonic() - started, 1)}
    finally:
        # UNCONDITIONALLY. `poll()` reports on npm, and npm exiting leaves the
        # server it spawned running — on a port, holding the pipe, outliving
        # the build that started it.
        _kill_tree()
        dev_servers.forget(proc.pid)
        if proc.stdout:
            proc.stdout.close()


def _last_error(output: str) -> str:
    """The line worth reporting out of a dev server's noise."""
    lines = [l.strip() for l in (output or "").splitlines() if l.strip()]
    for line in reversed(lines):
        if "Error" in line or "error" in line or "cannot" in line.lower():
            return line[:400]
    return (lines[-1][:400] if lines else "no output")


class RouteCollision(RuntimeError):
    """Two page files in the assembled tree answer the same URL."""


def route_collisions(app_root: str | Path) -> list[tuple[str, list[str]]]:
    """Every URL two or more `page.tsx` files resolve to.

    Next refuses such a tree — "You cannot have two parallel pages that
    resolve to the same path" — but only after the full `next build` has run,
    and only in its own words. Every writer of a route file (the scaffold, the
    public routes, the coded pages, the task inbox) is right on its own; this
    is the one place that sees all of them at once. Route groups `(x)` and
    parallel slots `@x` do not appear in a URL; dynamic segments collide
    whatever their parameter is named (`[id]` and `[slug]` at one level are
    one route to Next); an optional catch-all also answers its parent.
    """
    app = Path(app_root) / "src" / "app"
    if not app.is_dir():
        return []
    seen: dict[str, list[str]] = {}
    for page in sorted(app.rglob("page.tsx")):
        rel_parts = page.parent.relative_to(app).parts
        if any(p.startswith("_") for p in rel_parts):
            continue                                        # a private folder is never a route
        parts = [p for p in rel_parts
                 if not (p.startswith("(") and p.endswith(")")) and not p.startswith("@")]
        # `[id]`/`[slug]` are one route; a catch-all `[...x]` is a different one.
        norm = ["[...*]" if p.startswith("[...") else "[[...*]]" if p.startswith("[[...")
                else "[*]" if p.startswith("[") else p for p in parts]
        urls = ["/" + "/".join(norm)]
        if norm and norm[-1].startswith("[[..."):
            urls.append("/" + "/".join(norm[:-1]))          # `[[...slug]]` also answers its parent
        rel = str(page.relative_to(Path(app_root)))
        for url in urls:
            seen.setdefault(url.replace("//", "/"), []).append(rel)
    return [(url, files) for url, files in sorted(seen.items()) if len(files) > 1]


def check_route_tree(app_root: str | Path) -> None:
    """Refuse a tree with two pages at one URL, naming both — before a build
    that would take minutes to say the same thing less plainly."""
    clashes = route_collisions(app_root)
    if clashes:
        raise RouteCollision("; ".join(f"{url} is served by {' and '.join(files)}"
                                       for url, files in clashes[:8]))


#: The error Windows gives for ending a process that has already ended.
_WINDOWS_KILL_RACE = re.compile(r"uncaughtException \[Error: kill EPERM\]|\bkill EPERM\b")


#: Written into `node_modules` when `npm install` has finished. A tree
#: without it is an install that was cut off.
INSTALLED_MARK = ".forge-installed"


def _clear_unfinished_install(root: Path) -> bool:
    """Throw away a `node_modules` whose install never finished.

    `npm install` over an existing tree checks names and versions, not file
    contents. TStyle's install was killed with its worker (forge-v3,
    2026-10-09 10:55) while writing the Next compiler: 62,976 bytes of a
    143 MB binary. The next build's install saw the package in place and moved
    on, and `next build` died on it with "Bus error (core dumped)". A linked
    tree (a local copy's `node_modules` pointing into another app) is never
    removed."""
    import shutil

    nm = root / "node_modules"
    if nm.is_symlink() or not nm.is_dir() or (nm / INSTALLED_MARK).exists():
        return False
    shutil.rmtree(nm, ignore_errors=True)
    return True


def _mark_install_finished(root: Path) -> None:
    nm = root / "node_modules"
    if nm.is_dir() and not nm.is_symlink():
        try:
            (nm / INSTALLED_MARK).write_text("npm install finished\n", "utf-8")
        except OSError:
            pass


def verify_build(app_root: str | Path, *, timeout: int = 900,
                 install: bool = True, build: bool = True, dispatches: bool = True) -> dict[str, Any]:
    """Install and build the assembled app; raise if it does not compile.

    ``install=False`` skips the install when the `install` node already ran
    it at the start of the build; ``build=False`` is that node's own call.

    The `assemble` node built a tree and reported success without ever
    compiling it, so "an application was generated" meant "files were written".
    Two build-breaking faults survived every run that way: the scaffold's own
    user table was deleted by the projection guard, and the data engine's
    catch-all imported a module no projection wrote. Both would have surfaced
    the first time anything ran `next build`.

    Slow — install and build are minutes, not seconds — and that is the cost of
    the claim. A generated app that has not been compiled has not been checked.
    """
    import os

    root = Path(app_root)
    steps = tuple(
        step for step, wanted in (
            (("install", [_NPM, "install", "--no-audit", "--no-fund"]), install),
            (("build", [_NPM, "run", "build"]), build),
        ) if wanted
    )
    # THE CHECK MUST NOT BREAK THE THING IT CHECKS. `next build` and `next dev`
    # both own `.next`; a verification build in the directory of a running
    # dev server rewrote its manifests under it, and the served app answered
    # 500 (`routes-manifest.json` not found) while the build itself failed on
    # the dev server's half-written chunks — three times on one project. The
    # generated Next config reads its `distDir` from this variable, so the
    # verification compiles beside the served app and never into it.
    env = _app_env(root, NEXT_DIST_DIR=VERIFY_DIST_DIR)
    out: dict[str, Any] = {}
    for name, cmd in steps:
        if name == "install":
            _clear_unfinished_install(root)
        proc = _run_step(name, cmd, root=root, timeout=timeout, env=env)
        # WINDOWS CAN FAIL A GOOD BUILD AT ITS END. `next build` ends its worker processes with a kill, and Windows
        # sometimes answers `kill EPERM` for one that is already gone: the build failed with that and no compile error
        # (Cart Buddy, 2026-10-22) and passed, exit 0, when the same command was run again. That one error is tried once
        # more; a compile error never is.
        if proc.returncode != 0 and _WINDOWS_KILL_RACE.search((proc.stdout or "") + (proc.stderr or "")):
            proc = _run_step(name, cmd, root=root, timeout=timeout, env=env)
        out[name] = proc.returncode
        if proc.returncode != 0:
            raise BuildFailed(
                f"npm {name} failed ({proc.returncode}):\n"
                + build_message(proc.stdout, proc.stderr)
            )
        if name == "install":
            _mark_install_finished(root)
    if build and dispatches:
        out["dispatches"] = verify_dispatches(root, timeout=timeout)
    return out


def _run_step(name: str, cmd: list[str], *, root: Path, timeout: float | None, env: dict[str, str]) -> Any:
    """One step of `verify_build`. `next build` grows to gigabytes, so it runs in one of the machine's
    `dev_servers.MAX_BUILDS` places, once `BUILD_FREE_MB` is free: several at once beside the check servers and
    their browsers are how a host fills. A build whose turn never came raises `dev_servers.SlotUnavailable`: the
    machine was busy. Never `BuildFailed`, which sends the app's code to be repaired for a fault it does not have."""
    import subprocess

    from services import dev_servers
    if name != "build":
        return subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
    place = dev_servers.TrialSlot(slots=dev_servers.MAX_BUILDS, name="build-slot", need_mb=dev_servers.BUILD_FREE_MB,
                                  wait_s=dev_servers.BUILD_ROOM_WAIT_S, what="apps were already being built")
    place.acquire()
    try:
        return subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
    finally:
        place.release()


#: The build-time dry run of every control→workflow wire (see
#: `templates/runtime/workflows/verify-dispatches.ts`).
DISPATCH_VERIFIER = "src/lib/workflows/verify-dispatches.ts"
DISPATCH_MANIFEST = "src/contracts/dispatches.json"


def _env_file(root: Path) -> dict[str, str]:
    """`.env.local` as a dict — the DATABASE_URL the app itself reads, so the
    engine's db module can be imported (it never connects for a dry run)."""
    env: dict[str, str] = {}
    try:
        for line in (root / ".env.local").read_text("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:  # noqa: BLE001
        pass
    return env


def app_database_url(app_root: str | Path) -> str:
    """The database THIS application opens, as its own ``.env.local`` says.

    Not :func:`default_database_url`. That is the value assembly WRITES; the
    file is the value the application READS, and `run.sh` rewrites it when it
    picks a free port, so the two differ on any machine running more than one
    app. Anything that wants to look at an application's records has to open
    the database the application itself opened, or it is reading someone
    else's — which is the whole of the defect
    `test_each_application_gets_its_own_database` exists for.

    Empty string when the file is absent or names no url: the caller says so
    rather than falling back to a guess at somebody's database.
    """
    return _env_file(Path(app_root)).get("DATABASE_URL", "").strip()


def verify_dispatches(app_root: str | Path, *, timeout: int = 300) -> int:
    """Dry-run every wire the app ships through its own engine. Raises
    :class:`BuildFailed` naming the control, the workflow and the step for
    each wire that would refuse at first click. Returns the number checked.

    Compiling proved the app builds; this proves its buttons resolve. The
    Blueprint checks reason about scope, the engine about the POST body, and
    only the engine is the truth a person meets."""
    import os
    import subprocess
    root = Path(app_root)
    if not (root / DISPATCH_VERIFIER).is_file() or not (root / DISPATCH_MANIFEST).is_file():
        return 0
    env = _app_env(root, **_env_file(root))
    env.setdefault("DATABASE_URL", "postgres://postgres:postgres@localhost:5432/dry_run")
    proc = subprocess.run([_NPX, "tsx", DISPATCH_VERIFIER], cwd=root, capture_output=True,
                          text=True, timeout=timeout, env=env)
    report: dict[str, Any] = {}
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                report = json.loads(line)
                break
            except Exception:  # noqa: BLE001
                continue
    if proc.returncode == 0 and report.get("ok", True):
        return int(report.get("checked") or 0)
    if not report:
        raise BuildFailed(f"the dispatch dry run could not run ({proc.returncode}):\n"
                          + build_message(proc.stdout, proc.stderr))
    lines = []
    problems: list[dict] = []
    for r in report.get("results") or []:
        if r.get("ok"):
            continue
        for pr in r.get("problems") or []:
            lines.append(f"{r.get('route')}: {r.get('control')} {r.get('label')!r} runs "
                         f"{r.get('workflow')} — step {pr.get('node')!r} ({pr.get('actionType')}): "
                         f"{pr.get('problem')}")
            problems.append({"route": r.get("route"), "page": r.get("page"), "control": r.get("control"),
                             "label": r.get("label"), "workflow": r.get("workflow"), "input": r.get("input"),
                             "node": pr.get("node"), "actionType": pr.get("actionType"),
                             "problem": pr.get("problem")})
    raise DispatchesRefused("a control the app ships would refuse at first click:\n"
                            + "\n".join(lines[:12]), problems)


#: Where a verification build writes, beside — never inside — the served app.
VERIFY_DIST_DIR = ".next-verify"

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_ERROR_LINE = re.compile(
    r"Failed to compile|Module not found|Type error|error TS\d+|"
    r"\bError:|SyntaxError|ReferenceError|Build error occurred", re.I)
_NOISE = ("inferred your workspace root", "multiple lockfiles",
          "outputFileTracingRoot", "npm error", "npm ERR!", "npm notice")


def build_message(stdout: str | None, stderr: str | None) -> str:
    """The compiler's own message, from wherever it was written.

    Next writes its errors to stdout and its warnings to stderr, and the
    scaffold's monorepo placement earns a lockfile warning on every build. The
    first version kept `stderr or stdout`, so whenever a warning existed the
    error was discarded, and the run log's 400-character reason was the
    warning about lockfiles — for a build that failed for another reason
    entirely. Both streams are read; the warning is dropped; the message
    starts at the first line that names an error, so the reason's first
    characters are the ones that matter.
    """
    lines = [_ANSI.sub("", l).rstrip()
             for l in ((stdout or "") + "\n" + (stderr or "")).splitlines()]
    lines = [l for l in lines if l.strip() and not any(n in l for n in _NOISE)]
    start = next((i for i, l in enumerate(lines) if _ERROR_LINE.search(l)), None)
    kept = lines[start:start + 25] if start is not None else lines[-25:]
    return "\n".join(kept)
