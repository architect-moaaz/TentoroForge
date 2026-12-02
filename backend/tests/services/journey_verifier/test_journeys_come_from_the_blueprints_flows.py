"""An application built from a Blueprint has no plan.json, so the plan extractors
found nothing and it got one test: "the home page opens". Its Blueprint says what
it was defined to do — ``flows`` — and each flow is now a journey.

The fixture is the shape of Gather's (8a74dt4a) Blueprint, cut down.
"""
from __future__ import annotations

import json
from pathlib import Path

from services.journey_verifier.blueprint_journeys import journeys_from_blueprint, load_blueprint
from services.journey_verifier.emitter import DRIVER_SPEC_TS
from services.journey_verifier.extractor import extract

DOC = {
    "roles": [{"id": "ROLE-001", "name": "Member"}, {"id": "ROLE-002", "name": "Organiser"}],
    "pages": [
        {"id": "PAGE-001", "route": "/discover", "pattern": "entity_list",
         "data": {"primaryEntity": "ENTITY-003"}, "sections": [{"key": "list", "shows": "list", "actions": []}]},
        {"id": "PAGE-002", "route": "/events/[id]", "pattern": "record_workspace",
         "data": {"primaryEntity": "ENTITY-003"},
         "sections": [{"key": "detail", "shows": "record", "actions": ["Count me in"]}]},
        {"id": "PAGE-003", "route": "/my-plans", "pattern": "entity_list",
         "data": {"primaryEntity": "ENTITY-004"},
         "sections": [{"key": "list", "shows": "list", "actions": ["Cancel plan"]}]},
        {"id": "PAGE-005", "route": "/manage-events", "pattern": "entity_list",
         "data": {"primaryEntity": "ENTITY-003"},
         "sections": [{"key": "list", "shows": "list", "actions": ["New event", "Publish"]}]},
    ],
    "workflows": [
        {"id": "FLOW-001", "name": "Join Event", "trigger": {"detail": "A person taps Count me in.", "kind": "manual"},
         "steps": [{"config": {"actionType": "db_insert", "table": "rsvps"}, "key": "insert_rsvp"}]},
        {"id": "FLOW-002", "name": "Leave Event", "trigger": {"detail": "A member taps Cancel plan.", "kind": "manual"},
         "steps": [{"config": {"actionType": "db_delete", "table": "rsvps"}, "key": "delete_rsvp"}]},
        {"id": "FLOW-003", "name": "Create Event",
         "trigger": {"detail": "An organiser submits the new event form on Manage Events.", "kind": "manual"},
         "steps": [{"config": {"actionType": "db_insert", "table": "events"}, "key": "insert_event"}]},
        {"id": "FLOW-004", "name": "Publish Event", "trigger": {"detail": "An organiser taps Publish.", "kind": "manual"},
         "steps": [{"config": {"actionType": "db_update", "table": "events"}, "key": "update_event"}]},
    ],
    "flows": [
        {"id": "JOURNEY-001", "name": "Join an event", "role": "ROLE-001", "steps": [
            {"does": "Browses the events on Discover", "page": "PAGE-001", "section": "list"},
            {"does": "Opens an event to read about it", "page": "PAGE-002", "section": "detail"},
            {"does": "Taps Count me in", "page": "PAGE-002", "section": "detail", "workflow": "FLOW-001"},
            {"does": "Sees the event in their plans", "page": "PAGE-003", "section": "list"},
        ]},
        {"id": "JOURNEY-002", "name": "Cancel a plan", "role": "ROLE-001", "steps": [
            {"does": "Opens My Plans", "page": "PAGE-003", "section": "list"},
            {"does": "Taps Cancel plan on an event", "page": "PAGE-003", "section": "list", "workflow": "FLOW-002"},
        ]},
        {"id": "JOURNEY-003", "name": "Run an event", "role": "ROLE-002", "steps": [
            {"does": "Opens Manage Events", "page": "PAGE-005", "section": "list"},
            {"does": "Creates a new event", "page": "PAGE-005", "section": "list", "workflow": "FLOW-003"},
            {"does": "Publishes it", "page": "PAGE-005", "section": "list", "workflow": "FLOW-004"},
        ]},
    ],
}


def _kinds(journey):
    return [s.kind for s in journey.steps]


def test_each_flow_becomes_a_journey_in_the_blueprints_order():
    journeys = journeys_from_blueprint(DOC)

    assert [j.slug for j in journeys] == ["join-an-event", "cancel-a-plan", "run-an-event"]
    assert [j.actor for j in journeys] == ["Member", "Member", "Organiser"]
    assert all("blueprint" in j.tags for j in journeys)


def test_a_record_page_is_opened_from_its_list_and_not_reopened_by_the_next_step():
    join = journeys_from_blueprint(DOC)[0]

    visits = [s.route for s in join.steps if s.kind == "visit"]
    assert visits == ["/discover", "/my-plans"]  # not /discover twice
    opened = [s for s in join.steps if s.kind == "click" and s.locator.css]
    assert [s.locator.css for s in opened] == ['a[href^="/events/"]:not([data-nav-item])']


