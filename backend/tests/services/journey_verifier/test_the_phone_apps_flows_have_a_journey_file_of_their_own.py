"""A phone app has the Blueprint's flows too, and they are walked on its own screens.

* The flows are the Blueprint's, so the buttons, the roles and the row counts are the
  web's; what differs is how a record is opened (a tapped card, not a link).
* The phone app's journeys are a file of their own (`journeys.native.json`), written when
  the app is built and read by the same driver, so the web's file is not touched.
* A phone screen must carry the words the Blueprint gives its button, or no journey can
  find it: the native writer's page rules say so.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.blueprint import native_engineer
from services.journey_verifier import emitter, harness
from services.journey_verifier.blueprint_journeys import NATIVE_RECORD_OPENER, journeys_from_blueprint
from services.journey_verifier.extractor import extract
from services.journey_verifier.native_app import NativeApp, NativeUnavailable, write_native_journeys
from tests.services.journey_verifier.test_journeys_come_from_the_blueprints_flows import DOC

BACKEND = Path(__file__).resolve().parents[3]


def _app(tmp_path, native=True):
    out = tmp_path / "out"
    (out / ".forge" / "blueprint").mkdir(parents=True)
    doc = {**DOC, "mobile": {"native": {"enabled": native}}}
    (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps(doc), encoding="utf-8")
    (out / "app").mkdir()
    return out, out / "app"


def _steps(journeys, slug):
    return next(j for j in journeys if j.slug == slug).steps


def test_the_phone_journey_opens_a_record_by_tapping_its_card_and_the_web_one_by_its_link():
    web = _steps(journeys_from_blueprint(DOC, "web"), "join-an-event")
    phone = _steps(journeys_from_blueprint(DOC, "native"), "join-an-event")

    opener = lambda steps: next(s.locator.css for s in steps if s.kind == "click" and s.locator and s.locator.css)  # noqa: E731
    assert opener(web).startswith('a[href^="/events/"]')
    assert opener(phone) == NATIVE_RECORD_OPENER == '[data-testid="open-record"]'


def test_apart_from_the_opener_the_two_are_the_same_flow():
    web = journeys_from_blueprint(DOC, "web")
    phone = journeys_from_blueprint(DOC, "native")

    assert [j.slug for j in phone] == [j.slug for j in web]
    for w, p in zip(web, phone):
        assert [(s.kind, s.name) for s in w.steps] == [(s.kind, s.name) for s in p.steps]
    press = [s for s in _steps(phone, "join-an-event") if s.locator and s.locator.role == "button"]
    assert [s.locator.label for s in press] == ["Count me in"]     # the Blueprint's words
    assert all("native" in j.tags for j in phone)


def test_the_phone_spec_is_its_own_file_and_leaves_the_webs_alone(tmp_path):
    out, app = _app(tmp_path)
    (app / "journeys").mkdir()
    (app / "journeys" / "journeys.json").write_text('{"web": true}', encoding="utf-8")

    path = write_native_journeys(out, app)

    assert path == app / "journeys" / "journeys.native.json"
    spec = json.loads(path.read_text(encoding="utf-8"))
    assert spec["target"] == "native" and [j["slug"] for j in spec["journeys"]][0] == "join-an-event"
    assert json.loads((app / "journeys" / "journeys.json").read_text(encoding="utf-8")) == {"web": True}


def test_an_app_without_phone_screens_gets_no_phone_journey_file(tmp_path):
    out, app = _app(tmp_path, native=False)

    assert write_native_journeys(out, app) is None
    assert not (app / "journeys" / "journeys.native.json").exists()


def test_the_phone_extract_has_no_home_page_floor():
    spec = extract(Path("nowhere"), target="native")

    assert spec.target == "native" and spec.journeys == []   # a web smoke test says nothing of a phone


def test_the_driver_reads_the_file_it_is_told_to():
    assert 'process.env.JOURNEY_FILE || "journeys.json"' in emitter.DRIVER_SPEC_TS
    assert 'process.env.JOURNEY_RESULTS || "results.json"' in emitter.PLAYWRIGHT_CONFIG_TS
    assert emitter.spec_file("native") == "journeys.native.json" and emitter.spec_file("web") == "journeys.json"


def test_the_sign_in_finds_a_phone_screens_labelled_fields_and_button():
    login = emitter.DRIVER_SPEC_TS.split('case "login_as"', 1)[1].split('case "logout"', 1)[0]

    assert "getByLabel(/^email/i)" in login and "getByLabel(/^password/i)" in login
    assert 'getByRole("button", { name: /^(sign in|log in|login)$/i })' in login


def test_a_phone_run_uses_its_own_file_and_results_at_phone_size_only(tmp_path, monkeypatch):
    seen = {}
    app = tmp_path / "app"
    (app / "journeys").mkdir(parents=True)
    (app / "journeys" / "driver.spec.ts").write_text("//", encoding="utf-8")
    (app / "journeys" / "results.native.json").write_text("stale", encoding="utf-8")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness, "installed_chromium", lambda cwd: None)

    def fake_run(argv, **kw):
        seen["env"] = kw["env"]
        seen["stale_removed"] = not (app / "journeys" / "results.native.json").exists()
        class P: stdout = ""; stderr = ""; returncode = 1  # noqa: E702
        return P()
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)

    out = harness.run_journey_suite(app, base_url="http://localhost:1", target="native", viewports="desktop,mobile")

    assert seen["env"]["JOURNEY_FILE"] == "journeys.native.json"
    assert seen["env"]["JOURNEY_RESULTS"] == "results.native.json"
    assert seen["env"]["JOURNEY_VIEWPORTS"] == "mobile"
    assert seen["stale_removed"], "an older answer must not be read as this run's"
    assert "results.native.json" in (out.error or "")


def test_a_tappable_card_carries_the_mark_the_journey_looks_for():
    for layout in (BACKEND / "templates" / "native" / "src" / "ui" / "Layout.tsx",):
        card = layout.read_text(encoding="utf-8").split("export function Card", 1)[1].split("\n}\n", 1)[0]
        assert 'testID="open-record"' in card


def test_a_screen_must_carry_the_words_the_blueprint_gives_the_button():
    page = DOC["pages"][1]
    worded_differently = 'export default function S() { return <Button onPress={go}>Join</Button>; }'
    as_named = 'export default function S() { return <Button onPress={go}>Count me in</Button>; }'
    by_label = 'export default function S() { return <Button accessibilityLabel="Count me in" onPress={go}>＋</Button>; }'

    found = native_engineer._unnamed_controls(DOC, page, worded_differently)
    assert len(found) == 1 and '"Count me in"' in found[0] and "Join an event" in found[0]
    assert native_engineer._unnamed_controls(DOC, page, as_named) == []
    assert native_engineer._unnamed_controls(DOC, page, by_label) == []


def test_without_screens_the_phone_app_says_why_instead_of_starting(tmp_path):
    with pytest.raises(NativeUnavailable, match="no phone screens"):
        NativeApp(tmp_path, "http://127.0.0.1:1").__enter__()


def test_the_report_says_how_the_phone_journeys_went_apart_from_the_webs():
    from services.blueprint.verify_run import summarize

    rows = lambda status: [{"slug": "join-an-event", "name": "Join an event", "viewport": "phone",  # noqa: E731
                            "status": status, "failing_step": "Count me in", "failure": "Error: not found"}]
    ok = summarize({"journeys": {"ran": True, "results": []},
                    "native": {"ran": True, "results": rows("passed")}, "pages": {"ran": False}})
    bad = summarize({"native": {"ran": True, "results": rows("failed")}})
    down = summarize({"native": {"ran": False, "error": "no node_modules"}})

    assert "Your phone app: 1 of 1 worked." in ok and "Join an event — works" in ok
    assert "Your phone app: 0 of 1 worked." in bad and "✗ Join an event" in bad
    assert "I couldn't try your phone app this time (no node_modules)" in down


# ── Cancel a plan, on the phone screens of Gather ────────────────────────────────────────────────
# The "Cancel plan" button was inside a tappable card. A browser gave the tap to the card: the
# event opened and the workflow was never asked to run.

IN_THE_CARD = '''
<Card padding="md" onPress={() => nav.push(href(pages.event, { id: r.eventId }))}>
  <Stack><Text>{r.eventTitle}</Text>
    <Button onPress={() => leave.run({ rsvp: r.id })}>Cancel plan</Button>
  </Stack>
</Card>'''
IN_THE_FOOTER = '''
<Card padding="md" onPress={() => nav.push(href(pages.event, { id: r.eventId }))} footer={(
  <Row><Button onPress={() => leave.run({ rsvp: r.id })}>Cancel plan</Button></Row>
)}>
  <Stack><Text>{r.eventTitle}</Text></Stack>
</Card>'''
NOT_PRESSABLE = '<Card padding="md"><Button onPress={go}>Cancel plan</Button></Card>'


def test_a_button_inside_a_pressable_card_is_refused_and_the_footer_is_the_way():
    found = native_engineer._buttons_in_a_pressable_card(IN_THE_CARD)

    assert len(found) == 1 and "footer" in found[0] and "button inside a button" in found[0]
    assert native_engineer._buttons_in_a_pressable_card(IN_THE_FOOTER) == []   # beside the press, not in it
    assert native_engineer._buttons_in_a_pressable_card(NOT_PRESSABLE) == []   # a card nobody presses
    assert found[0].replace("view.tsx", "Screen.tsx") in native_engineer._page_findings(DOC, DOC["pages"][2], IN_THE_CARD)


def test_the_card_puts_its_footer_outside_the_press():
    card = (BACKEND / "templates" / "native" / "src" / "ui" / "Layout.tsx").read_text(encoding="utf-8") \
        .split("export function Card", 1)[1].split("\n}\n", 1)[0]
    footer_case = card.split("if (onPress && footer)", 1)[1].split("if (onPress)", 1)[0]

    assert "footer?: React.ReactNode" in (BACKEND / "templates" / "native" / "src" / "ui" / "Layout.tsx").read_text(encoding="utf-8")
    assert footer_case.index("</Pressable>") < footer_case.index("{footer}")      # the footer is not a child of the press
    assert 'testID="open-record"' in footer_case                                  # the journey still opens the record from it


# ── Run an event, on the phone screens of Gather ─────────────────────────────────────────────────
# The web's form filler looks for `[data-forge-field]` and a `<form>`: a phone sheet has neither.

def test_a_phone_journey_fills_the_phones_form_not_the_webs():
    driver = emitter.DRIVER_SPEC_TS
    fill = driver.split('case "fill_form"', 1)[1].split("break;", 1)[0]

    assert 'spec.target === "native"' in fill and fill.index("fillNativeForm") < fill.index("fillForm(page, step)")
    assert "target?: string" in driver


def test_the_phone_form_is_filled_by_its_labels_and_its_lists_are_picked_without_pressing_the_forms_done():
    native = emitter.DRIVER_SPEC_TS.split("async function fillNativeForm", 1)[1].split("async function confirmIfAsked", 1)[0]

    assert "YYYY-MM-DD" in native and 'name: /: none chosen$/' in native      # a date by its format, a list by its trigger
    assert native.index('getByRole("radio").first().click') < native.index("Done")
    # Done is pressed only while the options are still showing: a single-choice list closes itself, and
    # an unconditional Done pressed the FORM's own Done and closed the sheet (Gather, "Run an event").
    assert 'getByRole("radio").count()) > 0' in native
    assert "no button after the last field" in native                             # and it says so when it cannot submit


# ── packages: installed when they are not there ────────────────────────────────────────────────

class _Ran:
    def __init__(self, calls, fail=False):
        self.calls, self.fail = calls, fail

    def __call__(self, argv, **kw):
        self.calls.append((argv[1:], Path(kw["cwd"])))
        class P:  # noqa: D401
            returncode = 1 if self.fail else 0
            stdout = ""
            stderr = "ENOTFOUND registry.npmjs.org" if self.fail else ""
        return P()


def _phone(tmp_path, *, modules=None):
    root = tmp_path / "native"
    (root / "app").mkdir(parents=True)
    (root / "package.json").write_text("{}", encoding="utf-8")
    if modules is not None:
        (root / "node_modules").mkdir()
        for name in modules:
            (root / "node_modules" / name).mkdir(parents=True)
    return root


def test_a_phone_app_with_no_packages_gets_them_and_then_the_web_libraries(tmp_path, monkeypatch):
    from services.journey_verifier import native_app

    root, calls = _phone(tmp_path), []
    monkeypatch.setattr(native_app.subprocess, "run", _Ran(calls))

    native_app.ensure_packages(root)

    assert [c[0][0] for c in calls] == ["install", "install"] and all(c[1] == root for c in calls)
    assert "--no-save" not in calls[0][0]                       # the app's own packages are saved as they are
    assert "--no-save" in calls[1][0]                            # the drawing libraries are not the app's to keep
    assert {"react-native-web", "react-dom", "@expo/metro-runtime"} <= set(calls[1][0])


def test_a_phone_app_that_has_everything_installs_nothing(tmp_path, monkeypatch):
    from services.journey_verifier import native_app

    root, calls = _phone(tmp_path, modules=["react-native-web", "react-dom", "@expo/metro-runtime"]), []
    monkeypatch.setattr(native_app.subprocess, "run", _Ran(calls))

    native_app.ensure_packages(root)

    assert calls == []


def test_a_phone_app_with_only_its_own_packages_is_given_just_the_web_libraries(tmp_path, monkeypatch):
    from services.journey_verifier import native_app

    root, calls = _phone(tmp_path, modules=["react-native-web"]), []
    monkeypatch.setattr(native_app.subprocess, "run", _Ran(calls))

    native_app.ensure_packages(root)

    assert len(calls) == 1 and "--no-save" in calls[0][0] and "react-native-web" not in calls[0][0]


def test_when_the_packages_cannot_be_installed_the_report_says_why(tmp_path, monkeypatch):
    from services.journey_verifier import native_app

    monkeypatch.setattr(native_app.subprocess, "run", _Ran([], fail=True))

    with pytest.raises(NativeUnavailable, match="could not be installed.*ENOTFOUND"):
        native_app.ensure_packages(_phone(tmp_path))


def test_the_app_starter_installs_the_packages_before_it_starts_anything(tmp_path, monkeypatch):
    from services.journey_verifier import native_app

    seen = []
    monkeypatch.setattr(native_app, "ensure_packages", lambda root: seen.append(root) or (_ for _ in ()).throw(NativeUnavailable("stop here")))

    with pytest.raises(NativeUnavailable, match="stop here"):
        NativeApp(_phone(tmp_path), "http://127.0.0.1:1").__enter__()

    assert len(seen) == 1


# ── a phone-only app: no website to open ───────────────────────────────────────────────────────

def test_a_phone_only_app_walks_its_phone_screens_and_skips_the_website(tmp_path, monkeypatch):
    from services.blueprint import page_review, verify_run

    class _App:
        base, clone = "http://127.0.0.1:1", None
        def __enter__(self): return self
        def __exit__(self, *a): return False

    ran = []
    monkeypatch.setattr(page_review, "RunningApp", lambda root, **kw: _App())
    monkeypatch.setattr(verify_run, "_walk_journeys", lambda *a, **k: ran.append("web journeys") or {"ran": True, "results": []})
    monkeypatch.setattr(verify_run, "_check_pages", lambda *a, **k: ran.append("pages") or {"ran": True, "checked": 1})
    monkeypatch.setattr(verify_run, "_walk_native_journeys", lambda *a, **k: ran.append("phone journeys") or {"ran": True, "results": []})

    class _Svc:
        import threading
        lock = threading.Lock()
        def __init__(self, surface): self.doc = {"mobile": {"surface": surface}}

    only = verify_run.verify_app(_Svc("native_only"), tmp_path)
    both = verify_run.verify_app(_Svc("web_native"), tmp_path)

    assert ran[:1] == ["phone journeys"] and ran[1:] == ["web journeys", "phone journeys", "pages"]
    assert only["journeys"] == {"ran": False, "skipped": "phone-only"} and only["pages"]["skipped"] == "phone-only"
    assert both["pages"]["ran"] is True


def test_the_report_for_a_phone_only_app_says_so_once_and_does_not_call_it_a_failure():
    from services.blueprint.verify_run import summarize

    said = summarize({"journeys": {"ran": False, "skipped": "phone-only"}, "pages": {"ran": False, "skipped": "phone-only"},
                      "native": {"ran": True, "results": [{"slug": "j", "name": "Join an event", "viewport": "phone",
                                                          "status": "passed", "failing_step": None, "failure": None}]}})

    assert said.count("phone-only app") == 1 and "no website to open" in said
    assert "couldn't try" not in said and "Your phone app: 1 of 1 worked." in said


# ── Tasklane: the web journey, on a phone-sized browser ────────────────────────────────────────

def test_the_link_to_a_record_is_not_the_menus_and_not_a_sibling_page():
    from services.journey_verifier.blueprint_journeys import _record_link

    pages = {"a": {"route": "/boards"}, "b": {"route": "/boards/new"}, "c": {"route": "/boards/[id]"}, "d": {"route": "/account"}}

    link = _record_link("/boards/", pages)

    assert link == 'a[href^="/boards/"]:not([data-nav-item]):not([href="/boards/new"])'
    assert '/account' not in link and '/boards/[id]' not in link


def test_a_slow_first_page_does_not_fail_the_sign_in():
    sign_in = journeys_from_blueprint(DOC)[0].steps[0]

    assert sign_in.kind == "login_as" and sign_in.timeout_ms >= 180_000


# ── Tasklane: a journey that passed without creating anything ─────────────────────────────────

TASKLANE = {
    "roles": [{"id": "ROLE-001", "name": "Individual Task Owner"}],
    "pages": [
        {"id": "PAGE-001", "route": "/boards", "pattern": "entity_list", "data": {"primaryEntity": "ENTITY-002"},
         "sections": [{"key": "list", "shows": "list", "actions": []}]},
        {"id": "PAGE-002", "route": "/boards/new", "pattern": "form", "data": {"primaryEntity": "ENTITY-002"},
         "sections": [{"key": "form", "shows": "form", "actions": ["Create board"]}]},
        {"id": "PAGE-003", "route": "/boards/[id]", "pattern": "record_workspace", "data": {"primaryEntity": "ENTITY-002"},
         "sections": [{"key": "columns", "shows": "board", "actions": ["Add task", "Move task"]}]},
    ],
    "workflows": [
        {"id": "FLOW-001", "name": "Create Board", "trigger": {"detail": "Person submits the Create Board form."},
         "steps": [{"config": {"actionType": "db_insert", "table": "boards"}}]},
        {"id": "FLOW-002", "name": "Add Task", "trigger": {"detail": "Person submits the Add Task form from a column."},
         "steps": [{"config": {"actionType": "db_insert", "table": "tasks"}}]},
    ],
    "flows": [{"id": "JOURNEY-001", "name": "Create Board and Add Tasks", "role": "ROLE-001", "steps": [
        {"does": "opens My Boards and chooses to start a new board", "page": "PAGE-001", "section": "list"},
        {"does": "names the new board and creates it", "page": "PAGE-002", "section": "form", "workflow": "FLOW-001"},
        {"does": "adds tasks into the To do, Doing, and Done columns", "page": "PAGE-003", "section": "columns", "workflow": "FLOW-002"},
    ]}],
}


def test_a_step_worded_differently_from_its_button_still_presses_it_through_the_workflows_name():
    steps = journeys_from_blueprint(TASKLANE)[0].steps
    kinds = [s.kind for s in steps]

    # "creates it" is not "Create board", and "adds tasks" is not "Add task": both used to press nothing
    assert kinds.count("remember_count") == 2 and kinds.count("assert_count_change") == 2
    counted = [s.entity_filter.entity for s in steps if s.kind == "assert_count_change"]
    assert counted == ["boards", "tasks"]


def test_a_page_that_is_the_form_is_filled_not_opened():
    steps = journeys_from_blueprint(TASKLANE)[0].steps
    names = [s.name for s in steps]

    first = names.index("Count boards before")
    assert [s.kind for s in steps[first:first + 3]] == ["remember_count", "fill_form", "assert_count_change"]   # no click on "Create board" first
    tasks = steps[names.index("Count tasks before"):]
    assert [s.kind for s in tasks][:3] == ["remember_count", "click", "fill_form"]               # a column's "Add task" opens its form


def test_the_phone_screens_rule_finds_the_button_by_the_workflows_name_too():
    page = TASKLANE["pages"][1]
    found = native_engineer._unnamed_controls(TASKLANE, page, "export default function S() { return <Button>Save</Button>; }")

    assert len(found) == 1 and '"Create board"' in found[0]


def test_one_journey_may_use_the_whole_time_budget_of_a_slow_first_sign_in():
    import re

    budget = int(re.search(r"timeout: ([\d_]+),", emitter.PLAYWRIGHT_CONFIG_TS).group(1).replace("_", ""))
    assert budget > 180_000 + 60_000        # the sign-in's three minutes, and the journey after it
