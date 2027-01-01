"""Bring the running application back in step with its definition.

The Blueprint is what the application IS; the files under `app/` are what it
was last written out as. Every change writes both, so they agree — until they
do not: a change whose seam re-projected too little, a platform fix that
changed what a projection writes, a file edited by hand. Then the person sees
one thing and Smith, reading the definition, sees another, and there is no
change for Smith to make: the definition already says what was asked.

Test2, 2026-09-28: Location Explorer was public in the Blueprint and still
served from the signed-in area, off the public menu. "Make Location Explorer
public" found nothing to change; "I still cannot see it in the menu" found
the page in the menu files it read. Smith gave up twice with "I could not
turn that into a change I am sure of" — the right answer was to write the
application out again from what it already says.

Deterministic: every projection, as an undo runs them (`reproject`), and a
report of what actually moved — files compared before and after, so "nothing
was out of step" is said when it is true rather than a list of every file
rewritten identically.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import logging
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

logger = logging.getLogger(__name__)

#: Where the projections write. Dependencies and build output are not the
#: application's definition and are not read.
_WATCHED = ("src", "public")
_SKIP = ("node_modules", ".next", ".forge-check", ".forge-look")


def _fingerprint(app_root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for top in _WATCHED:
        base = app_root / top
        if not base.is_dir():
            continue
        for f in base.rglob("*"):
            if not f.is_file() or any(part in _SKIP for part in f.parts):
                continue
            try:
                out[str(f.relative_to(app_root))] = hashlib.sha1(f.read_bytes()).hexdigest()
            except OSError:
                continue
    return out


#: The engine an app runs on, as the platform ships it: template directory
#: under `templates/runtime` -> where the app keeps its copy.
ENGINE_DIRS: dict[str, str] = {
    "feel-lite": "src/lib/feel-lite",
    "workflows": "src/lib/workflows",
    "rules": "src/lib/rules",
    "events": "src/lib/events",
    # The payment gateways, the ledger and subscriptions: a fix to how a
    # payment is believed reaches every app on its next sync.
    "payments": "src/lib/payments",
}

#: Kept current only where the app already has them, FILE BY FILE (they are not part of every app's engine: a missing file
#: is not written here, because the whole directory would pull in the sign-in modules some of its files need). The pieces
#: the workflow engine imports are supplied on demand by `complete_imports`.
ENGINE_DIRS_WHERE_PRESENT: dict[str, str] = {
    # who is on duty and nearest: the live fleet an alert is sent to
    "tracking": "src/lib/tracking",
}


#: Single runtime files the platform owns: template (under templates/runtime)
#: -> where the app keeps it. Written only where the app has it already.
RUNTIME_FILES: tuple[tuple[str, str], ...] = (
    ("storage.ts", "src/lib/storage.ts"),
    ("db/forge-files.schema.ts", "src/db/schema/_forge_files.ts"),
    # The notification's `link` column (where the record it is about lives).
    ("db/forge-notifications.schema.ts", "src/db/schema/_forge_notifications.ts"),
    # The bus a refresh brings writes `dedupe_key` (one delivery, one event):
    # the table it writes to is declared with it, or a push takes the column
    # away again and every event after it is lost.
    ("db/forge-events.schema.ts", "src/db/schema/_forge_events.ts"),
    # The engine's reads (labels on a chart's groups) and the seed (a login
    # per role) are the platform's logic, copied verbatim into every app.
    ("data-engine.ts", "src/lib/data-engine.ts"),
    ("ownership-roles.ts", "src/lib/ownership-roles.ts"),
    ("seed.ts", "src/db/seed.ts"),
    # THE TRAIL, SEALED VALUES, PUSH AND ORGANISATIONS are the platform's too.
    # They were left off this list, so a fix to the audit chain never reached
    # Data Collector 4: Smith patched its old copy instead (60v142ju, 2026-10-12).
    ("audit.ts", "src/lib/audit.ts"),
    # The periods a widget reads (`window`) and a metric compares against.
    ("data-engine/aggregate-window.ts", "src/lib/data-engine/aggregate-window.ts"),
    ("sensitive-crypto.ts", "src/lib/sensitive-crypto.ts"),
    ("push.ts", "src/lib/push.ts"),
    ("tenancy.ts", "src/lib/tenancy.ts"),
    # The tick that runs what is due — and keeps the Mews stays a desk
    # searches fresh. An app kept the one it was built with.
    ("api-cron/route.ts", "src/app/api/cron/tick/route.ts"),
    # The live-refresh stream: reads where it got to as UTC, so a server
    # outside UTC does not send the last hours' events again (2026-11-18).
    ("api-events-stream/route.ts", "src/app/api/events/stream/route.ts"),
    # THE DOORS THAT HAND A PERSON DATA ask the application's own `mayUse`
    # through `lib/app-access.ts` (r19 review): an app kept the routes it was
    # built with, so a closed section went on leaking through its export.
    ("app-access.ts", "src/lib/app-access.ts"),
    ("api-export/route.ts", "src/app/api/export/[entity]/route.ts"),
    ("api-files/download-route.ts", "src/app/api/files/[id]/route.ts"),
    ("api-files/preview-route.ts", "src/app/api/files/preview/route.ts"),
    ("api-files/upload-route.ts", "src/app/api/files/upload/route.ts"),
    ("api-documents/route.ts", "src/app/api/documents/pdf/route.ts"),
)

#: Sign-in logic every app runs, the platform's: where a signed-in person
#: lands (`lib/landing.ts`, always written — the SDK imports it) and the
#: template sign-in form's hook (written where the app has it). Kept current
#: so an app built before a fix gets it: ToroCommerce's and TCommerce's
#: administrators landed on the storefront (2026-10-07).
SIGN_IN_FILES: tuple[tuple[str, bool], ...] = (
    ("src/lib/landing.ts", True),
    ("src/hooks/useLogin.ts", False),
)

#: The application as an MCP server (`services.blueprint.app_mcp`): the
#: platform's files, written into every app whether or not it had them — the
#: owner's switch decides whether they answer. The tool catalogue beside them
#: is projected, not copied.
MCP_FILES: tuple[str, ...] = (
    "src/lib/mcp/protocol.ts", "src/lib/mcp/tokens.ts", "src/lib/mcp/session.ts",
    "src/db/schema/_forge_mcp_tokens.ts",
    "src/app/api/mcp/route.ts", "src/app/api/mcp/tokens/route.ts",
    "src/app/(dashboard)/connect-ai/page.tsx",
    # Data Studio's door (2026-12-09): signs in through `lib/mcp/session` like the MCP route.
    "src/app/api/forge/studio/route.ts",
    # A Data Studio board on an app page (2026-12-22): the frame, and the route that says who is signed in.
    "src/lib/studio-embed.ts", "src/app/api/forge/studio/embed/[id]/route.ts", "src/components/StudioBoard.tsx",
)

#: Mews properties (templates/runtime → the app), the platform's files. The
#: workflow runtime imports `src/lib/mews.ts` to sign a Mews call, so that file
#: is written into every app whose workflows are kept current — a bundler
#: refuses an import of a file that is not there, called or not. The table, its
#: admin routes and page are written into every app people sign in to; they
#: answer only where the definition declares a Mews integration.
MEWS_LIB = ("mews.ts", "src/lib/mews.ts")
MEWS_FILES: tuple[tuple[str, str], ...] = (
    ("db/forge-mews-properties.schema.ts", "src/db/schema/_forge_mews_properties.ts"),
    ("api-mews/guard.ts", "src/app/api/mews/guard.ts"),
    ("api-mews/properties/route.ts", "src/app/api/mews/properties/route.ts"),
    ("api-mews/properties/[id]/route.ts", "src/app/api/mews/properties/[id]/route.ts"),
    ("api-mews/properties/[id]/check/route.ts", "src/app/api/mews/properties/[id]/check/route.ts"),
    ("api-mews/stays/route.ts", "src/app/api/mews/stays/route.ts"),
    ("api-mews/stays/suggest/route.ts", "src/app/api/mews/stays/suggest/route.ts"),
    ("db/forge-mews-stays.schema.ts", "src/db/schema/_forge_mews_stays.ts"),
    ("pages/mews-properties/page.tsx", "src/app/(dashboard)/mews-properties/page.tsx"),
    ("pages/mews-properties/MewsPropertiesPanel.tsx", "src/app/(dashboard)/mews-properties/MewsPropertiesPanel.tsx"),
)

#: The newest Microsoft 365 sign-in an app sending from one signed-in mailbox
#: keeps (`workflows/msgraph-token-store.ts`). Written wherever the workflow
#: runtime is: the schema directory is what a push reads, and a table it does
#: not declare is one a push may take away with the token in it.
MAIL_TOKENS_SCHEMA = ("db/forge-mail-tokens.schema.ts", "src/db/schema/_forge_mail_tokens.ts")

#: The signup route: the platform's, with the app's account types written in.
SIGNUP_ROUTE = "src/app/api/auth/signup/route.ts"


def _signup_route_text(template: str, app_root: Path, doc: dict | None) -> str:
    """The current signup route as this app would be built with it: the
    account-type choice the definition models, written into the literal."""
    if doc is None:
        return template
    import json
    from services.blueprint.signup_actors import derive_signup_account_types
    options = derive_signup_account_types(doc, cache_dir=app_root)
    if not options:
        return template
    needle = "const ACCOUNT_TYPES: { value: string }[] = [];"
    literal = json.dumps([{"value": o["value"]} for o in options], ensure_ascii=False)
    return template.replace(needle, f"const ACCOUNT_TYPES: {{ value: string }}[] = {literal};", 1)


#: Database scripts every app runs, the platform's: prepare, verify, reset.
DB_SCRIPTS: tuple[str, ...] = ("src/db/prepare-schema.ts", "src/db/verify-schema.ts",
                               "src/db/reset-schema.ts", "src/db/extensions.ts")

#: The workflow routes, the platform's: written by `_generate_workflow_api_route`.
WORKFLOW_ROUTES: tuple[str, ...] = ("src/app/api/workflows/[id]/execute/route.ts",
                                    "src/app/api/workflows/event/[event]/route.ts")

#: The data API route, the platform's: written by `_generate_data_api_route`
#: from the template and the app's own schema files.
DATA_ROUTE = "src/app/api/data/[...path]/route.ts"

#: The engine's typed doorway for pages, the platform's too — it carries the
#: row type the engine returns, so the two move together.
ENGINE_FOUNDATION_FILES: tuple[str, ...] = (
    "src/lib/data-engine-bridge.ts",
    # The app's calls to its own API under its base path, and where a sign-in
    # lands: platform files every app carries, never an agent's.
    "src/lib/api-path.ts", "src/lib/landing.ts", "src/lib/LiveRefresh.tsx",
    "src/sdk/client.tsx", "src/hooks/useEntityList.ts", "src/hooks/useEntityDetail.ts",
    # The form asks it which rules hold while the person types.
    "src/app/api/form-rules/route.ts",
    # The phone's read API: the page's own reads over HTTP, and the
    # application's `mayUse` asked there too (r19 review).
    "src/app/api/read/[op]/route.ts",
    # Who is signed in and what the session says of them (the address still
    # to be proved among it), and the columns that keep it.
    "src/auth.ts", "src/db/schema/user.ts", "src/sdk/auth.tsx", "src/lib/session-cookie.ts",
)

#: WHO MAY CALL THE DATA APIS (2026-12-16): a signed-in person or a key the
#: platform issued (`services/app_keys`). The data, read and workflow routes
#: import the check, so it is written into every app that has them — and the
#: keys' table is declared so the schema push keeps it.
API_KEY_FILES: tuple[str, ...] = ("src/lib/api-keys.ts", "src/db/schema/_forge_api_keys.ts")

#: Files `src/auth.ts` imports that arrived after apps were built: written
#: (not only refreshed) wherever the app has an `auth.ts`, or the refreshed
#: one would import a file the app does not have. What stands between a right
#: password and a session — the pause, the two-step code, trusted browsers,
#: the sessions a person holds (2026-11-12).
AUTH_FOUNDATION_FILES: tuple[str, ...] = (
    "src/lib/sign-in-guard.ts",
    # Signing up through an identity provider makes the account the signup
    # form would have — the chosen role and the person's own record — so the
    # helpers both ways share, and the provider rules, travel with auth.ts
    # (2026-11-16).
    "src/lib/account-row.ts", "src/lib/sign-in.ts",
    # What a password must be, held by sign-up, set-password and the reset
    # alike (`signIn.passwordRules`, 2026-12-01).
    "src/lib/password-rules.ts",
    # A role's own sign-in rules (`signIn.roleRules`, 2026-12-08): the rules
    # as the runtime reads them (password-rules.ts imports them), the
    # authenticator app, and the QR code the SDK draws its address as.
    "src/lib/sign-in-rules.ts", "src/lib/authenticator.ts", "src/lib/qr.ts",
)

#: The app's OWN files the foundation's auth files import: the platform's
#: starting copy is written only where the app has none, never over the
#: app's (account-row.ts reads what only the server writes, 2026-12-01).
AUTH_APP_FILES: tuple[tuple[str, str], ...] = (
    ("server-written.ts", "src/lib/server-written.ts"),
    # The authenticator's secret is sealed with the app's own key; an app built
    # before every app carried the sealing module is given it (kept current by
    # RUNTIME_FILES from then on).
    ("sensitive-crypto.ts", "src/lib/sensitive-crypto.ts"),
)

#: The users table: the foundation's columns and the app's own, merged (`schema_builder.merge_user_schema`).
USER_SCHEMA = "src/db/schema/user.ts"

#: Ways in the platform adds after an app was built: template (under
#: templates/runtime) -> where the app keeps it, written into every app people
#: sign in to. The code a new account proves its address with arrived after
#: DITANS was built (QA DIT-005, 2026-11-05).
AUTH_ROUTES: tuple[tuple[str, str], ...] = (
    ("api-auth-email-code/route.ts", "src/app/api/auth/email-code/route.ts"),
    # A PHONE'S ALERTS: where the native app registers its Expo token, the table that holds it, the sender. They answer only
    # where `mobile.push` is on; the table is written (and read by the push module) whether or not.
    ("api-push/device/route.ts", "src/app/api/push/device/route.ts"),
    ("db/forge-device-tokens.schema.ts", "src/db/schema/_forge_device_tokens.ts"),
    ("expo-push.ts", "src/lib/expo-push.ts"),
    # Two-step sign-in, a password reset by code, the devices list (2026-11-12).
    ("api-auth-two-step/route.ts", "src/app/api/auth/two-step/route.ts"),
    ("api-auth-password-reset/route.ts", "src/app/api/auth/password-reset/route.ts"),
    ("api-auth-devices/route.ts", "src/app/api/auth/devices/route.ts"),
    # The kind of account a person chose, carried through a provider's sign-up (2026-11-16).
    ("api-auth-methods/route.ts", "src/app/api/auth/methods/route.ts"),
    # The person's own authenticator app: set up, turned off, new backup codes (2026-12-08).
    ("api-auth-authenticator/route.ts", "src/app/api/auth/authenticator/route.ts"),
)


#: Where the app's client providers are (the session's, the query cache's).
PROVIDERS = "src/app/providers.tsx"


def _limits_said(root: Path, doc: dict | None) -> bool:
    """A role's sign-in rule ends sessions idle or after so many hours."""
    if doc is not None:
        from services.blueprint.projection import sign_in_policy
        return any(r.get("idleMinutes") or r.get("sessionMaxHours") for r in sign_in_policy(doc).get("roleRules") or [])
    try:
        text = (root / "src" / "lib" / "sign-in-policy.ts").read_text("utf-8")
    except OSError:
        return False
    return '"idleMinutes"' in text or '"sessionMaxHours"' in text


