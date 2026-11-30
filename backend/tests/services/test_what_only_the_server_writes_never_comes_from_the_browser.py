"""WHAT ONLY THE SERVER WRITES NEVER COMES FROM THE BROWSER (DITANS, 2026-11-30).

A candidate PUT phoneVerified=true on their own row through /api/data and the
number counted as proved by a code. The data route now drops, from every body
the browser sends (POST and PUT), the fields the app lists in
`src/lib/server-written.ts`; the platform places an empty list where an app has
none and never overwrites the app's own.
"""
from pathlib import Path

from services.runtime_injector import _generate_data_api_route

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"


def _app(tmp_path: Path) -> Path:
    (tmp_path / "src" / "db" / "schema").mkdir(parents=True)
    (tmp_path / "src" / "db" / "schema" / "candidate.ts").write_text("export const candidates = {};\n")
    return tmp_path


def test_the_route_drops_server_written_fields_on_create_and_update(tmp_path):
    app = _app(tmp_path)
    _generate_data_api_route(app)
    route = (app / "src" / "app" / "api" / "data" / "[...path]" / "route.ts").read_text()
    assert 'import { withoutServerWritten } from "@/lib/server-written";' in route
    for op in ("create(entity, body, ctx)", "update(entity, id, body, ctx)"):
        before_call = route.split(op)[0]
        last_parse = before_call.rindex("const body = await request.json();")
        assert "withoutServerWritten(entity, body" in before_call[last_parse:], op


def test_an_app_without_a_list_gets_the_empty_one(tmp_path):
    app = _app(tmp_path)
    _generate_data_api_route(app)
    listed = (app / "src" / "lib" / "server-written.ts").read_text()
    assert "export const SERVER_WRITTEN: Record<string, readonly string[]> = {};" in listed
    assert "export function withoutServerWritten(" in listed


def test_the_apps_own_list_is_never_overwritten(tmp_path):
    app = _app(tmp_path)
    own = app / "src" / "lib" / "server-written.ts"
    own.parent.mkdir(parents=True)
    own.write_text('export const SERVER_WRITTEN = { candidates: ["phoneVerified"] };\n')
    _generate_data_api_route(app)
    assert own.read_text() == 'export const SERVER_WRITTEN = { candidates: ["phoneVerified"] };\n'


def test_the_names_a_route_is_called_by_are_matched_loosely():
    helper = (TEMPLATES / "runtime" / "server-written.ts").read_text()
    # `candidates`, `Candidate` and `candidate` all reach the same table's list.
    assert 'n.toLowerCase().replace(/[^a-z0-9]/g, "")' in helper
    assert '[n, n + "s", n.replace(/s$/, "")]' in helper
