"""What each thing on a drawn design does is decided once, for every screen, before any screen is built.

The Ditans candidate flow (2026-12-07): five screens, no prototype link. Labelled a screen at a time, only "View"
was recorded; "Apply now", "Accept offer" and "Send request" had no process yet, were left out, and so nothing ever
asked for the workflows behind them. `design_actions` finds what can be touched by code, asks one model call what
each does, checks the answer by code, and keeps it on the frames for the labeller and the flow document.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from services.blueprint import orchestrator
from services.drawn import actions
from services.drawn.params import user_prompt


def _screen(ref, name, *items):
    return {"ref": ref, "source": "FIGMA-001", "nodeId": ref, "name": name,
            "items": [{"kind": k, "label": label, "node": f"{ref}-{n}", "region": "page", "sure": True, **extra}
                      for n, (k, label, extra) in enumerate(items)]}


JOBS = _screen("2:2180", "Jobs", ("text box", "ICU nurse", {}), ("button", "Search", {}),
               ("tick box", "Rotating", {"group": "SHIFT"}), ("button", "View", {"in_list": "Job ×4"}))
DETAILS = _screen("2:2348", "Job details", ("button", "Apply now", {}), ("button", "Share", {}))
OFFER = _screen("2:2592", "Offer", ("button", "Accept offer", {}), ("button", "Discuss terms", {}),
                ("button", "Decline offer", {}))
DIALOG = _screen("2:2696", "Discuss terms", ("button", "Accept offer", {}), ("button", "Discuss terms", {}),
                 ("button", "Decline offer", {}), ("button", "Cancel", {}), ("button", "Send request", {}))
SCREENS = [JOBS, DETAILS, OFFER, DIALOG]

GOOD = [
    {"n": 1, "kind": "search", "entity": "Job", "field": "title,employerName"},
    {"n": 2, "kind": "search", "entity": "Job", "field": "title,employerName"},
    {"n": 3, "kind": "filter", "entity": "Job", "field": "shift", "value": "Rotating"},
    {"n": 4, "kind": "navigate", "to": "2:2348"},
    {"n": 5, "kind": "run", "does": "creates an Application for this job", "entity": "Application"},
    {"n": 6, "kind": "later", "does": "share a link to the job"},
    {"n": 7, "kind": "run", "does": "accepts the offer", "entity": "Offer"},
    {"n": 8, "kind": "open", "to": "2:2696"},
    {"n": 9, "kind": "run", "does": "declines the offer", "entity": "Offer"},
    {"n": 10, "kind": "close"},
    {"n": 11, "kind": "submit", "does": "sends the proposed terms", "entity": "TermsRequest"},
]


def test_a_dialog_drawn_over_its_page_is_asked_only_what_it_adds():
    items, over = actions.numbered(SCREENS)
    assert over == {"2:2696": "2:2592"}, "the dialog's frame holds every thing of the offer page"
    on_dialog = [i["label"] for i in items if i["ref"] == "2:2696"]
    assert on_dialog == ["Cancel", "Send request"]
    assert len(items) == 11


def test_the_answer_is_checked_by_code():
    items, _ = actions.numbered(SCREENS)
    assert actions.check(GOOD, items, SCREENS) == []
    bad = [dict(a) for a in GOOD if a["n"] != 6]
    bad[3] = {"n": 4, "kind": "navigate", "to": "9:9"}
    bad[4] = {"n": 5, "kind": "run"}
    problems = actions.check(bad, items, SCREENS)
    assert "6: not answered" in problems
    assert any(p.startswith("4: navigate needs `to`") for p in problems), "a frame that is not drawn"
    assert any(p.startswith("5: run needs `does`") for p in problems)


class _Model:
    """Answers wrong once, then right: the step asks again with the reasons."""
    accepts_images = False

    def __init__(self):
        self.asked: list[str] = []

    def __call__(self, *, system, user, schema):
        self.asked.append(user)
        answers = GOOD[:-1] if len(self.asked) == 1 else GOOD
        return SimpleNamespace(text=json.dumps({"answers": answers}), usage=None)


def test_one_call_decides_the_whole_design_and_a_refusal_is_asked_again(monkeypatch):
    monkeypatch.setattr(actions, "scan", lambda doc, out: SCREENS)
    model = _Model()
    decided, left = actions.decide(model, {}, "out", brief="After applying, show My applications.")
    assert left == [] and len(model.asked) == 2
    assert "11: not answered" in model.asked[1], "told what was wrong"
    assert "After applying, show My applications." in model.asked[0], "the person's own words reach it"
    apply = next(a for a in decided["2:2348"] if a["label"] == "Apply now")
    assert apply == {"label": "Apply now", "nodeId": "2:2348-0", "kind": "run",
                     "does": "creates an Application for this job", "entity": "Application"}
    view = next(a for a in decided["2:2180"] if a["label"] == "View")
    assert view["each"] is True and view["to"] == "2:2348"
    labels = [a["label"] for a in decided["2:2696"]]
    assert labels[:3] == ["Accept offer", "Discuss terms", "Decline offer"], "the page's buttons, under the dialog"


def test_the_decisions_are_kept_on_the_frames_and_read_out_to_the_labeller(monkeypatch):
    monkeypatch.setattr(actions, "scan", lambda doc, out: SCREENS)
    decided, _ = actions.decide(lambda **k: SimpleNamespace(text=json.dumps({"answers": GOOD}), usage=None), {}, "o")
    doc = {"designSources": [{"id": "FIGMA-001", "type": "figma", "treatAs": "specification", "fileKey": "k",
                              "frames": [{"nodeId": s["ref"], "name": s["name"]} for s in SCREENS]}]}
    rows = actions.with_actions(doc, decided)
    frames = {f["nodeId"]: f for f in rows[0]["frames"]}
    assert "actions" not in doc["designSources"][0]["frames"][0], "the document is not changed in place"
    lines = actions.lines_for(frames["2:2180"], {s["ref"]: s["name"] for s in SCREENS})
    assert "“View” (on each row: that row's record) goes to Job details (frame 2:2348)." in lines
    assert "“Rotating” under SHIFT filters Job by shift = Rotating." in lines
    markup = "export default function JobsView() {\n  return (\n    <div>Jobs</div>\n  );\n}\n"
    prompt = user_prompt("JobsView", markup, heading="Jobs", links=[], components={}, decided=lines)
    assert "decided for the whole design" in prompt and "goes to Job details" in prompt


def test_it_runs_before_the_screens_are_built_and_writes_only_its_own_section():
    assert "design_actions" in orchestrator.DAG["drawn_views"].depends_on
    assert orchestrator.DAG["design_actions"].optional, "without it the frames are converted as before"
    assert orchestrator.write_overlaps() == []


def test_a_dialog_opened_from_a_page_is_offered_to_the_planner_as_part_of_that_page(monkeypatch):
    """With no prototype link drawn, the decided "Discuss terms opens 2:2696" becomes the overlay link the page
    planner reads (`openedFrom`): the dialog is evidence of the Offer page, not a page of its own."""
    from services.blueprint.page_planner import _screen_frames, frame_slots

    monkeypatch.setattr(actions, "scan", lambda doc, out: SCREENS)
    decided, _ = actions.decide(lambda **k: SimpleNamespace(text=json.dumps({"answers": GOOD}), usage=None), {}, "o")
    doc = {"designSources": [{"id": "FIGMA-001", "type": "figma", "treatAs": "specification", "fileKey": "k",
                              "frames": [{"nodeId": s["ref"], "name": s["name"], "looksLikeScreen": True}
                                         for s in SCREENS]}]}
    doc["designSources"] = actions.with_actions(doc, decided)
    frames = {f["nodeId"]: f for f in doc["designSources"][0]["frames"]}
    assert {"to": "2:2696", "kind": "overlay", "via": "Discuss terms"} in frames["2:2592"]["links"]
    assert {"to": "2:2348", "kind": "navigate", "via": "View"} in frames["2:2180"]["links"]
    assert not any(link["to"] == "2:2696" for link in frames["2:2696"]["links"]), "never a link to itself"

    slots = {s["figmaFrame"]: s for s in frame_slots(_screen_frames(doc, specification=True), doc=doc)}
    assert slots["2:2696"]["openedFrom"] == [{"from": "2:2592", "kind": "overlay", "via": "Discuss terms"}]
    assert slots["2:2348"]["reachedFrom"] == [{"from": "2:2180", "via": "View"}]


def test_a_link_the_designer_drew_is_kept_and_not_repeated():
    drawn = [{"to": "2:2696", "kind": "overlay", "via": "Discuss terms"}]
    out = actions.links_with(drawn, [{"label": "Discuss terms", "kind": "open", "to": "2:2696"},
                                     {"label": "Accept offer", "kind": "run", "does": "accepts"}], "2:2592")
    assert out == drawn


def test_a_connected_design_is_not_mistaken_for_one_already_decided():
    """Connecting a design writes `designSources`, the section this step writes into: read as "it ran", the first
    build from the chat skipped deciding what the buttons do (Ditans chat test, 2026-12-08)."""
    frames = [{"nodeId": "2:2180", "name": "Jobs", "looksLikeScreen": True}]
    doc = {"designSources": [{"id": "FIGMA-001", "type": "figma", "treatAs": "specification", "frames": frames}]}
    assert "design_actions" not in orchestrator.completed_nodes(doc)
    frames[0]["actions"] = [{"label": "View", "kind": "navigate", "to": "2:2348"}]
    assert "design_actions" in orchestrator.completed_nodes(doc)