def mount_session_limits(root: str | Path, doc: dict | None = None) -> bool:
    """The SDK's `<SessionLimits />` placed just inside the app's
    `<SessionProvider>`, where a role's rule limits sessions and it is not
    there yet: the server ends the session either way; this is what signs
    the browser out and says why. An app no rule limits is left as it is.
    Returns whether the file changed."""
    import re as _re
    root = Path(root)
    path = root / PROVIDERS
    if not path.is_file() or not _limits_said(root, doc):
        return False
    text = path.read_text("utf-8")
    if "SessionLimits" in text:
        return False
    m = _re.search(r"<SessionProvider\b[^>]*>", text)
    if not m:
        return False
    line_start = text.rfind("\n", 0, m.start()) + 1
    indent = _re.match(r"\s*", text[line_start:]).group(0) + "  "
    text = text[:m.end()] + f"\n{indent}<SessionLimits />" + text[m.end():]
    imports = list(_re.finditer(r"^import [^\n]*\n", text, flags=_re.M))
    at = imports[-1].end() if imports else 0
    text = text[:at] + 'import { SessionLimits } from "@/sdk/auth";\n' + text[at:]
    path.write_text(text, "utf-8")
    return True


#: Ways in that only some apps have (an invited person's set-password needs the
#: invites table): kept current where the app has them, never added.
AUTH_ROUTES_WHERE_PRESENT: tuple[tuple[str, str], ...] = (
    # It holds the invited person's role's own password rules (2026-12-08).
    ("api-auth-set-password/route.ts", "src/app/api/auth/set-password/route.ts"),
)