def test_a_button_that_inserts_a_row_must_add_exactly_one_and_may_ask_to_confirm():
    join = journeys_from_blueprint(DOC)[0]

    i = _kinds(join).index("remember_count")
    remember, press, check = join.steps[i:i + 3]
    assert remember.entity_filter.entity == "rsvps"
    assert (press.kind, press.locator.role, press.locator.label) == ("click", "button", "Count me in")
    assert press.optional is False and press.confirms is True
    assert (check.kind, check.entity_filter.entity, check.value) == ("assert_count_change", "rsvps", 1)
    assert join.steps[-1].kind == "assert_no_console_errors"


def test_a_per_row_button_is_optional_and_a_delete_must_remove_one():
    cancel = journeys_from_blueprint(DOC)[1]

    press = next(s for s in cancel.steps if s.kind == "click")
    check = next(s for s in cancel.steps if s.kind == "assert_count_change")
    assert press.optional is True   # no row, no button: skipped, not a failed app
    assert check.value == -1


def test_a_workflow_that_needs_a_form_gets_it_filled_submitted_and_counted():
    """"New event" opens a form and the workflow runs when it is submitted. The test
    used to press the opener and stand in front of the open form, which then blocked
    the next click (Gather: "Publish" timed out behind the drawer)."""
    run = journeys_from_blueprint(DOC)[2]

    kinds = _kinds(run)
    opener = next(s for s in run.steps if s.kind == "click" and s.locator.label == "New event")
    assert opener.confirms is False          # its dialog is the form, not a question
    i = kinds.index("remember_count")
    assert kinds[i:i + 4] == ["remember_count", "click", "fill_form", "assert_count_change"]
    form = run.steps[i + 2]
    assert form.submit is True
    check = run.steps[i + 3]
    assert (check.entity_filter.entity, check.value) == ("events", 1)


def test_an_update_changes_a_value_not_a_count_so_it_asserts_no_count():
    run = journeys_from_blueprint(DOC)[2]

    publish = next(i for i, s in enumerate(run.steps) if s.kind == "click" and s.locator.label == "Publish")
    assert "assert_count_change" not in _kinds(run)[publish:]


def test_a_flow_whose_pages_are_all_missing_makes_no_journey():
    doc = {**DOC, "flows": [{"id": "J", "name": "Ghost", "role": "ROLE-001",
                             "steps": [{"does": "x", "page": "PAGE-404"}]}]}

    assert journeys_from_blueprint(doc) == []


def _app_with_blueprint(tmp_path: Path) -> Path:
    app = tmp_path / "proj" / "app"
    (app / "src" / "db").mkdir(parents=True)
    bp = tmp_path / "proj" / ".forge" / "blueprint"
    bp.mkdir(parents=True)
    (bp / "current.json").write_text(json.dumps(DOC), encoding="utf-8")
    (app / "src" / "db" / "seed.ts").write_text(
        'const ADMIN_EMAIL = process.env.SEED_ADMIN_EMAIL || "boss@gather.test";\n'
        'const ADMIN_PASSWORD = process.env.SEED_ADMIN_PASSWORD || "pw-123";\n', encoding="utf-8")
    return app


def test_the_blueprint_is_found_one_level_above_the_app_folder(tmp_path):
    app = _app_with_blueprint(tmp_path)

    assert load_blueprint(app)["flows"][0]["id"] == "JOURNEY-001"
    assert load_blueprint(tmp_path / "nowhere") is None


def test_an_unreadable_blueprint_is_no_blueprint_not_a_crash(tmp_path):
    app = _app_with_blueprint(tmp_path)
    (app.parent / ".forge" / "blueprint" / "current.json").write_text("{not json", encoding="utf-8")

    assert load_blueprint(app) is None


def test_extract_prefers_the_blueprint_and_signs_in_as_a_seeded_user(tmp_path):
    spec = extract(_app_with_blueprint(tmp_path))

    assert spec.archetype == "blueprint"
    assert [j.slug for j in spec.journeys] == ["join-an-event", "cancel-a-plan", "run-an-event"]
    logins = {(s.email, s.password) for j in spec.journeys for s in j.steps if s.kind == "login_as"}
    assert logins == {("boss@gather.test", "pw-123")}


def test_an_app_with_no_blueprint_keeps_the_old_fallback(tmp_path):
    app = tmp_path / "app"
    app.mkdir()

    spec = extract(app)

    assert spec.archetype == "unknown"
    assert [j.slug for j in spec.journeys] == ["smoke-home"]


def test_the_driver_understands_the_new_steps():
    for needle in ('case "remember_count"', 'case "assert_count_change"',
                   "confirmIfAsked", "async function settle", ".first()"):
        assert needle in DRIVER_SPEC_TS, needle


def test_a_workflow_button_is_pressed_again_only_while_the_app_has_sent_nothing():
    """A first press on a page still compiling sends nothing and is lost; once any
    request has gone out, a second press would do the action twice."""
    body = DRIVER_SPEC_TS.split("async function pressUntilAnswered", 1)[1].split("\n}\n", 1)[0]

    assert "ctx.mutations > before) return" in body     # an answer ends the loop
    assert "attempt < 3" in body                         # and it is bounded
    assert 'req.method() !== "GET"' in DRIVER_SPEC_TS    # what counts as an answer


