"""An edit or a move adds and removes no row, so the journeys for them only opened the control and stopped: "Edit task" pressed, the dialog never
filled, nothing saved, nothing checked. They now finish the action (the edit's form is filled and saved; a move's destination is chosen) and prove
the effect: the saved rows are no longer what they were."""
from __future__ import annotations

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
         "inputs": [{"kind": "record", "entity": "ENTITY-002", "name": "board", "required": True},
                    {"kind": "field", "name": "title", "required": True, "type": "string"}],
         "steps": [{"config": {"actionType": "db_insert", "table": "tasks"}}]},
        {"id": "FLOW-003", "name": "Edit Task", "trigger": {"detail": "Person submits changes.", "kind": "manual"},
         "inputs": [{"kind": "record", "entity": "ENTITY-003", "name": "task", "required": True},
                    {"kind": "field", "name": "title", "required": True, "type": "string"},
                    {"kind": "field", "name": "priority", "required": True, "type": "enum", "options": ["Low", "High"]}],
         "steps": [{"config": {"actionType": "db_update", "table": "tasks"}}]},
        {"id": "FLOW-005", "name": "Move Task", "trigger": {"detail": "Person picks a destination.", "kind": "manual"},
         "inputs": [{"kind": "record", "entity": "ENTITY-003", "name": "task", "required": True},
                    {"kind": "field", "name": "column", "required": True, "type": "enum", "options": ["To do", "Doing", "Done"]}],
         "steps": [{"config": {"actionType": "db_update", "table": "tasks"}}]},
        {"id": "FLOW-007", "name": "Archive Task", "trigger": {"detail": "Person taps Archive.", "kind": "manual"},
         "inputs": [{"kind": "record", "entity": "ENTITY-003", "name": "task", "required": True}],
         "steps": [{"config": {"actionType": "db_update", "table": "tasks"}}]},
    ],
    "flows": [
        {"id": "J-1", "name": "Edit a task", "role": "ROLE-001", "steps": [
            {"does": "opens a task", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
            {"does": "edits it and saves", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-003"}]},
        {"id": "J-2", "name": "Move a task", "role": "ROLE-001", "steps": [
            {"does": "opens a task", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
            {"does": "moves it", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-005"}]},
        {"id": "J-3", "name": "Add a task", "role": "ROLE-001", "steps": [
            {"does": "opens a board", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
            {"does": "adds a task", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-002"}]},
    ],
}


def _kinds(slug, target="web"):
    j = next(j for j in journeys_from_blueprint(DOC, target) if j.slug == slug)
    return j, [s.kind for s in j.steps if s.kind not in ("login_as", "visit", "wait_for_route", "assert_no_console_errors")]


def test_an_edit_fills_its_form_saves_it_and_proves_the_rows_changed():
    j, kinds = _kinds("edit-a-task")
    assert kinds[-4:] == ["remember_count", "click", "fill_form", "assert_rows_changed"]
    click = [s for s in j.steps if s.kind == "click"][-1]
    form = next(s for s in j.steps if s.kind == "fill_form")
    assert click.confirms is False                                  # it opens a dialog; it is not asking "are you sure?"
    assert form.optional is True and form.submit is True            # a form nobody called a form: skipped if none opens
    assert next(s for s in j.steps if s.kind == "assert_rows_changed").entity_filter.entity == "tasks"


def test_a_move_chooses_where_to_and_proves_the_rows_changed():
    j, kinds = _kinds("move-a-task")
    assert kinds[-4:] == ["remember_count", "click", "pick_option", "assert_rows_changed"]
    assert next(s for s in j.steps if s.kind == "pick_option").optional is True
    assert [s for s in j.steps if s.kind == "click"][-1].confirms is False


def test_a_button_that_runs_the_workflow_itself_is_pressed_and_checked_for_its_effect():
    # Archive takes a record and nothing to type or choose: the button does it, and the rows must have changed.
    doc = {**DOC, "flows": [{"id": "J-4", "name": "Archive a task", "role": "ROLE-001", "steps": [
        {"does": "opens a task", "page": "PAGE-003", "section": "columns", "carries": "ENTITY-002"},
        {"does": "archives it", "page": "PAGE-003", "section": "taskDialog", "workflow": "FLOW-007"}]}]}
    doc["pages"][1]["sections"][1]["actions"] = ["Archive task"]
    j = journeys_from_blueprint(doc, "web")[0]
    kinds = [s.kind for s in j.steps]
    assert "fill_form" not in kinds and "pick_option" not in kinds and kinds[-3:-1] == ["click", "assert_rows_changed"]


def test_an_add_is_still_proved_by_its_count_and_not_by_a_fingerprint():
    _, kinds = _kinds("add-a-task")
    assert "assert_count_change" in kinds and "assert_rows_changed" not in kinds


def test_the_driver_takes_a_fingerprint_of_the_rows_and_compares_it():
    assert 'case "assert_rows_changed"' in DRIVER_SPEC_TS and "async function fingerprint" in DRIVER_SPEC_TS
    assert "ctx.prints[step.entity_filter.entity] = await fingerprint(" in DRIVER_SPEC_TS      # taken when the count is remembered
    assert "the saved rows did not change" in DRIVER_SPEC_TS
    assert 'case "pick_option"' in DRIVER_SPEC_TS and "async function pickOption" in DRIVER_SPEC_TS


def test_an_edit_dialogs_submit_is_never_its_delete_button():
    # the first button after the last field of the edit dialog was "Delete", beside "Save changes"
    chooser = DRIVER_SPEC_TS.split("async function fillPlainForm", 1)[1].split("async function fillForm", 1)[0]
    assert "delete|remove|discard" in chooser and "save|submit|update" in chooser
    assert chooser.index("prefer.test(label)") < chooser.index("first || el") or "chosen || first" in chooser


def test_a_failed_save_is_said_in_plain_words():
    said = verify_run._why("Error: tasks: the saved rows did not change")
    assert said == "I did it, but nothing was saved: your tasks are exactly as they were."


def test_each_fill_types_a_value_the_last_one_did_not():
    # The phone-sized run edits the copy of the data the desktop run just edited: the same words change no row, and a form that saved
    # read as "nothing was saved" (Update Profile, 2026-11-30).
    assert "function stamp()" in DRIVER_SPEC_TS
    assert 'control.fill("Journey Test")' not in DRIVER_SPEC_TS and 'control.fill("journey@example.com")' not in DRIVER_SPEC_TS
    assert DRIVER_SPEC_TS.count("`journey${stamp()}@example.com`") == 3 and "rememberEmail(before, mail)" in DRIVER_SPEC_TS
