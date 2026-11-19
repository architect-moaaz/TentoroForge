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
    assert [s.locator.css for s in opened] == ['a[href^="/events/"]']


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


def test_a_workflow_that_needs_a_form_is_not_confirmed_and_asserts_no_count():
    run = journeys_from_blueprint(DOC)[2]

    new_event = next(s for s in run.steps if s.kind == "click" and s.locator.label == "New event")
    assert new_event.confirms is False   # its dialog is the form, not a question
    assert "remember_count" not in _kinds(run)   # nothing could have changed the count


def test_an_update_changes_a_value_not_a_count_so_it_asserts_no_count():
    run = journeys_from_blueprint(DOC)[2]

    assert [s.entity_filter.entity for s in run.steps if s.kind == "assert_count_change"] == []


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