def test_the_sign_in_waits_long_enough_for_a_cold_dev_server():
    """First request to an app that has compiled nothing: 15s failed "at Sign in"."""
    for journey in journeys_from_blueprint(DOC):
        assert journey.steps[0].kind == "login_as" and journey.steps[0].timeout_ms >= 45_000


ROLE_ACCOUNT = (
    'export const SIGNUP_ROLE: string | null = "Member";\n'
    'export const ADMIN_ROLE: string | null = "Organiser";\n'
    'export const ROLES: string[] = ["Member", "Organiser"];\n'
)


def _app_with_roles(tmp_path: Path) -> Path:
    app = _app_with_blueprint(tmp_path)
    (app / "src" / "lib").mkdir(parents=True)
    (app / "src" / "lib" / "account.ts").write_text(ROLE_ACCOUNT, encoding="utf-8")
    return app


def _login_of(spec, slug):
    journey = next(j for j in spec.journeys if j.slug == slug)
    step = next(s for s in journey.steps if s.kind == "login_as")
    return step.email, step.password


def test_each_journey_signs_in_as_the_person_holding_its_role():
    """Gather's "Cancel a plan" is a Member flow; it ran as the administrator and the
    app answered "You can only cancel your own plans". The seed makes one demo
    login per role, with the administrator's password."""
    spec = extract(_app_with_roles(Path(__import__("tempfile").mkdtemp())))

    assert [(u["email"], u["role"]) for u in spec.seed_users] == [
        ("boss@gather.test", "Organiser"), ("member@example.com", "Member")]
    assert _login_of(spec, "join-an-event") == ("member@example.com", "pw-123")
    assert _login_of(spec, "cancel-a-plan") == ("member@example.com", "pw-123")
    assert _login_of(spec, "run-an-event") == ("boss@gather.test", "pw-123")   # the Organiser is the admin


def test_a_role_with_no_login_falls_back_to_the_administrator(tmp_path):
    app = _app_with_roles(tmp_path)
    (app / "src" / "lib" / "account.ts").write_text(
        'export const ADMIN_ROLE: string | null = "Boss";\nexport const ROLES: string[] = ["Boss"];\n',
        encoding="utf-8")

    spec = extract(app)

    assert _login_of(spec, "join-an-event") == ("boss@gather.test", "pw-123")   # Member not in this app


def test_the_demo_address_follows_the_seeds_own_rule():
    from services.journey_verifier.extractor import _demo_email

    assert _demo_email("Member") == "member@example.com"
    assert _demo_email("Store Owner") == "store.owner@example.com"
    assert _demo_email("Admin") == "admin.role@example.com"     # never the administrator's own address


def test_the_driver_can_fill_a_form_by_what_each_control_is():
    for needle in ('case "fill_form"', "async function fillForm", "[data-forge-field]",
                   'type === "datetime-local"', "selectOption(first)", 'button[type="submit"]'):
        assert needle in DRIVER_SPEC_TS, needle


def test_running_two_journeys_does_not_hand_the_windows_shell_a_pipe(tmp_path):
    from services.journey_verifier.harness import grep_args, playwright_command
    # the shell reads a bare | as a pipe and a bare < as a redirection
    assert grep_args(["a", "b"], via_cmd=True) == ["--grep", r"(?^<![\w-])a\s\u00b7^|(?^<![\w-])b\s\u00b7"]
    assert grep_args(["a", "b"]) == ["--grep", r"(?<![\w-])a\s\u00b7|(?<![\w-])b\s\u00b7"]
    # Playwright's own program is run with Node when it is installed: no shell, nothing rewritten.
    cli = tmp_path / "node_modules" / "playwright" / "cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("", encoding="utf-8")
    cmd, via_cmd = playwright_command(tmp_path)
    assert cmd[1:] == [str(cli), "test"] and via_cmd is False


def test_rerunning_one_journey_does_not_run_another_whose_name_contains_it():
    """The fix re-runs only the journeys it changed; `join` also ran `join-an-event` (PR #39 review, 2026-12-02)."""
    import shutil
    import subprocess

    from services.journey_verifier.harness import grep_args
    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("no node here")
    pattern = grep_args(["join", "an-event"])[1]
    titles = ["desktop driver.spec.ts join · Join", "desktop driver.spec.ts join-an-event · Join an event",
              "mobile driver.spec.ts an-event · An event", "desktop driver.spec.ts x-join · X"]
    # Playwright compiles --grep as `new RegExp(pattern, "gi")` and tests it against the words of the title path.
    script = ("const re = new RegExp(process.argv[1], 'i');"
              "console.log(JSON.stringify(JSON.parse(process.argv[2]).map(t => re.test(t))))")
    import json
    out = subprocess.run([node, "-e", script, pattern, json.dumps(titles)], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True, False, True, False]
