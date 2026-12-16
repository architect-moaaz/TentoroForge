"""THE APPLICATION HAS ITS OWN SAY THROUGH TWO SEAMS (2026-12-08).

Staff switched an automated message off and it went on being sent; a section a
staff role could only view was editable through /api/data. The engine, the
data route and the workflow route are the platform's — rewritten on every
refresh and publish — so the application's decisions live in two files of its
own, `src/lib/app-hooks/messages.ts` (`tuneMessage`) and
`src/lib/app-hooks/access.ts` (`mayUse`), which the platform calls and never
writes over. Its defaults (send as written; let through) go only where an app
has none. The engine's behaviour is run in `run-app-hooks-tests.sh`.
"""
from __future__ import annotations

from pathlib import Path

from services.runtime_injector import (APP_HOOK_FILES, _generate_data_api_route, _generate_workflow_api_route,
                                       data_api_route_text, place_app_hooks)

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
FOUNDATION = TEMPLATES / "app-foundation"
OWN_MESSAGES = "export async function tuneMessage() { return { off: true }; }\n"
OWN_ACCESS = "export async function mayUse() { return { refused: 'no' }; }\n"


def _app(root: Path) -> Path:
    (root / "src" / "db" / "schema").mkdir(parents=True)
    (root / "src" / "db" / "schema" / "candidate.ts").write_text("export const candidates = {};\n")
    (root / "src" / "lib" / "workflows").mkdir(parents=True)
    return root


def test_the_defaults_say_send_as_written_and_let_through():
    messages = (FOUNDATION / "src/lib/app-hooks/messages.ts").read_text("utf-8")
    access = (FOUNDATION / "src/lib/app-hooks/access.ts").read_text("utf-8")
    assert "export async function tuneMessage(ask: MessageAsk): Promise<MessageTuning>" in messages
    assert "return null;" in messages
    assert "export type MessageTuning = { off?: boolean; title?: string; body?: string; subject?: string } | null;" in messages
    assert "export async function mayUse(actor: Actor, ask: AccessAsk): Promise<true | { refused: string }>" in access
    assert "return true;" in access
    assert 'op: "read" | "create" | "update" | "delete"' in access and 'kind: "workflow"; workflowId: string' in access


def test_an_app_without_hooks_gets_the_defaults_and_its_own_are_never_replaced(tmp_path):
    app = _app(tmp_path)
    assert sorted(place_app_hooks(app)) == sorted(APP_HOOK_FILES)
    (app / APP_HOOK_FILES[0]).write_text(OWN_MESSAGES)
    (app / APP_HOOK_FILES[1]).write_text(OWN_ACCESS)
    assert place_app_hooks(app) == []
    assert (app / APP_HOOK_FILES[0]).read_text() == OWN_MESSAGES
    assert (app / APP_HOOK_FILES[1]).read_text() == OWN_ACCESS


def test_a_refresh_supplies_the_hooks_and_keeps_the_apps_own(tmp_path):
    from services.smith.sync_app import refresh_engine
    app = _app(tmp_path / "app")
    changed = refresh_engine(app, None, complete=False)
    for rel in APP_HOOK_FILES:
        assert (app / rel).is_file() and rel in changed, rel
    assert (app / "src/lib/workflows/message-tuning.ts").is_file(), "the engine's side of the seam travels with it"
    (app / APP_HOOK_FILES[0]).write_text(OWN_MESSAGES)
    (app / APP_HOOK_FILES[1]).write_text(OWN_ACCESS)
    again = refresh_engine(app, None, complete=False)
    assert not [r for r in again if "app-hooks" in r]
    assert (app / APP_HOOK_FILES[0]).read_text() == OWN_MESSAGES
    assert (app / APP_HOOK_FILES[1]).read_text() == OWN_ACCESS


def test_an_import_of_a_missing_hook_is_completed_from_the_default(tmp_path):
    from services.smith.sync_app import complete_imports
    app = tmp_path
    (app / "src" / "lib").mkdir(parents=True)
    (app / "src" / "lib" / "x.ts").write_text('const h = await import("@/lib/app-hooks/messages");\n')
    assert complete_imports(app) == ["src/lib/app-hooks/messages.ts"]


