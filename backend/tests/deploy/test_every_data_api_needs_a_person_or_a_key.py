"""EVERY DATA API ANSWERS A SIGNED-IN PERSON OR A PLATFORM KEY (2026-12-16).

DITANS Test answered `GET /api/data/jobs` to anyone: 39 jobs, drafts and six
confidential ones among them, with agency fees and the manager's brief. A
"public resource" opened the whole table to signed-out callers. Now the data,
read and workflow APIs answer a signed-in person, or another system holding a
key the platform issued for the app (acting as the role it was made for), and
nobody else; public pages read on the server. A signed-out visitor still runs
the processes a public page offers them (a sign-up, an invitation answer).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import types
import uuid
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
TEMPLATES = BACKEND / "templates"
FOUNDATION = TEMPLATES / "app-foundation"


def test_the_key_check_itself_runs_as_shipped():
    out = subprocess.run(["node", "--experimental-strip-types", "--no-warnings",
                          str(TEMPLATES / "runtime/__tests__/a-call-is-a-person-or-a-key.test.mts")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr[-1500:]


def test_the_data_route_reads_for_nobody_unidentified():
    route = (TEMPLATES / "data-api-route.ts").read_text()
    assert "PUBLIC_RESOURCES" not in route and "isPublicResource" not in route
    # GET, POST, PUT and DELETE each ask who is calling and refuse nobody.
    assert route.count("const caller = await callerOf(request);") == 4
    assert route.count("if (!caller.user) return unauthorised(caller);") == 4
    assert 'import { auth } from "@/auth"' not in route


def test_the_read_route_reads_for_nobody_unidentified_but_says_who_they_are():
    route = (FOUNDATION / "src/app/api/read/[op]/route.ts").read_text()
    body = route[route.index("function mayRead"):route.index("async function appRefused")]
    assert body.index("if (!user) return false;") < body.index("if (access.anyone) return true;")
    assert 'if (!caller.user && op !== "me") return unauthorised(caller);' in route
    assert "asCaller(caller.user!" in route          # a key's read is scoped to its role by the SDK


def test_the_server_sdk_reads_as_the_key_on_a_key_call():
    sdk = (FOUNDATION / "src/sdk/server.ts").read_text()
    assert 'import { actingUser } from "@/lib/api-keys";' in sdk
    assert "await auth()" not in sdk


def test_a_signed_out_caller_runs_only_what_a_public_page_offers(tmp_path):
    from services.runtime_injector import _fix_hallucinated_workflow_routes, _generate_workflow_api_route
    _generate_workflow_api_route(tmp_path)
    route = (tmp_path / "src/app/api/workflows/[id]/execute/route.ts").read_text()
    assert 'if (caller.via === "bad-key") return unauthorised(caller) as NextResponse;' in route
    assert ': Boolean(allowed?.includes("*"));' in route
    assert "if (!user?.id) return unauthorised(caller) as NextResponse;" in route
    event = (tmp_path / "src/app/api/workflows/event/[event]/route.ts").read_text()
    assert "if (!caller.user) return unauthorised(caller) as NextResponse;" in event
    trigger = tmp_path / "src/app/api/workflows/trigger/route.ts"
    trigger.parent.mkdir(parents=True, exist_ok=True)
    trigger.write_text('import { getWorkflowEngine } from "@/lib/workflows/engine";')
    _fix_hallucinated_workflow_routes(tmp_path)
    assert ': Boolean(allowed?.includes("*"));' in trigger.read_text()


def test_the_middleware_lets_a_keyed_call_on_to_the_route_that_checks_it(tmp_path):
    from services.blueprint.projection import project_middleware
    project_middleware({"pages": [{"id": "PAGE-001", "route": "/", "access": "authenticated"}]}, tmp_path)
    mw = (tmp_path / "src/middleware.ts").read_text()
    assert "const KEY_APIS = /^\\/api\\/(?:data|read|workflows|feeds)(?:\\/|$)/;" in mw
    keyed = mw.index("if (!token && KEY_APIS.test(path) && carriesKey(req)) return NextResponse.next();")
    assert keyed < mw.index('if (!token && isApi(path)) return refuse(401')


def test_every_app_gets_the_check_and_its_table():
    from services.blueprint.assembly import SCAFFOLD_DEFAULTS
    from services.smith.sync_app import API_KEY_FILES
    for rel in API_KEY_FILES:
        assert (FOUNDATION / rel).is_file(), rel
        assert rel in SCAFFOLD_DEFAULTS, rel
    table = (FOUNDATION / "src/db/schema/_forge_api_keys.ts").read_text()
    assert 'pgTable("_forge_api_keys"' in table and "keyHash" in table and "revokedAt" in table


def test_a_refresh_writes_the_check_into_an_app_that_has_a_data_route(tmp_path):
    from services.smith import sync_app
    (tmp_path / "src/app/api/data/[...path]").mkdir(parents=True)
    (tmp_path / "src/app/api/data/[...path]/route.ts").write_text("// old")
    (tmp_path / "src/auth.ts").write_text("export const auth = async () => null;")
    try:
        sync_app.refresh_engine(tmp_path, None, complete=False)
    except Exception:  # noqa: BLE001 — a bare tree lacks much; the key files come first
        pass
    for rel in sync_app.API_KEY_FILES:
        assert (tmp_path / rel).read_bytes() == (FOUNDATION / rel).read_bytes(), rel


# ── the platform side: keys made, written into the app's database, revoked ──

class _Conn:
    def __init__(self, store: dict):
        self.store = store

    async def execute(self, q, *args):
        if q.startswith("INSERT"):
            key_id, label, role, key_hash, last4 = args
            self.store[str(key_id)] = {"label": label, "role": role, "hash": key_hash, "last4": last4, "revoked": False}
        elif q.startswith("UPDATE"):
            self.store[str(args[0])]["revoked"] = True

    async def fetch(self, q):
        return []

    async def close(self):
        pass


class _Db:
    def __init__(self):
        self.rows = []

    def add(self, row):
        from datetime import datetime, timezone
        row.created_at = datetime.now(timezone.utc)
        self.rows.append(row)

    async def commit(self):
        pass

    async def refresh(self, row):
        pass


def _project(tmp_path: Path):
    (tmp_path / ".forge/blueprint").mkdir(parents=True)
    (tmp_path / ".forge/blueprint/current.json").write_text(json.dumps(
        {"roles": [{"id": "ROLE-001", "name": "Candidate"}, {"id": "ROLE-002", "name": "Recruiter"}]}))
    return types.SimpleNamespace(id=uuid.uuid4(), output_dir=str(tmp_path), org_id=uuid.uuid4())


def test_a_key_is_written_into_its_environment_as_a_digest_and_shown_once(tmp_path, monkeypatch):
    from services.deploy import app_keys
    store: dict = {}
    seen: list = []

    async def url(db, project_id, environment):
        seen.append(environment)
        return f"postgres://{environment}"

    async def connect(u):
        return _Conn(store)

    monkeypatch.setattr(app_keys, "database_url", url)
    monkeypatch.setattr(app_keys, "connect", connect)
    project, db = _project(tmp_path), _Db()
    key, row = asyncio.run(app_keys.create_key(db, project, environment="test", role="Recruiter", label="Payroll sync"))
    assert key.startswith("fk_test_") and len(key) > 40 and seen == ["test"]
    held = store[row["id"]]
    assert held["hash"] == hashlib.sha256(key.encode()).hexdigest() and key not in json.dumps(store)
    assert row["role"] == "Recruiter" and row["last4"] == key[-4:] and "key" not in row
    assert db.rows[0].environment == "test" and db.rows[0].label == "Payroll sync"


def test_a_key_acts_only_as_one_of_the_apps_roles_in_a_known_environment(tmp_path, monkeypatch):
    from services.deploy import app_keys
    project, db = _project(tmp_path), _Db()
    with pytest.raises(app_keys.KeyRefused):
        asyncio.run(app_keys.create_key(db, project, environment="test", role="Admin"))
    with pytest.raises(app_keys.KeyRefused):
        asyncio.run(app_keys.create_key(db, project, environment="staging", role="Recruiter"))
    assert app_keys.app_roles(project.output_dir) == ["Candidate", "Recruiter"]


def test_a_revoke_reaches_the_apps_database_before_the_platform_marks_it(tmp_path, monkeypatch):
    from services.deploy import app_keys
    store: dict = {}

    async def url(db, project_id, environment):
        return "postgres://x"

    async def connect(u):
        return _Conn(store)

    monkeypatch.setattr(app_keys, "database_url", url)
    monkeypatch.setattr(app_keys, "connect", connect)
    project, db = _project(tmp_path), _Db()
    _key, row = asyncio.run(app_keys.create_key(db, project, environment="production", role="Candidate"))

    class _Res:
        def scalar_one_or_none(self):
            return db.rows[0]

    async def execute(stmt):
        return _Res()

    db.execute = execute  # type: ignore[attr-defined]
    out = asyncio.run(app_keys.revoke_key(db, project, uuid.UUID(row["id"])))
    assert store[row["id"]]["revoked"] is True and out["revokedAt"]


def test_the_routes_are_mounted():
    import main
    paths = {getattr(r, "path", "") for r in main.app.routes}
    assert "/api/projects/{project_id}/api-keys" in paths
    assert "/api/projects/{project_id}/api-keys/{key_id}" in paths


def test_an_older_middleware_gets_the_same_door_once(tmp_path):
    """Publishing refreshes the engine, not the middleware: an app projected
    before keys existed answered every keyed call 401 at the edge."""
    from services.blueprint.projection import project_middleware
    from services.smith.sync_app import place_key_door
    fresh = tmp_path / "fresh"
    project_middleware({"pages": [{"id": "PAGE-001", "route": "/", "access": "authenticated"}]}, fresh)
    projected = (fresh / "src/middleware.ts").read_text()
    old = tmp_path / "old"
    (old / "src").mkdir(parents=True)
    start = projected.index("// A SYSTEM CALLING WITH A KEY")
    end = projected.index("const refuse =")
    older = projected[:start] + projected[end:]
    older = older.replace("    if (!token && KEY_APIS.test(path) && carriesKey(req)) return NextResponse.next();\n", "")
    (old / "src/middleware.ts").write_text(older)
    assert place_key_door(old) == ["src/middleware.ts"]
    assert (old / "src/middleware.ts").read_text() == projected
    assert place_key_door(old) == []