#: The middleware's door for a call that carries a platform key (the same lines
#: `projection.project_middleware` writes): a key caller has no session, and the
#: middleware answered every such API call 401 before the route could check it.
_KEY_DOOR_DEFS = (
    "// A SYSTEM CALLING WITH A KEY THE PLATFORM ISSUED has no session; the data,\n"
    "// read, workflow and feed routes check the key against the app's own database\n"
    "// (`lib/api-keys`), which the edge cannot read — so the call goes on to them.\n"
    "const KEY_APIS = /^\\/api\\/(?:data|read|workflows|feeds)(?:\\/|$)/;\n"
    "const carriesKey = (req: { headers: Headers }) =>\n"
    '  /^Bearer\\s+fk_/i.test(req.headers.get("authorization") ?? "") || req.headers.has("x-forge-key");\n'
)
_KEY_DOOR_PASS = "    if (!token && KEY_APIS.test(path) && carriesKey(req)) return NextResponse.next();\n"
_IS_API = 'const isApi = (path: string) => path === "/api" || path.startsWith("/api/");\n'
_API_401 = '    if (!token && isApi(path)) return refuse(401, "UNAUTHORIZED", "Sign in to use this.");\n'


def place_key_door(app_root: str | Path) -> list[str]:
    """Open the middleware to a call that carries a platform key, in an app
    whose middleware was projected before keys existed. Idempotent; a
    middleware of another shape is left as it is (its next projection writes
    the door)."""
    mw = Path(app_root) / "src" / "middleware.ts"
    try:
        text = mw.read_text("utf-8")
    except OSError:
        return []
    if "carriesKey(req)" in text or _IS_API not in text or _API_401 not in text:
        return []
    text = text.replace(_IS_API, _IS_API + _KEY_DOOR_DEFS, 1).replace(_API_401, _KEY_DOOR_PASS + _API_401, 1)
    mw.write_text(text, "utf-8")
    return ["src/middleware.ts"]


def place_file_links(app_root: str | Path) -> list[str]:
    """WHICH RECORD'S ENTITY A FILE BELONGS TO: the `forge_file_links` table the
    file routes read it from, wherever the app keeps files (a push creates it
    at publish). Run after the imports are completed — `_forge_files.ts` may
    arrive with them — so a second refresh finds nothing left to write."""
    from services.runtime_injector import _TEMPLATE_DIR
    root = Path(app_root)
    src = _TEMPLATE_DIR / "db" / "forge-file-links.schema.ts"
    dst = root / "src" / "db" / "schema" / "_forge_file_links.ts"
    if not src.is_file() or not (root / "src" / "db" / "schema" / "_forge_files.ts").is_file():
        return []
    try:
        if dst.is_file() and dst.read_bytes() == src.read_bytes():
            return []
        import shutil
        shutil.copyfile(src, dst)
        return ["src/db/schema/_forge_file_links.ts"]
    except OSError:
        logger.warning("[engine] the file links table could not be written for %s", root, exc_info=True)
        return []


# --------------------------------------------------------------------------- #
# What a refresh would write, worked out before anything is written
# --------------------------------------------------------------------------- #

#: Inside a trial run in a scratch copy (`planned_texts`): nothing is checked again there.
_PLANNING: contextvars.ContextVar[bool] = contextvars.ContextVar("forge_refresh_planning", default=False)
#: The caller has already asked whether the app's edits fit everything this refresh writes (`edits_checked`).
_CHECKED: contextvars.ContextVar[bool] = contextvars.ContextVar("forge_edits_checked", default=False)

#: Built or installed, never what a refresh reads or writes: not copied into the scratch app.
_SCRATCH_SKIP = frozenset({"node_modules", ".next", ".next-review", ".next-preview", ".next-verify", ".forge-check",
                           ".forge-look", ".turbo", ".git", "vendor"})
#: The patch record stays behind: the scratch run writes the platform's files as they come, un-patched.
_SCRATCH_SKIP_FORGE = frozenset({"patches.json", "patches.lock", "patches.tmp"})


def _scratch_copy(out: Path, root: Path, shadow_out: Path) -> Path:
    """The app's folder copied for a trial run: its `app/` without what is built or installed, and the small
    files of its `.forge` a refresh reads (the definition, the kept-by-hand marks), never its patch record."""
    import shutil
    shadow = shadow_out / root.name

    def _skip(where: str, names: list[str]) -> list[str]:
        top = Path(where) == root
        return [n for n in names if n in _SCRATCH_SKIP and (top or n != "vendor")]

    shutil.copytree(root, shadow, symlinks=False, ignore_dangling_symlinks=True, ignore=_skip)
    forge, shadow_forge = out / ".forge", shadow_out / ".forge"
    shadow_forge.mkdir(parents=True, exist_ok=True)
    if forge.is_dir():
        for f in forge.iterdir():
            if f.is_file() and f.name not in _SCRATCH_SKIP_FORGE:
                shutil.copyfile(f, shadow_forge / f.name)
        current = forge / "blueprint" / "current.json"
        if current.is_file():
            (shadow_forge / "blueprint").mkdir(exist_ok=True)
            shutil.copyfile(current, shadow_forge / "blueprint" / "current.json")
    return shadow


def planned_texts(app_root: str | Path, write: Callable[[Path], Any], rels: set[str] | None = None) -> dict[str, str]:
    """What `write(app_root)` would write into the app, without writing it:
    `{app-relative path: new text}` for each file whose content it would
    change. `write` is any refresh here, or a body of several (a publish's).
    It is run against a scratch copy of the app's folder, so every writer it
    reaches — the engine's, the frame's, the sign-in and data routes', the
    SDK's — is asked exactly as it would run, and the app itself is not
    touched. `rels`: only these paths (the files the app's edits are on)."""
    import tempfile
    root = Path(app_root).resolve()
    out = root.parent
    texts: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="forge-plan-") as scratch:
        shadow = _scratch_copy(out, root, Path(scratch) / out.name)
        token = _PLANNING.set(True)
        try:
            write(shadow)
        finally:
            _PLANNING.reset(token)
        names = rels if rels is not None else {
            f.relative_to(shadow).as_posix() for f in shadow.rglob("*") if f.is_file()}
        for rel in sorted(names):
            try:
                data = (shadow / rel).read_bytes()
            except OSError:
                continue
            try:
                was: bytes | None = (root / rel).read_bytes()
            except OSError:
                was = None
            if data != was:
                texts[rel] = data.decode("utf-8", errors="replace")
    return texts