def test_a_rebuild_never_copies_the_scaffold_over_the_apps_hooks(tmp_path):
    from services.blueprint.assembly import SCAFFOLD_DEFAULTS, copy_scaffold
    assert set(APP_HOOK_FILES) <= set(SCAFFOLD_DEFAULTS)
    (tmp_path / APP_HOOK_FILES[1]).parent.mkdir(parents=True)
    (tmp_path / APP_HOOK_FILES[1]).write_text(OWN_ACCESS)
    copy_scaffold(tmp_path, project_short_id="abc12345")
    assert (tmp_path / APP_HOOK_FILES[1]).read_text() == OWN_ACCESS
    assert (tmp_path / APP_HOOK_FILES[0]).is_file(), "a missing one is filled"


def test_every_method_of_the_data_route_asks_the_application(tmp_path):
    app = _app(tmp_path)
    _generate_data_api_route(app)
    route = (app / "src/app/api/data/[...path]/route.ts").read_text()
    assert 'await import("@/lib/app-hooks/access")' in route
    assert '{ error: why, code: "APP_REFUSED" }, { status: 403 }' in route
    for method, op in (("GET", "read"), ("POST", "create"), ("PUT", "update"), ("DELETE", "delete")):
        body = route.split(f"export async function {method}(")[1].split("export async function")[0]
        assert f'appRefused(session as any, entity, "{op}")' in body, method
        # after the platform's own role check, before any data is touched
        assert body.index("deniedFor(") < body.index("appRefused(") < body.index("measured(")
    assert "if (!u?.id || !entity) return null;" in route, "a signed-out visitor is never asked about"
    for rel in APP_HOOK_FILES:
        assert (app / rel).is_file(), rel


def test_the_workflow_route_asks_the_application_by_slug_and_blueprint_id(tmp_path):
    _generate_workflow_api_route(tmp_path)
    route = (tmp_path / "src/app/api/workflows/[id]/execute/route.ts").read_text()
    assert 'await import("@/lib/app-hooks/access")' in route
    assert '{ kind: "workflow", workflowId: String(def?.id ?? id), flowId:' in route
    assert route.index("if (!admitted)") < route.index("hooks.mayUse(") < route.index("let taskId = body.taskId;")
    assert '{ error: why, code: "APP_REFUSED" }, { status: 403 }' in route
    assert "if (user?.id) {" in route.split("hooks.mayUse(")[0][-1500:], "only for a signed-in person"


def test_a_refresh_brings_an_apps_data_route_current_and_leaves_a_current_one_alone(tmp_path):
    from services.smith.sync_app import DATA_ROUTE, refresh_engine
    app = _app(tmp_path / "app")
    (app / DATA_ROUTE).parent.mkdir(parents=True)
    (app / DATA_ROUTE).write_text("// the route this app was built with\n")
    assert DATA_ROUTE in refresh_engine(app, None, complete=False)
    assert (app / DATA_ROUTE).read_text() == data_api_route_text(app)
    assert DATA_ROUTE not in refresh_engine(app, None, complete=False)


def test_an_app_without_a_data_route_is_not_given_one(tmp_path):
    from services.smith.sync_app import DATA_ROUTE, refresh_engine
    app = _app(tmp_path / "app")
    refresh_engine(app, None, complete=False)
    assert not (app / DATA_ROUTE).exists()


def test_the_engine_asks_before_a_message_step_sends():
    engine = (TEMPLATES / "runtime/workflows/index.ts").read_text("utf-8")
    for handler in ('registerActionHandler("send_notification"', 'registerActionHandler("send_email"'):
        body = engine.split(handler)[1].split("registerActionHandler(")[0]
        assert 'askTuneMessage({ ...step, channel: "' in body, handler
        assert "TURNED_OFF_NOTICE" in body, handler
    assert "__loopNodeId: (config as any).__nodeId" in engine, "an inner step is asked about with the loop it runs in"


# --------------------------------------------------------------------------- #
# r19 review, MED 6: the actor is the session or nobody, at every door
# --------------------------------------------------------------------------- #

def _routes(tmp_path: Path) -> tuple[str, str]:
    _generate_workflow_api_route(tmp_path)
    return ((tmp_path / "src/app/api/workflows/[id]/execute/route.ts").read_text(),
            (tmp_path / "src/app/api/workflows/event/[event]/route.ts").read_text())


