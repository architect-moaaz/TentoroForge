"""A drawn sidebar's entries are decided with the design's things, and each that goes to a screen is made to go.

The Ditans chat test (2026-12-08): the sidebar was drawn and "Find jobs" was lit, but its entries were not links.
The "what does it do" step read only the page, never the sidebar; the shell's labeller listed the eight top-level
entries and left the five of the submenu as drawn; and the app wrote `"href": "#"` for every one of them, so clicking
"My applications" stayed on the Jobs page. Now the sidebar is asked about once, the shell is told where each entry
goes, and a shell answer that leaves an entry that goes to a screen unmade is refused.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from services.drawn import actions, params
from services.drawn import markup as M


def _item(kind, label, n, region="page", **extra):
    return {"kind": kind, "label": label, "node": f"n{n}", "region": region, "sure": True, **extra}


def _screen(ref, name, items, menu=()):
    return {"ref": ref, "source": "F", "nodeId": ref, "name": name, "items": items, "menu": list(menu)}


MENU = [{**_item("menu item", label, n, "side bar"), "menu": True}
        for n, label in enumerate(["Find jobs", "My applications", "Readiness"], 50)]
JOBS = _screen("2:1", "Jobs", [_item("button", "Search", 1), _item("button", "View", 2, in_list="Job ×4")], MENU)
APPS = _screen("2:3", "My applications", [_item("button", "Open", 3)])


# ── the sidebar is asked about, once, after the screens' own things ─────────────────────────────────────────────

def test_the_sidebars_entries_follow_the_screens_things_and_are_asked_once():
    items, over = actions.numbered([JOBS, APPS])
    assert [i["label"] for i in items] == ["Search", "View", "Open", "Find jobs", "My applications", "Readiness"]
    assert [i.get("menu") for i in items] == [None, None, None, True, True, True]
    assert over == {}, "the sidebar's entries are not what a dialog shares with its page"
    prompt = actions.user_prompt([JOBS, APPS], items, over)
    assert "THE SIDE BAR" in prompt and '4. menu item "Find jobs"' in prompt
    assert prompt.index("ON 2:1 Jobs") < prompt.index("THE SIDE BAR"), "the page's own things come first"


def test_the_scan_reads_the_sidebar_from_the_first_screen_that_has_it():
    """Every screen is drawn with the same sidebar: asked on each, it would be answered five times over."""
    seen: set = set()
    shared = [{"kind": "menu item", "label": "Home", "node": "a", "region": "side bar", "sure": True}]
    firsts = []
    for ref in ("2:1", "2:3"):
        mine = [{**i, "menu": True} for i in shared if (i["label"], "") not in seen]
        seen |= {(i["label"], "") for i in mine}
        firsts.append((ref, [i["label"] for i in mine]))
    assert firsts == [("2:1", ["Home"]), ("2:3", [])]


def test_the_model_is_told_how_to_answer_for_the_sidebar():
    assert "side bar's entries" in actions.SYSTEM and "`later`" in actions.SYSTEM


# ── what was decided stays with the shell ───────────────────────────────────────────────────────────────────────

ANSWERS = [{"n": 1, "kind": "search", "entity": "Job", "field": "title"},
           {"n": 2, "kind": "navigate", "to": "2:3"},
           {"n": 3, "kind": "navigate", "to": "2:1"},
           {"n": 4, "kind": "navigate", "to": "2:1"},
           {"n": 5, "kind": "navigate", "to": "2:3"},
           {"n": 6, "kind": "later", "does": "the readiness check"}]


def _decided():
    items, over = actions.numbered([JOBS, APPS])
    assert actions.check(ANSWERS, items, [JOBS, APPS]) == []
    return actions.actions_by_frame(ANSWERS, items, over, [JOBS, APPS])


def test_a_sidebar_decision_is_marked_and_stays_off_the_screens_links_and_words():
    decided = _decided()
    menu = [a for a in decided["2:1"] if a.get("menu")]
    assert [(a["label"], a["kind"]) for a in menu] == [("Find jobs", "navigate"), ("My applications", "navigate"),
                                                         ("Readiness", "later")]
    doc = {"designSources": [{"id": "FIGMA-001", "type": "figma", "treatAs": "specification", "fileKey": "k",
                              "frames": [{"nodeId": "2:1", "name": "Jobs"}, {"nodeId": "2:3", "name": "Apps"}]}]}
    frame = actions.with_actions(doc, decided)[0]["frames"][0]
    assert [link["via"] for link in frame["links"]] == ["View"], "the entries are the shell's, not this screen's links"
    names = {"2:1": "Jobs", "2:3": "My applications"}
    assert not any("Find jobs" in line for line in actions.lines_for(frame, names)), "a screen is not told them"
    assert "“Find jobs” goes to Jobs (frame 2:1)." in actions.lines_for(frame, names, menu=True)


def test_the_sidebars_decisions_are_read_from_whichever_frame_they_were_asked_on():
    doc = {"designSources": [{"id": "F", "frames": [
        {"nodeId": "2:1", "actions": [{"label": "Find jobs", "kind": "navigate", "to": "2:1", "menu": True},
                                       {"label": "Search", "kind": "search", "entity": "Job", "field": "title"}]},
        {"nodeId": "2:3", "portal": "Employer",
         "actions": [{"label": "Team", "kind": "navigate", "to": "2:3", "menu": True}]}]}]}
    assert [e["label"] for e in actions.menu_entries(doc)] == ["Find jobs", "Team"]
    assert [e["label"] for e in actions.menu_entries(doc, "Employer")] == ["Team"], "a portal's own sidebar"


# ── the shell's answer is checked ───────────────────────────────────────────────────────────────────────────────

SHELL = '''export default function DrawnShell() {
  return (
    <div className="flex flex-row">
      <div className="flex flex-col">
        <div className="flex flex-row">
          <p className="t">Home</p>
        </div>
        <div className="flex flex-row">
          <p className="t">My Jobs</p>
        </div>
        <div className="flex flex-col">
          <div className="flex flex-row">
            <p className="t">Find jobs</p>
          </div>
          <div className="flex flex-row">
            <p className="t">My applications</p>
          </div>
        </div>
      </div>
      <div className="flex-1">{props.children}</div>
    </div>
  );
}
'''
# 1 shell · 3 Home row · 4 "Home" · 5 My Jobs row · 6 "My Jobs" · 7 submenu · 8 Find jobs row · 9 · 10 My apps row · 11


def _reply(*, actions_=(), rows=("3", "5")):
    return {"contract": {"data": [{"name": "nav", "kind": "list", "label": "Menu",
                                   "fields": [{"name": "label", "label": "Label", "type": "string"}]}],
                         "actions": [{"name": "onNav", "label": "Open", "kind": "navigate", "on": "nav", "nodes": ["3"]},
                                     *actions_]},
            "lists": [{"prop": "nav", "rows": list(rows)}],
            "values": [{"node": "4", "expr": "row.label"}], "inputs": [], "shows": [], "leave_out": [], "controls": []}


def _go(name, label, node, kind="navigate"):
    return {"name": name, "label": label, "kind": kind, "nodes": [node]}


ALL = ["Home", "My Jobs", "Find jobs", "My applications"]


def _entry(problem):
    """The entry a refusal names: the words between the first pair of quotes."""
    return problem.split("“")[1].split("”")[0]


def test_a_shell_that_leaves_a_submenu_entry_as_drawn_is_refused_by_name():
    out, problems = params.apply(SHELL, _reply(), "DrawnShell", children=True, required=ALL)
    assert out is None
    assert len(problems) == 2, "the two entries of the menu's own level are rows; the submenu's are not made"
    assert any("“Find jobs”" in p for p in problems) and any("“My applications”" in p for p in problems)
    assert "its own action of kind `navigate`" in problems[0], "told what to do about it"


def test_a_submenu_entry_made_its_own_navigate_action_passes_and_is_wired():
    reply = _reply(actions_=[_go("onFindJobs", "Find jobs", "8"), _go("onMyApplications", "My applications", "10")])
    out, problems = params.apply(SHELL, reply, "DrawnShell", children=True, required=ALL)
    assert problems == [] and out is not None
    assert "onFindJobs" in out["code"] and "onMyApplications" in out["code"], "each entry presses its own action"


def test_an_action_that_is_not_a_navigate_or_not_named_by_its_words_does_not_count():
    wrong_kind = _reply(actions_=[_go("onFindJobs", "Find jobs", "8", "run"),
                                  _go("onMyApplications", "My applications", "10")])
    _, problems = params.apply(SHELL, wrong_kind, "DrawnShell", children=True, required=ALL)
    assert [_entry(p) for p in problems] == ["Find jobs"]
    other_words = _reply(actions_=[_go("onFindJobs", "Jobs", "8"), _go("onMyApplications", "My applications", "10")])
    _, problems = params.apply(SHELL, other_words, "DrawnShell", children=True, required=ALL)
    assert [_entry(p) for p in problems] == ["Find jobs"]


def test_one_element_holding_two_entries_makes_neither_go():
    """The submenu answered as one row of the menu: it holds both entries' words, so it is nobody's link."""
    reply = _reply(actions_=[_go("onSub", "Find jobs", "7")])
    _, problems = params.apply(SHELL, reply, "DrawnShell", children=True, required=ALL)
    assert sorted(_entry(p) for p in problems) == ["Find jobs", "My applications"]


def test_an_entry_the_design_says_goes_nowhere_is_not_asked_for():
    """Only the entries decided `navigate` are required: a logo, a badge, an entry for a screen not drawn is not."""
    out, problems = params.apply(SHELL, _reply(), "DrawnShell", children=True, required=["Home", "My Jobs"])
    assert problems == [] and out is not None
    out, problems = params.apply(SHELL, _reply(), "DrawnShell", children=True, required=[])
    assert problems == [] and out is not None, "a design with no decisions is converted as before"


def test_the_shell_is_told_where_each_entry_goes_and_a_screen_is_not():
    lines = ["“Find jobs” goes to Jobs (frame 2:1)."]
    shell = params.user_prompt("DrawnShell", SHELL, heading="shell", links=[], components={}, menu=lines)
    assert "Where each entry of the sidebar goes" in shell and "goes to Jobs" in shell
    screen = params.user_prompt("JobsView", SHELL, heading="Jobs", links=[], components={})
    assert "Where each entry of the sidebar goes" not in screen
    assert "EVERY ENTRY THAT GOES TO A SCREEN MUST GO" in params._SHELL


def test_the_labeller_is_asked_again_with_the_entries_named_until_the_shell_is_right(monkeypatch):
    asked: list[str] = []
    good = _reply(actions_=[_go("onFindJobs", "Find jobs", "8"), _go("onMyApplications", "My applications", "10")])

    def client(*, system, user, schema):
        asked.append(user)
        return SimpleNamespace(text=json.dumps(_reply() if len(asked) == 1 else good), usage=None)

    out = params.parameterise(client, "DrawnShell", SHELL, heading="shell", image=None, links=[], components={},
                              children=True, menu=["“Find jobs” goes to Jobs (frame 2:1)."], required=ALL)
    assert out["rounds"] == 2
    assert "“My applications” goes to a screen the design draws" in asked[1], "the refusal names the entry"
    assert "Where each entry of the sidebar goes" in asked[0]


# ── the app writes the links ────────────────────────────────────────────────────────────────────────────────────

def _app():
    frames = [{"nodeId": "2:1", "name": "Jobs", "looksLikeScreen": True,
               "actions": [{"label": "Find jobs", "kind": "navigate", "to": "2:1", "menu": True},
                           {"label": "My applications", "kind": "navigate", "to": "2:3", "menu": True},
                           {"label": "Readiness", "kind": "later", "does": "readiness", "menu": True}]},
              {"nodeId": "2:3", "name": "My applications", "looksLikeScreen": True}]
    shell = {"key": "shell", "kind": "shell", "name": "DrawnShell", "frame": "F/2:1",
             "contract": {"data": [], "actions": [{"name": "onMyApplications", "label": "My applications",
                                                    "kind": "navigate"}, {"name": "onReadiness", "label": "Readiness",
                                                                          "kind": "navigate"}]},
             "sample": {"nav": [{"label": "My Jobs"}, {"label": "Find jobs"}, {"label": "Readiness"}]}}
    doc = {"designSources": [{"id": "F", "type": "figma", "treatAs": "specification", "fileKey": "k",
                              "frames": frames}],
           "pages": [{"id": "PAGE-001", "name": "Jobs", "route": "/jobs", "figmaFrame": "2:1"},
                     {"id": "PAGE-002", "name": "Applications", "route": "/applications", "figmaFrame": "2:3"}],
           "drawnViews": [shell]}
    return doc, shell


def test_an_entry_the_design_sends_to_a_screen_opens_that_screens_page():
    from services.drawn.project import action_routes, nav_routes

    doc, shell = _app()
    by_label = {row["label"]: row["href"] for row in nav_routes(doc, shell)}
    assert by_label["Find jobs"] == "/jobs", "named by no page, led by the design's own decision"
    assert by_label["Readiness"] == "#", "decided `later`: the design draws no screen for it, so it goes nowhere"
    assert by_label["My Jobs"] == "#"
    assert action_routes(doc, shell) == {"onMyApplications": "/applications"}, "a submenu entry's own action goes too"