def hold_edits(app_root: str | Path, write: Callable[[Path], Any]) -> None:
    """AN APP KEPT BY HAND KEEPS ITS OWN EDITS, OR IS NOT WRITTEN INTO.

    An app carries edits of its own (`file_edit`: the recorded patches) on
    files the platform rewrites. A refresh wrote the platform's new copy and
    then retired every edit whose text was gone, and carried on, so a publish
    shipped the app without them and nobody was told. For an app kept by hand
    (`learning.events.kept_by_hand`) that is its keepers' work gone: before
    `write` writes anything, what it WOULD write is worked out
    (`planned_texts`) and the app's active edits are tried on it, in the order
    they were made; if any no longer fits, `file_edit.EditsNoLongerFit` is
    raised naming each file and edit, and nothing is written. An app not kept
    by hand goes on as before (its misfits retire, and are said).
    Asked once per refresh: inside `edits_checked`, and inside the trial run
    itself, it answers at once."""
    if _PLANNING.get() or _CHECKED.get():
        return
    root = Path(app_root)
    out = root.parent
    from services.learning.events import kept_by_hand
    if not kept_by_hand(out):
        return
    from services.smith import file_edit
    rels = {str(p.get("path")) for p in file_edit.load_patches(out) if p.get("status") == "active" and p.get("path")}
    if not rels:
        return
    try:
        planned = planned_texts(root, write, rels)
    except Exception as exc:  # noqa: BLE001 — a trial that cannot run is no trial passed: nothing is written
        logger.warning("[edits] %s: the app's edits could not be tried; nothing written", out, exc_info=True)
        raise file_edit.EditsUnchecked(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    found = file_edit.misfits(out, planned)
    if found:
        logger.warning("[edits] %s: %d of the app's own edit(s) no longer fit; nothing written: %s",
                       out, len(found), "; ".join(m.line() for m in found))
        raise file_edit.EditsNoLongerFit(found)


def settle_edits(output_dir: str | Path, error: BaseException | None = None) -> None:
    """THE RESULT IS CHECKED, NOT ONLY THE TRIAL. After the last time a
    refresh puts the app's edits back, an app kept by hand has every active
    edit in its file as the file now is (`file_edit.missing_edits`), or
    `EditsNoLongerFit` is raised saying the platform's files were written and
    which edits are not in them. A trial and the real run can part ways — a
    writer that failed quietly in the scratch copy and wrote in the app — and
    a put-back that failed (`error`) stops a kept app as well."""
    if _PLANNING.get():
        return
    from services.learning.events import kept_by_hand
    if not kept_by_hand(output_dir):
        return
    from services.smith import file_edit
    missing = file_edit.missing_edits(output_dir)
    if missing or error is not None:
        cause = f"{type(error).__name__}: {str(error)[:200]}" if error is not None else ""
        logger.warning("[edits] %s: written, but %d of the app's own edit(s) are not in the files%s", output_dir,
                       len(missing), f" ({cause})" if cause else "")
        raise file_edit.EditsNoLongerFit(missing, written=True, cause=cause)


def put_back(output_dir: str | Path, *, check: bool) -> None:
    """The app's edits put back (`file_edit.reapply`); with `check`, the
    result settled too (`settle_edits`). A put-back that fails is a warning
    for an app not kept by hand, as it always was."""
    from services.smith.file_edit import reapply
    error: BaseException | None = None
    try:
        reapply(output_dir)
    except Exception as exc:  # noqa: BLE001 — a patch is never a reason to lose the refresh, unless the app is kept
        logger.warning("[engine] patches could not be re-applied for %s", output_dir, exc_info=True)
        error = exc
    if check:
        settle_edits(output_dir, error)


@contextmanager
def edits_checked() -> Iterator[None]:
    """The app's edits were tried on everything this block writes (`hold_edits`): the refreshes inside it do
    not ask again."""
    token = _CHECKED.set(True)
    try:
        yield
    finally:
        _CHECKED.reset(token)


def refresh_engine(app_root: str | Path, doc: dict | None = None, *, complete: bool = True) -> list[str]:
    """The app's copy of the platform's engine brought up to the platform's.

    An app carries the workflow engine, the formula engine and the SDK as
    files it was built with, and nothing replaced them afterwards. F&B was
    built before the fix that made a lookup on a missing key match nothing;
    the fix shipped, F&B kept the old engine, and its duplicate check went on
    refusing every new category — on a definition that was right, so no
    change Smith could make to the app would ever pass (2026-10-01). These
    files are the platform's, not the app's: never written by an agent, never
    the person's. So every turn starts on the current ones.

    A file is written only when its content differs, so an app already
    current is untouched (a running preview does not recompile), nothing is
    deleted, and what a projection owns (`PROJECTED_PATHS`) is never written.
    Returns the paths that changed, relative to the app."""
    import shutil

    from services.blueprint.assembly import PROJECTED_PATHS
    from services.runtime_injector import _TEMPLATE_DIR

    root = Path(app_root)
    # AN APP KEPT BY HAND whose own edits the new files would not take is not written into (`hold_edits`).
    hold_edits(root, lambda r: refresh_engine(r, doc, complete=complete))
    changed: list[str] = []
    wanted = {**ENGINE_DIRS, **{k: v for k, v in ENGINE_DIRS_WHERE_PRESENT.items() if (root / v).is_dir()}}
    for src_name, dst_rel in wanted.items():
        src = _TEMPLATE_DIR / src_name
        if not src.is_dir():
            continue
        for f in sorted(src.rglob("*")):
            if not f.is_file() or "__tests__" in f.parts or f.name.endswith((".test.ts", ".spec.ts")):
                continue
            rel = f"{dst_rel}/{f.relative_to(src).as_posix()}"
            if any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in PROJECTED_PATHS):
                continue
            dst = root / rel
            if src_name in ENGINE_DIRS_WHERE_PRESENT and not dst.is_file():
                continue
            data = f.read_bytes()
            try:
                if dst.read_bytes() == data:
                    continue
            except OSError:
                pass
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dst)
            changed.append(rel)
    foundation = Path(__file__).resolve().parents[2] / "templates" / "app-foundation"
    for rel, always in SIGN_IN_FILES:
        src, dst = foundation / rel, root / rel
        if not src.is_file() or (not always and not dst.is_file()):
            continue
        try:
            if dst.read_bytes() == src.read_bytes():
                continue
        except OSError:
            pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        changed.append(rel)
    # THE DATABASE SCRIPTS ARE THE PLATFORM'S TOO: how a schema change keeps
    # the rows, and the check that it landed.
    # THE SIGNUP ROUTE IS THE PLATFORM'S. Its account-type literal is the
    # app's (interpolated at build from the definition), so the current
    # template is interpolated the same way before comparing — an app with
    # account types is not rewritten every turn, and never loses them.
    signup = SIGNUP_ROUTE
    src, dst = foundation / signup, root / signup
    if src.is_file() and dst.is_file():
        try:
            text = _signup_route_text(src.read_text("utf-8"), root, doc)
            if dst.read_text("utf-8") != text:
                dst.write_text(text, "utf-8")
                changed.append(signup)
        except Exception:  # noqa: BLE001 — a refresh that cannot read the definition leaves the route alone
            logger.debug("[engine] the signup route could not be refreshed", exc_info=True)
    # THE SEED'S BOOKKEEPING IS NOT THE SCHEMA'S. An app whose filter predates
    # the import log saw it as an unknown table at the next push that added
    # one, asked "created or renamed?", and could not be published (kkb5mzo3).
    config = root / "drizzle.config.ts"
    try:
        text = config.read_text("utf-8") if config.is_file() else ""
        if 'tablesFilter: ["!_forge_seed_meta"]' in text:
            config.write_text(text.replace('tablesFilter: ["!_forge_seed_meta"]',
                                           'tablesFilter: ["!_forge_seed_meta", "!_forge_import_log"]'), "utf-8")
            changed.append("drizzle.config.ts")
    except OSError:
        logger.debug("[engine] the drizzle config could not be widened", exc_info=True)
    for rel in DB_SCRIPTS:
        src, dst = foundation / rel, root / rel
        if not src.is_file() or not (root / "drizzle.config.ts").is_file():
            continue                      # an app with no database runs none of them
        try:
            if dst.read_bytes() == src.read_bytes():
                continue
        except OSError:
            pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        changed.append(rel)
    for rel in ENGINE_FOUNDATION_FILES:
        src, dst = foundation / rel, root / rel
        if not src.is_file() or not dst.is_file() or dst.read_bytes() == src.read_bytes():
            continue
        if rel == USER_SCHEMA:
            # THE USERS TABLE IS MERGED, NEVER COPIED OVER. A build writes the
            # app's own User columns (a role, profile fields) into it beside the
            # foundation's; the template's file over it took them away, and the
            # next publish's push would have dropped them from the database.
            from services.schema_builder import merge_user_schema
            text = merge_user_schema(dst.read_text("utf-8"))
            if dst.read_text("utf-8") != text:
                dst.write_text(text, "utf-8")
                changed.append(rel)
            continue
        shutil.copyfile(src, dst)
        changed.append(rel)
    if (root / "src" / "auth.ts").is_file() or (root / DATA_ROUTE).is_file():
        for rel in API_KEY_FILES:
            src, dst = foundation / rel, root / rel
            if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changed.append(rel)
    if (root / "src" / "auth.ts").is_file():
        for rel in AUTH_FOUNDATION_FILES:
            src, dst = foundation / rel, root / rel
            if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changed.append(rel)
        for tmpl, rel in AUTH_APP_FILES:
            src, dst = _TEMPLATE_DIR / tmpl, root / rel
            if src.is_file() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                changed.append(rel)
    # AN APP PEOPLE SIGN IN TO, read from its definition when there is one: the
    # sign-in file is written later in the same sync, and waiting for it put
    # these files (and the token table's line in the schema barrel) a sync
    # behind, so a second sync was never "already matches".
    if doc is not None:
        security = doc.get("security") if isinstance(doc.get("security"), dict) else {}
        signs_in = str(security.get("authentication") or "").lower() != "none" \
            and (root / "package.json").is_file()
    else:
        signs_in = (root / "src" / "auth.ts").is_file()
    if signs_in:
        # The password reset imports the password rules (lib/password-rules.ts).
        # (which reads a role's own rules, lib/sign-in-rules.ts).
        for rel in ("src/lib/password-rules.ts", "src/lib/sign-in-rules.ts"):
            rules_src, rules_dst = foundation / rel, root / rel
            if rules_src.is_file() and not rules_dst.exists():
                rules_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(rules_src, rules_dst)
                changed.append(rel)
        # A SESSION'S LIMITS, IN THE BROWSER: where a role's rule ends a session
        # idle or after so many hours, the app's providers mount the SDK's timer.
        if mount_session_limits(root, doc):
            changed.append(PROVIDERS)
        for tmpl, rel in AUTH_ROUTES + tuple(r for r in AUTH_ROUTES_WHERE_PRESENT if (root / r[1]).is_file()):
            src, dst = _TEMPLATE_DIR / tmpl, root / rel
            try:
                if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
                    continue
            except OSError:
                pass
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changed.append(rel)
        for rel in MCP_FILES:
            src, dst = foundation / rel, root / rel
            try:
                if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
                    continue
            except OSError:
                pass
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            changed.append(rel)
        catalog = root / "src" / "lib" / "mcp" / "catalog.json"
        try:
            before = catalog.read_text("utf-8") if catalog.is_file() else None
            if doc is not None:
                from services.blueprint.app_mcp import project_app_mcp
                project_app_mcp(doc, root)
            elif before is None:
                shutil.copyfile(foundation / "src" / "lib" / "mcp" / "catalog.json", catalog)
            if catalog.read_text("utf-8") != before:
                changed.append("src/lib/mcp/catalog.json")
        except Exception:  # noqa: BLE001 — the route serves an empty catalogue rather than none
            logger.debug("[engine] the MCP catalogue could not be written", exc_info=True)
    for tmpl, rel in RUNTIME_FILES:
        src, dst = _TEMPLATE_DIR / tmpl, root / rel
        if not src.is_file() or not dst.is_file() or dst.read_bytes() == src.read_bytes():
            continue
        shutil.copyfile(src, dst)
        changed.append(rel)
    # MEWS PROPERTIES. The library wherever the workflow runtime is (it imports
    # it); the table, routes and page where people sign in and the app has what
    # the routes read (the admin role, the platform roles).
    mews_wanted: list[tuple[str, str]] = []
    if (root / "src" / "lib" / "workflows").is_dir():
        mews_wanted.append(MEWS_LIB)
    if signs_in and (root / "src" / "lib" / "account.ts").is_file() and (root / "src" / "lib" / "tenancy.ts").is_file():
        mews_wanted += MEWS_FILES
    for tmpl, rel in mews_wanted:
        src, dst = _TEMPLATE_DIR / tmpl, root / rel
        try:
            if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
                continue
        except OSError:
            pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        changed.append(rel)
    # A property's token is sealed with the app's key; an app built before the
    # key was written into an existing `.env.local` has none (gvrhwft9).
    if len(mews_wanted) > 1:
        from services.runtime_injector import ensure_sensitive_key
        if ensure_sensitive_key(root / ".env.local"):
            changed.append(".env.local")
    # THE PAYMENT FILES AND THE APP'S PAYMENTS CONFIG, the platform's: the
    # routes and pages a gateway sends people back to, and what the owner
    # chose (`services.payments.app_payments`).
    if (root / "package.json").is_file():
        try:
            from services.payments.app_payments import install_runtime as _install_payments
            changed += _install_payments(root, doc)
        except Exception:  # noqa: BLE001 — the rest of the sync stands
            logger.exception("[engine] the payment files could not be refreshed")
    # THE WORKFLOW ROUTES ARE WRITTEN BY CODE, not copied from a file, so the
    # lists above never carried them: an app kept the route it was built with.
    # TCommerce's kept one that gave a signed-out shopper no guest token, so the
    # bag they filled was never theirs to read (2026-10-06). Written out fresh
    # in a scratch folder; copied in where the app has the route and it moved.
    import tempfile
    from services.runtime_injector import _generate_workflow_api_route
    with tempfile.TemporaryDirectory() as scratch:
        _generate_workflow_api_route(Path(scratch))
        for rel in WORKFLOW_ROUTES:
            src, dst = Path(scratch) / rel, root / rel
            if not src.is_file() or not dst.is_file() or dst.read_bytes() == src.read_bytes():
                continue
            shutil.copyfile(src, dst)
            changed.append(rel)
    # THE DATA API ROUTE IS THE PLATFORM'S TOO, and written by code: the
    # template with the app's own schema files imported. An app kept the route
    # it was built with, so a door the platform added (the application's own
    # access hook, 2026-12-08) never reached it. Written where the app has the
    # route and it moved.
    from services.runtime_injector import data_api_route_text, place_app_hooks
    dst = root / DATA_ROUTE
    if dst.is_file():
        try:
            text = data_api_route_text(root)
            if text is not None and dst.read_text("utf-8") != text:
                dst.write_text(text, "utf-8")
                changed.append(DATA_ROUTE)
        except Exception:  # noqa: BLE001 — the rest of the refresh stands
            logger.warning("[engine] the data API route could not be refreshed for %s", root, exc_info=True)
        # WHAT THE ROUTE IMPORTS beside the engine, where an older app lacks it.
        from services.runtime_injector import ensure_data_route_imports
        changed += ensure_data_route_imports(root)
    # THE APPLICATION'S SEAMS: the engine and the routes above call them, so an
    # app without them gets the platform's default — and an app WITH them keeps
    # its own, always.
    if (root / "src" / "lib" / "workflows").is_dir() or dst.is_file():
        changed += place_app_hooks(root)
    # THE PERMISSION MATRIX IS IMPORTED BY WHAT THIS COPIES: sign-in, the SDK,
    # the data route and the engine's step guards all read
    # `src/lib/permissions.ts`, which the projection writes. An app brought
    # current before its next projection gets the empty one — nothing decided,
    # nothing refused — rather than a build that cannot resolve it.
    if (root / "src").is_dir():
        from services.runtime_injector import ensure_permissions_module
        changed += ensure_permissions_module(root)
    changed += place_key_door(root)
    if doc is not None:
        from services.blueprint.ui_engineer import ensure_sdk
        before = _fingerprint(root)
        ensure_sdk(doc, root)
        after = _fingerprint(root)
        changed += sorted(k for k in after if k.startswith("src/sdk/") and before.get(k) != after[k])
        # After the SDK: the platform's pages import `@/sdk/i18n` and `@/sdk/words`.
        changed += refresh_platform_pages(root, doc)
    if complete:
        changed += complete_imports(root)
        changed += place_file_links(root)
    # Last, once the sync has written what it writes: the schema directory may
    # be made earlier in this same sync, and a table written a sync behind made
    # a second sync never "already matches".
    if (root / "src" / "lib" / "workflows").is_dir() and (root / "src" / "db" / "schema").is_dir():
        src, dst = _TEMPLATE_DIR / MAIL_TOKENS_SCHEMA[0], root / MAIL_TOKENS_SCHEMA[1]
        if src.is_file() and not (dst.is_file() and dst.read_bytes() == src.read_bytes()):
            shutil.copyfile(src, dst)
            changed.append(MAIL_TOKENS_SCHEMA[1])
    # THE OWNER'S EMAIL DESIGN, which the engine's `send_email` imports
    # (`@/contracts/email-design`): an app built before the designer existed
    # has no such file, and its engine would not compile without one.
    if (root / "src" / "lib" / "workflows").is_dir():
        try:
            from services.emails.design import project_emails
            if doc is not None:
                changed += list(project_emails(doc, root).get("files") or [])
            elif not (root / "src" / "contracts" / "email-design.ts").is_file():
                changed += list(project_emails({}, root).get("files") or [])
        except Exception:  # noqa: BLE001 — never a reason to lose the refresh
            logger.warning("[engine] the email design could not be written for %s", root, exc_info=True)
    if changed:
        logger.info("[engine] %s: %d engine file(s) brought up to the platform's: %s",
                    root, len(changed), ", ".join(changed[:8]))
    # THE APP'S OWN PATCHES OUTLIVE A REFRESH (`file_edit`): put back, or
    # retired where the platform now has the fix. Settled here unless a caller
    # that asked first settles once after everything it writes.
    put_back(root.parent, check=not _CHECKED.get())
    return changed