def _strip(regex_line: str, keys: list[str]) -> list[str]:
    """Run the execute route's own key filter (the regex as shipped) in node."""
    import json
    import re
    import subprocess
    rx = re.search(r"if \((/\^__.*?/)\.test\(k\)", regex_line).group(1)
    js = (f"const input = Object.fromEntries({json.dumps(keys)}.map(k => [k, 1]));"
          f"for (const k of Object.keys(input)) {{ if ({rx}.test(k)) delete input[k]; }}"
          "console.log(JSON.stringify(Object.keys(input)));")
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def test_the_execute_route_keeps_only_the_callers_own_keys(tmp_path):
    execute, _ = _routes(tmp_path)
    line = next(ln for ln in execute.splitlines() if ".test(k)" in ln and "delete (input as any)[k]" in ln)
    kept = _strip(line, ["title", "__decision", "__form", "__byEvent", "__user", "__step_x_completed",
                         "__anonymousCaller", "__appRefused", "user", "actor"])
    assert kept == ["title", "__decision", "__form", "user", "actor"], "a field named user is the caller's data and stays"
    # marked only by the route, after the caller's keys are gone
    assert execute.index(".test(k)") < execute.index("if (!user?.id) (input as any).__anonymousCaller = true;")


def test_the_event_route_drops_any_actor_and_asks_the_application(tmp_path):
    _, event = _routes(tmp_path)
    assert 'if (k.startsWith("__")) continue;' in event, "every engine key the caller wrote is dropped; their fields stay"
    assert "if (!user) input.__anonymousCaller = true;" in event
    assert "payload: { ...input, __actor: user ?? null }" in event, "the session user, and only it, rides as the actor"
    assert 'await import("@/lib/app-hooks/access")' in event and "findWorkflowsForEvent(all, event)" in event
    assert "findWorkflowsWaitingFor(all, event)" in event, "the workflows whose waiting runs it resumes are asked about too"
    assert '{ kind: "workflow", workflowId: String(wf.id), flowId:' in event
    assert "if (refused.length) input.__appRefused = refused;" in event
    assert 'code: "APP_REFUSED" }, { status: 403 }' in event, "an event whose every workflow is refused is not put"
    bus = (TEMPLATES / "runtime/events/bus.ts").read_text("utf-8")
    assert "(payload as Record<string, unknown>).__appRefused" in bus and "continue;" in bus.split("__appRefused")[1][:400]
    resume = bus[bus.index("async function _resumeWaiters"):]
    assert "payload0.__appRefused" in resume and "wfmod.loadWorkflows()" in resume, \
        "a refused workflow's waiting runs stay waiting, matched by the definition's slug (run-app-hooks-tests.sh)"


def test_a_run_nobody_signed_in_started_stays_marked_in_what_it_starts():
    engine = (TEMPLATES / "runtime/workflows/index.ts").read_text("utf-8")
    mark = "...(!(ctx as any).user?.id && (ctx.variables as any)?.__anonymousCaller ? { __anonymousCaller: true } : {}),"
    assert engine.count(mark) == 2, "a record change and an emit_event both carry it"


def test_a_delivery_never_names_an_actor():
    hook = (TEMPLATES / "runtime/api-webhooks/route.ts").read_text("utf-8")
    assert '.filter(([k]) => !k.startsWith("__"))' in hook, "no engine key from a delivery; its own `user` stays as data"


def test_a_reorder_is_an_update_the_application_is_asked_about():
    route = (TEMPLATES / "runtime/api-reorder/route.ts").read_text("utf-8")
    assert 'await import("@/lib/app-hooks/access")' in route
    assert '{ kind: "entity", entity, table, op: "update" }' in route
    assert '{ error: why, code: "APP_REFUSED" }, { status: 403 }' in route
    assert route.index("hooks.mayUse(") < route.index("(engine as any).update(")
    assert "update(entity, id, { sortOrder }, { user: session.user as any })" in route
    # a row the person may not change is named, never a silent partial
    assert "refused.push({ id, error:" in route
    assert "const status = refused.length === 0 ? 200 : updated.length ? 207 : 403;" in route
    assert "ok: refused.length === 0, entity, updated, refused" in route


def test_a_signed_in_person_pushing_a_run_on_is_not_the_signed_out_caller_who_started_it(tmp_path):
    execute, _ = _routes(tmp_path)
    merge = execute.index("Object.assign(input, { ...pv, ...input, ...markers });")
    assert execute.index("if (user?.id) delete (input as any).__anonymousCaller;", merge) - merge < 600


