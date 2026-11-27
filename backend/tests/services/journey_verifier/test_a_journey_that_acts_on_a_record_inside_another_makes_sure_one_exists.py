"""A journey that edits a task on a board needs a task to be there. A new app has none, and the first board of a list may
be empty: taskMate's "Track Due Dates" and "Move Task" opened an empty board and looked for "Edit task" / "Move task" on it
(2026-11-27). The journey now opens a board that has tasks, and when none does it adds one through the page. When that does
not work it says so in plain words and does not send a good page to the model to be rewritten.
"""
from __future__ import annotations

from services.blueprint import journey_fix as jf
from services.blueprint import verify_run
from services.journey_verifier.blueprint_journeys import journeys_from_blueprint
from services.journey_verifier.emitter import DRIVER_SPEC_TS

DOC = {
    "roles": [{"id": "ROLE-001", "name": "Owner"}],
    "pages": [
        {"id": "PAGE-001", "route": "/boards", "pattern": "dashboard", "data": {"primaryEntity": "ENTITY-002"},
         "sections": [{"key": "list", "shows": "list", "actions": []}]},
        {"id": "PAGE-003", "route": "/boards/[id]", "pattern": "record_workspace", "data": {"primaryEntity": "ENTITY-003"},
         "sections": [{"key": "columns", "shows": "board", "actions": ["Add task", "Move task"]},
                      {"key": "taskDialog", "shows": "record", "actions": ["Add task", "Edit task", "Move task"]}]},
    ],
    "workflows": [
        {"id": "FLOW-002", "name": "Add Task", "trigger": {"detail": "Person submits the Add Task form.", "kind": "manual"},
         "inputs": [{"kind": "record", "entity": "ENTITY-002", "name": "board", "required": True}],
         "steps": [{"config": {"actionType": "db_insert", "table": "tasks"}}]},
        {"id": "FLOW-003", "name": "Edit Task", "trigger": {"detail": "Person submits changes.", "kind": "manual"},
         "inputs": [{"kind": "record", "entity": "ENTITY-003", "name": "task", "required": True}],
         "steps": [{"config": {"actionType": "db_query", "table": "boards"}},
                   {"config": {"actionType": "db_update", "table": "tasks"}}]},
    ],
    "flows": [
        {"id": "JOURNEY-002", "name": "Track Due Dates", "role": "ROLE-001", "steps": [
            {"does": "opens a task card from a column", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
            {"does": "sets the due date and saves", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-003"},
        ]},
        {"id": "JOURNEY-001", "name": "Add Tasks", "role": "ROLE-001", "steps": [
            {"does": "opens a board", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
            {"does": "adds a task", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-002"},
        ]},
    ],
}


def _journey(slug, target="web"):
    return next(j for j in journeys_from_blueprint(DOC, target) if j.slug == slug)


def test_a_step_on_a_task_is_preceded_by_making_sure_there_is_one():
    steps = _journey("track-due-dates").steps
    kinds = [s.kind for s in steps]
    ensure = steps[kinds.index("ensure_rows")]
    assert ensure.entity_filter.entity == "tasks" and ensure.route == "/boards/"
    assert ensure.locator.label == "Add task"                       # how a person adds one on this page
    assert kinds.index("ensure_rows") < kinds.index("click", kinds.index("ensure_rows"))     # before the Edit task press


def test_the_board_opened_is_one_that_has_tasks():
    opener = next(s for s in _journey("track-due-dates").steps if s.kind == "click" and s.prefer_rows_of)
    assert opener.prefer_rows_of == "tasks" and opener.route == "/boards/"
    assert opener.to_dict()["prefer_rows_of"] == "tasks"


def test_the_phone_app_makes_sure_too_but_its_cards_are_not_links_so_it_takes_the_first():
    steps = _journey("track-due-dates", "native").steps
    assert any(s.kind == "ensure_rows" for s in steps)
    assert not any(s.prefer_rows_of for s in steps)


def test_a_step_that_adds_a_task_does_not_need_one_to_exist():
    # Add Task takes a BOARD (the one opened): nothing is inside it yet, and nothing is added first.
    assert not any(s.kind == "ensure_rows" for s in _journey("add-tasks").steps)


def test_the_driver_knows_the_new_step_and_asks_only_questions_of_the_data():
    assert 'case "ensure_rows"' in DRIVER_SPEC_TS and "prefer_rows_of" in DRIVER_SPEC_TS
    assert "information_schema.columns" in DRIVER_SPEC_TS             # the column that joins a task to its board is looked up
    assert "journey needs data:" in DRIVER_SPEC_TS                     # and a failure says so


def test_a_journey_that_found_nothing_to_work_on_is_said_plainly_and_is_not_a_page_to_fix():
    said = "Error: journey needs data: there was no task here to act on, and adding one did not save"
    assert verify_run._plain(said) == "There was nothing to work on: there was no task here to act on, and adding one did not save"
    row = {"slug": "t", "name": "T", "viewport": "desktop", "status": "failed", "failing_step": "Make sure there is a task to act on",
           "failure": said}
    assert jf.failures_of({"journeys": {"ran": True, "results": [row]}}) == []