#: THE PLATFORM'S OWN PAGES, copied into an app when it is first built and, until
#: now, never again: a fix to one (a sentence translated whole, review of #98)
#: reached only apps built after it. Kept current where the app's copy is the
#: platform's AS IT WAS WRITTEN — its text, with the app's name put back as the
#: placeholder the build fills, is one of the versions below — so a page the app
#: or Smith changed is never written over. A test holds the current template's
#: checksum here: a change to one of these pages adds its new version.
_FOUNDATION_DIR = Path(__file__).resolve().parents[2] / "templates" / "app-foundation"
PLATFORM_PAGES: dict[str, tuple[str, ...]] = {
    "src/app/install/page.tsx": (
        "6cf507213f1c8ab3c24d0c52567389030bf32b76",
        "0153328500a1f667d1653ffcb7853a483f745d80",
    ),
    "src/app/reset-password/page.tsx": (
        "ff7a9efe7c8fabf0df352e5d1a1b8ee7bd1b8e79",
        "57ef708d30c4d321e0341bd16a78b35aabafb588",
        "5daa73fbaed00cec7d4abc91bcbd531211c0962c",
    ),
    "src/app/set-password/page.tsx": (
        "4893c84e5033fe7a09ac59c0d34c246090e82c6a",
        "5d6dec1eb13e18d0ba60836299094468c085698d",
        "9c24a5a1b86d96dfa068f2e687d62e0211d92cfc",
        "a932f9975e50e284b583ee7e62baeb3a758154a2",
    ),
    "src/app/offline/page.tsx": (
        "0e2bf2f8d8772ab7f85b486c123d0006f835d7cf",
    ),
}


