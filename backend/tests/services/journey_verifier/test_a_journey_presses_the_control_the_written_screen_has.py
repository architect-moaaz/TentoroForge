"""The Blueprint names an action ("Edit task"); the screen's writer worded its button ("Open <task>"). The journeys failed on the
name, not on what the app does (taskMate phone app, 2026-11-27). The Blueprint still says WHAT is done; the written code says
WHICH CONTROL does it: kept when the name is already on the screen, found in the code when one control plainly runs the
workflow, and otherwise picked by one small model call whose answer must be one of the screen's own controls.
"""
from __future__ import annotations

import json

import pytest

from services.journey_verifier import control_resolver as cr
from services.journey_verifier.spec import Journey, Locator, Step

BOARD = '''
export default function ScreenPage() {
  const moveWf = useWorkflow(workflows.moveTask, { successMessage: "Task moved" });
  return (
    <Screen>
      <TouchableOpacity onPress={() => setEditTask(task)} accessibilityRole="button" accessibilityLabel={`Open ${task.title}`}>
        <Text>{task.title}</Text>
      </TouchableOpacity>
      <Button variant="ghost" onPress={() => setMoveTask(task)}>Move to…</Button>
      <Button variant="ghost" onPress={() => setAddColumn(col)}>Add task</Button>
      <Sheet visible={editTask !== null} title="Task details">
        <WorkflowForm workflow={workflows.editTask} fields={{ title: { label: "Title" } }} submitLabel="Save changes" />
        <Button onPress={async () => { await moveWf.run({ task: editTask.id, column: c }); }}>{`Move to ${c}`}</Button>
      </Sheet>
    </Screen>
  );
}
'''

PROFILE = '''
export default function ScreenPage() {
  return (
    <Screen>
      <WorkflowForm workflow={workflows.updateProfile} fields={{}} submitLabel="Save changes" successMessage="Profile updated" />
    </Screen>
  );
}
'''

DELETE = '''
function Row({ task }) {
  const del = useWorkflow(workflows.deleteTask);
  async function remove() { await del.run({ task: task.id }); }
  return <button type="button" onClick={remove} aria-label="Remove it">Bin</button>;
}
'''


def _doc(code_by_page):
    return {
        "workflows": [{"id": "FLOW-003", "name": "Edit Task", "purpose": "Change a task."},
                      {"id": "FLOW-005", "name": "Move Task", "purpose": "Move a task."},
                      {"id": "FLOW-006", "name": "Update Profile", "purpose": "Change the profile."},
                      {"id": "FLOW-004", "name": "Delete Task", "purpose": "Remove a task."}],
        "nativeCode": [{"page": p, "screen": c} for p, c in code_by_page.items()],
    }


def _journey(label, wf, page, name="does it"):
    return Journey(slug="j", name="J", actor="A", steps=[
        Step(kind="click", name=name, locator=Locator(role="button", label=label), workflow=wf, page=page, confirms=True)])


def test_what_is_inside_a_sheet_is_not_what_the_screen_shows():
    shown = cr.hide_overlays(BOARD)
    assert "Save changes" not in shown and "Task details" not in shown and "Open" in shown


def test_a_control_is_named_by_its_aria_label_then_its_words_and_a_template_keeps_its_fixed_start():
    names = sorted(c.label for c in cr.controls_in(cr.hide_overlays(BOARD)))
    assert names == ["Add task", "Move to…", "Open"]


def test_the_control_that_runs_a_workflow_is_found_in_the_code():
    assert cr.runs_workflow(cr.hide_overlays(PROFILE), "updateProfile", "Update Profile") == ["Save changes"]
    assert cr.runs_workflow(DELETE, "deleteTask") == ["Remove it"]          # a button whose handler runs it
    assert cr.runs_workflow(cr.hide_overlays(BOARD), "editTask") == []      # its form is inside a sheet: something must open it


def test_a_name_already_on_the_screen_is_kept_and_nothing_is_asked():
    asked = []
    cr.set_asker(lambda s, u: asked.append(u) or "{}")
    try:
        j = _journey("Add task", "FLOW-003", "PAGE-003")
        report = cr.resolve_controls(_doc({"PAGE-003": BOARD}), [j], "native")
    finally:
        cr.set_asker(None)
    assert report["kept"] and not asked and j.steps[0].locator.label == "Add task"