def test_a_run_a_signed_out_event_resumes_is_marked():
    """LOW (r19 review): it continues as its stored person, so the mark is what
    stops set_account_access there (run-app-hooks-tests.sh runs it)."""
    bus = (TEMPLATES / "runtime/events/bus.ts").read_text("utf-8")
    resume = bus[bus.index("async function _resumeWaiters"):]
    assert "Boolean((payload as Record<string, unknown>).__anonymousCaller)" in resume
    assert "if (anonymous) input.__anonymousCaller = true;" in resume
    assert resume.index("input.__anonymousCaller = true") < resume.index("wfmod.triggerWorkflow(task.workflow_id, input, _actorOf(pv))")


# --------------------------------------------------------------------------- #
# r19 third review: the actor never comes from input (LOW 8), the other doors
# ask the application too (LOW-MED 4)
# --------------------------------------------------------------------------- #

def test_the_bus_takes_the_actor_only_from_its_own_key():
    bus = (TEMPLATES / "runtime/events/bus.ts").read_text("utf-8")
    dispatch = bus[bus.index("async function _dispatchEvent"):bus.index("async function _resumeWaiters")]
    assert "(payload as { __actor?:" in dispatch and ".user;" not in dispatch
    engine = (TEMPLATES / "runtime/workflows/index.ts").read_text("utf-8")
    assert engine.count("__actor: (ctx as any).user ?? null,") == 2, "a run's record changes and emit_event carry its person"
    data = (TEMPLATES / "runtime/data-engine.ts").read_text("utf-8")
    assert "payload: { ...payload, __actor: payload?.user ?? null }" in data


def test_the_person_is_never_a_variable_a_caller_sent():
    engine = (TEMPLATES / "runtime/workflows/index.ts").read_text("utf-8")
    assert "ctx.variables?.user?.id" not in engine and "ctx.variables?.user?.email" not in engine
    run = (TEMPLATES / "runtime/workflows/engine.ts").read_text("utf-8")
    assert "if (user) variables.user = { ...user };" in run and "else delete variables.user;" in run


def test_the_doors_that_hand_out_data_ask_the_application():
    helper = (TEMPLATES / "runtime/app-access.ts").read_text("utf-8")
    assert 'await import("@/lib/app-hooks/access")' in helper and '{ error: why, code: "APP_REFUSED" }, { status: 403 }' in helper
    for rel, ask in (("api-export/route.ts", 'refusedAt(actor, entity, "read", name)'),
                     ("api-files/download-route.ts", 'refusedAt(await sessionActor(), "files", "read", "forge_files")'),
                     ("api-files/preview-route.ts", 'refusedAt(await sessionActor(), "files", "read", "forge_files")'),
                     ("api-files/upload-route.ts", 'refusedAt(await sessionActor(), "files", "create", "forge_files")'),
                     ("api-documents/route.ts", 'refusedAt(await sessionActor(), "documents", "read", "documents")')):
        assert ask in (TEMPLATES / "runtime" / rel).read_text("utf-8"), rel
    stream = (TEMPLATES / "runtime/api-events-stream/route.ts").read_text("utf-8")
    assert "if (!(await mayHear(r.entity ?? null))) continue;" in stream, "a closed section's changes are not announced"
    read = (FOUNDATION / "src/app/api/read/[op]/route.ts").read_text("utf-8")
    assert read.count("await appRefused(") == 2, "an entity read and a widget's source are both asked about"


def test_existing_apps_get_the_gated_doors():
    from services.smith.sync_app import ENGINE_FOUNDATION_FILES, RUNTIME_FILES
    shipped = dict(RUNTIME_FILES)
    for tmpl, rel in (("app-access.ts", "src/lib/app-access.ts"), ("api-export/route.ts", "src/app/api/export/[entity]/route.ts"),
                      ("api-files/download-route.ts", "src/app/api/files/[id]/route.ts"),
                      ("api-documents/route.ts", "src/app/api/documents/pdf/route.ts")):
        assert shipped.get(tmpl) == rel
    assert "src/app/api/read/[op]/route.ts" in ENGINE_FOUNDATION_FILES


def test_the_agent_reads_only_through_the_doors_that_ask():
    """The agent's tools call the app's own routes with the person's session
    (`/api/data`, `/api/workflows/.../execute`, any other `/api/...` but the
    agent's own), so each call is asked about at that door."""
    tools = (TEMPLATES / "runtime/agents/tools.ts").read_text("utf-8")
    assert "const base = `/api/data/${encodeURIComponent(entity)}`;" in tools
    assert "/api/workflows/${encodeURIComponent(spec.workflowId)}/execute" in tools
    assert "@/db" not in tools and "@/lib/data-engine" not in tools