def _page_checksum(text: str) -> str:
    import hashlib
    import re as _re
    return hashlib.sha1(_re.sub(r'const APP_NAME = "[^"\n]*";', 'const APP_NAME = "__APP_NAME__";', text)
                        .encode("utf-8")).hexdigest()


def refresh_platform_pages(app_root: str | Path, doc: dict | None = None) -> list[str]:
    """The platform's pages in an app brought up to the platform's, where the
    app's copy is one the platform wrote; the app's name kept as it was."""
    import re as _re
    root = Path(app_root)
    changed: list[str] = []
    for rel, versions in PLATFORM_PAGES.items():
        src, dst = _FOUNDATION_DIR / rel, root / rel
        if not (src.is_file() and dst.is_file()):
            continue                                    # never added here: a build decides which pages an app has
        try:
            have = dst.read_text("utf-8")
            if _page_checksum(have) not in versions:
                continue                                # the app's own page now
            m = _re.search(r'const APP_NAME = ("[^"\n]*");', have)
            text = src.read_text("utf-8")
            if m:
                text = text.replace('const APP_NAME = "__APP_NAME__";', f"const APP_NAME = {m.group(1)};")
            if text != have:
                dst.write_text(text, "utf-8")
                changed.append(rel)
        except (OSError, UnicodeDecodeError):
            logger.warning("[engine] the platform page %s could not be refreshed for %s", rel, root, exc_info=True)
    # WHAT THE PAGES NOW IMPORT comes with them (`@/lib/api-path`, `@/lib/password-rules`, `@/sdk/i18n` in an app
    # built before them): a refresh that does not complete the whole tree (`complete=False`, the Data Studio door)
    # would otherwise leave a page its app cannot compile. Only from the pages written, not the whole tree.
    if changed:
        changed += complete_imports(root, files=[root / rel for rel in changed])
    return changed