def test_one_control_that_plainly_runs_the_workflow_is_used_with_no_model():
    asked = []
    cr.set_asker(lambda s, u: asked.append(u) or "{}")
    try:
        j = _journey("Update profile", "FLOW-006", "PAGE-004")
        report = cr.resolve_controls(_doc({"PAGE-004": PROFILE}), [j], "native")
    finally:
        cr.set_asker(None)
    assert j.steps[0].locator.label == "Save changes" and report["code"] and not asked


def test_when_the_code_cannot_tell_the_small_model_picks_among_the_screens_controls(tmp_path):
    seen = []

    def haiku(system, user):
        seen.append(user)
        return json.dumps({"label": "Open"})

    cr.set_asker(haiku)
    try:
        j = _journey("Edit task", "FLOW-003", "PAGE-003", "sets the due date and saves")
        report = cr.resolve_controls(_doc({"PAGE-003": BOARD}), [j], "native", cache_path=tmp_path / "controls.json")
    finally:
        cr.set_asker(None)
    assert j.steps[0].locator.label == "Open" and report["model"]
    assert j.steps[0].confirms is False       # it opens what does the work: pressed once, never "until the app answers"
    # the model was shown the step and ONLY what the screen shows (nothing from inside the sheet)
    assert "sets the due date and saves" in seen[0] and "- Move to…" in seen[0] and "Save changes" not in seen[0]


def test_a_name_the_model_invents_is_thrown_away_and_the_step_keeps_the_blueprints(tmp_path):
    cr.set_asker(lambda s, u: json.dumps({"label": "Edit this task now"}))
    try:
        j = _journey("Edit task", "FLOW-003", "PAGE-003")
        report = cr.resolve_controls(_doc({"PAGE-003": BOARD}), [j], "native", cache_path=tmp_path / "c.json")
    finally:
        cr.set_asker(None)
    assert j.steps[0].locator.label == "Edit task" and report["unresolved"] and not report["model"]


def test_a_model_that_cannot_be_reached_leaves_the_step_as_it_was(tmp_path):
    def down(system, user):
        raise RuntimeError("the model's account has no credit left")

    cr.set_asker(down)
    try:
        j = _journey("Edit task", "FLOW-003", "PAGE-003")
        cr.resolve_controls(_doc({"PAGE-003": BOARD}), [j], "native", cache_path=tmp_path / "c.json")
    finally:
        cr.set_asker(None)
    assert j.steps[0].locator.label == "Edit task"


def test_the_same_screen_is_never_asked_about_twice(tmp_path):
    calls = []
    cr.set_asker(lambda s, u: calls.append(1) or json.dumps({"label": "Open"}))
    path = tmp_path / "controls.json"
    try:
        for _ in range(2):
            cr.resolve_controls(_doc({"PAGE-003": BOARD}), [_journey("Edit task", "FLOW-003", "PAGE-003")], "native", cache_path=path)
    finally:
        cr.set_asker(None)
    assert len(calls) == 1 and path.is_file()
    # ...and a changed screen is asked again
    cr.set_asker(lambda s, u: calls.append(1) or json.dumps({"label": "Open"}))
    try:
        cr.resolve_controls(_doc({"PAGE-003": BOARD + "\n// changed"}), [_journey("Edit task", "FLOW-003", "PAGE-003")], "native", cache_path=path)
    finally:
        cr.set_asker(None)
    assert len(calls) == 2


def test_a_press_with_no_workflow_or_no_screen_code_is_left_alone():
    j = Journey(slug="j", name="J", actor="A", steps=[
        Step(kind="click", locator=Locator(role="button", label="Edit task"), page="PAGE-003")])      # no workflow
    assert cr.resolve_controls(_doc({"PAGE-003": BOARD}), [j], "native") == {"kept": [], "code": [], "model": [], "unresolved": []}
    assert j.steps[0].locator.label == "Edit task"