# --------------------------------------------------------------------------- #
# r19 final review (round 5)
# --------------------------------------------------------------------------- #

def test_every_platform_built_event_with_a_person_names_them_as_actor():
    """HIGH 1: the bus reads only `__actor`; a payment and a subscription event
    named the person as `user` alone and their workflows ran as nobody
    (behaviour: a-payment-and-a-subscription-name-who-acted.test.mts)."""
    import re
    pay = (TEMPLATES / "runtime/payments/index.ts").read_text("utf-8")
    assert "user: { id: row.actor_id }, __actor: { id: String(row.actor_id) }" in pay
    billing = (TEMPLATES / "runtime/payments/billing.ts").read_text("utf-8")
    assert "__actor: { id: String(row.user_id) }" in billing
    # no other platform-built event names a person as `user` without `__actor`
    for f in (TEMPLATES / "runtime").rglob("*.ts"):
        if "__tests__" in f.parts:
            continue
        text = f.read_text("utf-8")
        for m in re.finditer(r"emitEvent(?:AndProcess)?\(", text):
            call = text[m.start():m.start() + 600]
            if re.search(r"\buser: \{ id:", call):
                assert "__actor" in call, f"{f.relative_to(TEMPLATES)}: an event names a person as `user` only"


def test_the_canonical_trigger_route_takes_the_actor_from_the_session(tmp_path):
    from services.runtime_injector import _fix_hallucinated_workflow_routes
    route = tmp_path / "src/app/api/workflows/trigger/route.ts"
    route.parent.mkdir(parents=True)
    route.write_text('import { getWorkflowEngine } from "@/lib/workflows/engine";')
    assert _fix_hallucinated_workflow_routes(tmp_path) == ["src/app/api/workflows/trigger/route.ts"]
    text = route.read_text()
    # The actor is the session's person or a platform key (`lib/api-keys`), never the body's.
    assert "body?.user" not in text and "const caller = await callerOf(request);" in text
    assert 'if (!k.startsWith("__")) payload[k] = v;' in text and "payload.__anonymousCaller = true" in text
    assert "LAUNCH_ROLES" in text and 'code: "APP_REFUSED"' in text


def test_the_event_routes_actor_carries_the_organisation_they_act_in(tmp_path):
    _, event = _routes(tmp_path)
    assert "activeOrgId: su.activeOrgId ?? null" in event
    bus = (TEMPLATES / "runtime/events/bus.ts").read_text("utf-8")
    assert "activeOrgId: sender.activeOrgId == null ? null : String(sender.activeOrgId)" in bus


def test_the_stream_asks_about_the_entity_the_data_route_knows_and_asks_again():
    stream = (TEMPLATES / "runtime/api-events-stream/route.ts").read_text("utf-8")
    assert "await access.entityOfEvent(slug)" in stream
    assert "const ASK_AGAIN_MS = 2 * 60_000;" in stream and "Date.now() - seen.at < ASK_AGAIN_MS" in stream
    helper = (TEMPLATES / "runtime/app-access.ts").read_text("utf-8")
    assert "export async function entityOfEvent(" in helper


def test_a_file_is_linked_to_its_entity_where_the_app_keeps_files(tmp_path):
    from services.smith.sync_app import refresh_engine
    app = _app(tmp_path / "app")
    (app / "src/db/schema/_forge_files.ts").write_text("export const forgeFiles = {};\n")
    changed = refresh_engine(app, None)
    assert "src/db/schema/_forge_file_links.ts" in changed
    assert "src/db/schema/_forge_file_links.ts" not in refresh_engine(app, None), "written once"
    assert 'pgTable("forge_file_links"' in (app / "src/db/schema/_forge_file_links.ts").read_text()
    storage = (TEMPLATES / "runtime/storage.ts").read_text("utf-8")
    assert "export async function linkFile(" in storage and "export async function fileLink(" in storage
    assert "select({ filename: forgeFiles.filename" in storage, "a download never selects a column the database may lack"
    stub = (FOUNDATION / "src/lib/app-hooks/access.ts").read_text("utf-8")
    assert 'entity "files"' in stub and 'entity "documents"' in stub