#: The app's frame — the platform's, not the app's: no agent writes these and
#: no projection does; the Blueprint reaches them through `shell.json`,
#: `design-dna.json` and the tokens they read. An app built before a frame
#: change (a new chrome, the language switch) kept the old frame for good, so
#: a shell the definition now asked for had no frame able to draw it.
FRAME_FILES: tuple[str, ...] = (
    "src/app/(dashboard)/layout.tsx", "src/app/(dashboard)/NotificationBell.tsx",
    "src/app/(dashboard)/AccountMenu.tsx", "src/app/(dashboard)/MobileNav.tsx",
    "src/app/(dashboard)/MobileTabBar.tsx", "src/app/(dashboard)/PersonaChrome.tsx",
    "src/app/(dashboard)/RouteBreadcrumb.tsx", "src/app/(dashboard)/PlanPrompt.tsx",
    # The account menu and the bell open in it, placed against the window (2026-12-04).
    "src/app/(dashboard)/AnchoredPanel.tsx", "src/app/(dashboard)/anchorPlace.ts",
    # The layout imports these two siblings; without them its refreshed copy
    # has a dangling import and every dashboard route 500s with "module not
    # found". OrgSwitcher (tenancy) and OutsideOrganisation (an app answering
    # at another organisation's address) arrived with the layout that imports
    # them, but were not listed here, so a turn wrote the import and not the
    # file (pcn4owv7, forge-v3, 2026-10-15).
    "src/app/(dashboard)/OrgSwitcher.tsx", "src/app/(dashboard)/OutsideOrganisation.tsx",
    # What the application says in its shell (`app-hooks/shell.ts`), which the layout imports.
    "src/app/(dashboard)/AppSay.tsx",
    "src/components/PublicPageFrame.tsx", "src/components/PublicNavLinks.tsx",
    "src/components/AppNavigator.tsx",
    # Every coded page's `loading.tsx` imports it (`app_sdk.loading_module`). It
    # came only with a build's scaffold or an import completion, and a page
    # Smith writes later (`project_code_pages`, straight from a page edit)
    # completes no imports: an app that had no coded page when its catch-up ran
    # got one whose loading file imported a component it did not have, and that
    # route was "Module not found" (PR #34 review). Written with the frame, it
    # is always there.
    "src/components/PageSkeleton.tsx",
    # A drawn shell's generated menu calls `startNav` from it (the loading bar), so it goes with the frame.
    "src/components/NavProgress.tsx",
)


def frame_template(app_root: str | Path, doc: dict, rel: str) -> str | None:
    """The platform's version of a frame file, filled as a build fills it."""
    from services.runtime_injector import _resolve_app_name

    src = Path(__file__).resolve().parents[2] / "templates" / "app-foundation" / rel
    if not src.is_file():
        return None
    app = doc.get("application") or {}
    return src.read_text("utf-8").replace(
        "__APP_NAME__", _resolve_app_name(Path(app_root), app.get("name"), app.get("domain")))


def owned_frame(doc: dict) -> dict[str, str]:
    """`{file: code}` — the frame files this application owns (`frameCode`)."""
    return {str(r.get("file")): str(r.get("code") or "") for r in doc.get("frameCode") or []
            if isinstance(r, dict) and r.get("file") and r.get("code")}


def refresh_frame(app_root: str | Path, doc: dict, *, complete: bool = True) -> list[str]:
    """The app's frame written out: each file the application owns from its
    `frameCode` row, every other one as the platform's current version, filled
    as a build fills it (`__APP_NAME__`). Written only where the file differs,
    so a current app is untouched. Returns what changed."""
    root = Path(app_root)
    owned = owned_frame(doc)
    changed: list[str] = []
    for rel in FRAME_FILES:
        text = owned.get(rel) or frame_template(root, doc, rel)
        if text is None:
            continue
        dst = root / rel
        try:
            if dst.read_text("utf-8") == text:
                continue
        except OSError:
            pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, "utf-8")
        changed.append(rel)
    return changed + (complete_imports(root) if complete else [])


#: Platform modules an app keeps somewhere other than where
#: `templates/app-foundation/src` has them: `@/<module>` -> its template under
#: `templates/runtime` (`runtime_injector` copies the same ones on a build).
def _runtime_modules() -> dict[str, str]:
    mods = {"lib/push": "push.ts", "lib/expo-push": "expo-push.ts", "lib/ownership-roles": "ownership-roles.ts",
            "db/schema/_forge_push_subscriptions": "db/forge-push-subscriptions.schema.ts",
            "db/schema/_forge_device_tokens": "db/forge-device-tokens.schema.ts"}
    for tmpl, dst in RUNTIME_FILES + (MEWS_LIB, MEWS_FILES[0]):
        mods.setdefault(dst.removeprefix("src/").rsplit(".", 1)[0], tmpl)
    return mods


_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*)["'](@/|\.\.?/)([^"'\s]*)["']""")
#: A template still holding a build's placeholders is filled by the build, not here.
_UNFILLED = re.compile(r"__[A-Z][A-Z_]+__")
_EXTS = ("", ".ts", ".tsx", "/index.ts", "/index.tsx", ".json")


def _resolves(src: Path, mod: str) -> bool:
    return any(Path(f"{src / mod}{ext}").is_file() for ext in _EXTS)


def _platform_source(mod: str) -> tuple[str, str] | None:
    """`(content, path under src/)` for a platform module, or None."""
    from services.runtime_injector import _TEMPLATE_DIR, AUDIT_POLICY_NONE, TENANCY_POLICY_NONE

    # A policy the projection writes from the Blueprint: "none" until it does.
    stubs = {"lib/audit-policy": AUDIT_POLICY_NONE, "lib/tenancy-policy": TENANCY_POLICY_NONE}
    if mod in stubs:
        return stubs[mod], f"{mod}.ts"
    foundation = Path(__file__).resolve().parents[2] / "templates" / "app-foundation" / "src"
    for ext in _EXTS:
        cand = Path(f"{foundation / mod}{ext}")
        if cand.is_file():
            return cand.read_text("utf-8", errors="replace"), cand.relative_to(foundation).as_posix()
    tmpl = _runtime_modules().get(mod)
    if tmpl and (_TEMPLATE_DIR / tmpl).is_file():
        return (_TEMPLATE_DIR / tmpl).read_text("utf-8", errors="replace"), f"{mod}{Path(tmpl).suffix}"
    # `src/lib/<x>` is where an app keeps the runtime's `<x>` (`inject_runtime`).
    if mod.startswith("lib/"):
        for ext in (".ts", ".tsx"):
            cand = _TEMPLATE_DIR / f"{mod[4:]}{ext}"
            if cand.is_file():
                return cand.read_text("utf-8", errors="replace"), f"{mod}{ext}"
    return None


def complete_imports(app_root: str | Path, files: list[Path] | None = None) -> list[str]:
    """Every platform module the app imports and does not have, written from
    the platform's template. Returns the paths it wrote.

    A refresh brings a platform file current, and the current file can import
    one the app was built before: Task Board's refreshed `NotificationBell`
    imported `@/lib/api-path`, its workflow engine `@/lib/push`, and neither
    had ever been written into it — the dev server answered every page and
    every API call with "Module not found" (2026-10-14). The files the
    refresh carries are copied only where the app has them; what they need
    has to come with them. Only a MISSING file is written (nothing the app
    has is replaced), only from the platform's own templates, and what it
    imports in turn is completed too. An import of something the platform
    does not ship is left alone — that is the app's own code to answer for.
    `files`: start from these (what was just written) instead of walking the whole tree."""
    root = Path(app_root)
    src = root / "src"
    if not src.is_dir():
        return []
    written: list[str] = []
    looked: set[str] = set()
    queue = [Path(f) for f in files] if files is not None else [
        f for f in src.rglob("*") if f.suffix in (".ts", ".tsx") and f.is_file() and not any(part in _SKIP for part in f.parts)]
    while queue:
        f = queue.pop()
        try:
            text = f.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for lead, spec in _IMPORT.findall(text):
            if lead == "@/":
                mod = spec
            else:                     # beside the importing file: the frame's own parts
                mod = os.path.normpath(os.path.join(f.parent.relative_to(src).as_posix(), lead + spec))
                if mod.startswith(".."):
                    continue
            if mod in looked:
                continue
            looked.add(mod)
            if _resolves(src, mod):
                continue
            found = _platform_source(mod)
            if found is None or _UNFILLED.search(found[0]):
                continue
            text_of, rel = found
            dst = src / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text_of, "utf-8")
            written.append(f"src/{rel}")
            queue.append(dst)
    if written:
        logger.info("[engine] %s: %d platform file(s) the app imported and lacked: %s",
                    root, len(written), ", ".join(written))
    return written


#: What an app is written out by: the projections and the files they copy.
#: A change to any of these is a platform change an existing app has not had.
# This file too: what it refreshes is part of what writes an app out, and a
# file added to its lists reached no app already stamped current (60v142ju).
_PLATFORM_SOURCES = ("services/blueprint", "services/smith/reproject.py", "services/smith/sync_app.py",
                     "templates/runtime", "templates/app-foundation/src",
                     # what writes the data and workflow routes (`_generate_*_route`)
                     "services/runtime_injector.py", "templates/data-api-route.ts")
_STAMP: dict[str, str] = {}
STAMP_FILE = "platform-stamp"


def platform_stamp() -> str:
    """A fingerprint of the code that writes an application out — computed
    once per process, since it changes only when the platform is deployed."""
    if "v" not in _STAMP:
        backend = Path(__file__).resolve().parents[2]
        h = hashlib.sha1()
        for rel in _PLATFORM_SOURCES:
            base = backend / rel
            files = [base] if base.is_file() else sorted(
                f for f in base.rglob("*") if f.is_file() and "__pycache__" not in f.parts)
            for f in files:
                h.update(str(f.relative_to(backend)).encode())
                try:
                    h.update(f.read_bytes())
                except OSError:
                    continue
        _STAMP["v"] = h.hexdigest()[:16]
    return _STAMP["v"]


def catch_up(output_dir: str | Path) -> list[str]:
    """The application written out again when the platform that writes it has
    changed since it was last written: the files that moved, or [].

    A fix to a projection reached only the apps built after it. F&B's
    definition sent its administrator to the back office; its `account.ts`
    had been projected before the projection wrote each role's landing, so
    the administrator landed on the customers' menu, and the turn spent
    twelve steps trying to edit a generated file by hand (2026-10-01). The
    platform's own fixes are the platform's to deliver: once per platform
    version, at the start of the next turn, before anyone reads anything.

    AN APP KEPT BY HAND IS NOT CAUGHT UP (`learning.events.kept_by_hand`). Its
    files are the ones its keepers made and published; catching it up wrote the
    engine, the SDK and the platform's pages over them the next time anyone
    spoke to Smith about it, or saved one of its rules. Its stamp is left as it
    is, so the day the marker goes the app catches up as any other. A publish
    still brings it to the current platform (`vercel_provider`), as its keepers
    expect."""
    out = Path(output_dir)
    app_root = out / "app"
    stamp_path = out / ".forge" / STAMP_FILE
    if not (app_root / "package.json").is_file() or not (out / ".forge" / "blueprint" / "current.json").is_file():
        return []
    from services.learning.events import kept_by_hand
    kept = kept_by_hand(out)
    if kept:
        logger.info("[catch-up] %s: not written out for platform %s: %s", out, platform_stamp(), kept)
        return []
    stamp = platform_stamp()
    try:
        if stamp_path.read_text("utf-8").strip() == stamp:
            return []
    except OSError:
        pass
    from services.blueprint.service import BlueprintService
    done = sync(BlueprintService.load(output_dir=str(out)), str(app_root))
    stamp_path.write_text(stamp, "utf-8")
    moved = done["changed"] + done["added"] + done["removed"]
    if moved:
        logger.info("[catch-up] %s: written out for platform %s, %d file(s) moved: %s",
                    out, stamp, len(moved), ", ".join(moved[:8]))
    return moved


def _refresh_platform_part(root: Path, doc: dict, *, kept_files: bool = True) -> None:
    """The platform's files of a sync: the engine, the frame, what they import."""
    from services.learning.events import files_kept_by_hand
    with (files_kept_by_hand(root) if kept_files else contextlib.nullcontext()):
        # The import completion walks the whole source tree; run it once here, not
        # once inside each of the two refreshes, which doubled the walk every sync.
        refresh_engine(root, doc, complete=False)
        refresh_frame(root, doc, complete=False)
        complete_imports(root)
        place_file_links(root)


def sync(svc: Any, app_root: str) -> dict:
    """Write every projection from `svc.doc`; what changed, added and went."""
    from services.smith.reproject import everything

    from services.blueprint.schema_push import push_now

    from services.learning.events import files_kept_by_hand

    root = Path(app_root)
    # AN APP KEPT BY HAND whose own edits the platform's new files would not take is refused here, before anything
    # is written (`hold_edits`): the platform's files of the whole refresh, frame included, are tried first.
    hold_edits(root, lambda r: _refresh_platform_part(r, svc.doc))
    before = _fingerprint(root)
    # A FILE KEPT BY HAND STAYS AS THE PERSON MADE IT (`learning.events.files_kept_by_hand`): one changed in the
    # app's own repository and brought in was written over by the next catch-up, as if the change had never come.
    with edits_checked(), files_kept_by_hand(root):
        _refresh_platform_part(root, svc.doc, kept_files=False)
        everything(svc, app_root)
    after = _fingerprint(root)
    changed = sorted(k for k in after if k in before and before[k] != after[k])
    added = sorted(k for k in after if k not in before)
    removed = sorted(k for k in before if k not in after)
    # THE DATABASE IS PART OF THE APPLICATION TOO. A record added before its
    # table could be created (Test2's Area) is in the schema files and not in
    # the database; bringing the app in step brings that in step as well.
    # The app's edits back over everything written above, and, for an app kept by hand, every one of them in its
    # file — before its database is touched.
    put_back(root.parent, check=True)
    pushed = push_now(root)
    try:
        (root.parent / ".forge" / STAMP_FILE).write_text(platform_stamp(), "utf-8")
    except OSError:
        pass
    return {"changed": changed, "added": added, "removed": removed,
            "database": "in step" if pushed["applied"] else pushed["reason"]}


def summary_of(out: dict) -> str:
    moved = out["changed"] + out["added"] + out["removed"]
    db = out.get("database") or ""
    db_line = (" Its database schema is in step too." if db == "in step"
               else f" The database schema could not be brought in step now: {db}." if db else "")
    if not moved:
        return ("The application already matches its definition — nothing was out of step." + db_line
                + " If something still looks wrong, tell me what you see and where.")
    head = ", ".join(moved[:6]) + (f" and {len(moved) - 6} more" if len(moved) > 6 else "")
    return (f"The application was out of step with its definition, so I wrote it out again from "
            f"what it says: {len(moved)} file(s) brought back in line ({head}).{db_line} Reload the "
            f"preview to see it.")


def run(output_dir: str, *, reasoning: Any = None) -> dict:
    """The seam envelope: `{applied, diff_summary, edited_paths, reason}`."""
    from services.blueprint.service import BlueprintService
    from services.llm_client import tell
    from services.smith.file_edit import EditsNoLongerFit

    app_root = Path(output_dir) / "app"
    if not (app_root / "package.json").is_file():
        return {"applied": False, "edited_paths": [],
                "reason": "The application has not been built yet, so there is nothing to bring in step."}
    try:
        svc = BlueprintService.load(output_dir=output_dir)
        tell(reasoning, "Writing the application out again from its definition.", "step")
        out = sync(svc, str(app_root))
    except EditsNoLongerFit as exc:
        return {"applied": False, "edited_paths": [], "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a tool degrades, it does not crash
        logger.exception("[sync_app] %s", output_dir)
        return {"applied": False, "edited_paths": [], "reason": f"{type(exc).__name__}: {exc}"}
    moved = out["changed"] + out["added"] + out["removed"]
    return {"applied": True, "edited_paths": moved, "diff_summary": summary_of(out), **out}


__all__ = ["ENGINE_DIRS", "FRAME_FILES", "catch_up", "complete_imports", "edits_checked", "frame_template", "hold_edits",
           "owned_frame", "planned_texts", "put_back", "refresh_frame", "settle_edits", "platform_stamp", "refresh_engine", "run", "summary_of", "sync"]
