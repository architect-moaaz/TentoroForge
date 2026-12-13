"""A customer portal looked at five times (forge-v3, 6syqqixq, 2026-12-13).

"Add the SOW preview…": the page was written in four minutes, then looked at
and rewritten five times — 5, 4, 5, 5, 4 out of 10 — because each look proved
the same fault, word for word ("the page is 409px wide on a 390px screen"),
and a page the browser proves broken kept every look it had. It shipped at
4/10 with the fault, and Smith's report said only that it fixed two compile
errors.

- A fault that comes back unchanged after a rewrite ends the looks; a fault
  that changes (being worked on) keeps them, as a crash did before.
- What the browser still shows at the last look is said in Smith's report.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from services.blueprint import page_look, ui_engineer
from services.blueprint.ui_engineer import compose_page

WIDE = "mobile (390px): the page is 409px wide on a 390px screen, so it scrolls sideways"
LOAD = 'import type { PageContext } from "@/sdk/server";\nexport async function load(ctx: PageContext) { return {}; }\n'
VIEW = '"use client";\nexport default function View() { return <section className="p-6">Portal</section>; }\n'


def _look(score, broken=(), measured=()):
    return {"verdict": "revise", "score": score, "issues": [], "broken": list(broken), "measured": list(measured)}


def test_a_fault_that_comes_back_unchanged_is_not_worth_another_look():
    first, again = _look(5, [WIDE]), _look(4, [WIDE])
    assert page_look.worth_another_look(first, None) is True                  # one rewrite to go
    assert page_look.worth_another_look(again, 5, before=first) is False      # the same fault after it
    moved = _look(4, ["desktop: TypeError: Cannot read properties of undefined (reading 'tone')"])
    assert page_look.worth_another_look(moved, 5, before=first) is True       # a different fault is being worked on


def _doc():
    return {"application": {"id": "t", "name": "SOWs", "description": "SOWs."},
            "data": {"entities": [{"id": "ENTITY-001", "name": "Sow", "fields": [{"name": "title", "type": "string"}]}]},
            "pages": [{"id": "PAGE-016", "name": "Portal", "route": "/portal", "purpose": "The client's portal.",
                       "data": {"primaryEntity": "ENTITY-001"}}],
            "workflows": [], "composition": {"vision": "Plain.", "conventions": []}}


class _Writer:
    max_tokens = 64000

    def __init__(self):
        self.calls = 0

    def __call__(self, *, system, user, schema):
        self.calls += 1
        n = self.calls
        return json.dumps({"rationale": f"try {n}", "edits": [], "load": LOAD,
                           "view": VIEW.replace("Portal", f"Portal {n}"), "needs": []})


def test_the_page_writer_stops_looking_when_the_same_fault_comes_back(monkeypatch, tmp_path):
    monkeypatch.setattr(ui_engineer, "typecheck", lambda *a, **k: [])
    looks = []

    def look_at(doc, page, root, load, view, critic, **k):
        looks.append(view)
        return _look(5 if len(looks) == 1 else 4, [WIDE]), (None, 0.0)
    monkeypatch.setattr(page_look, "look_at", look_at)
    seen = []
    writer = _Writer()
    body, _ = compose_page(_doc(), _doc()["pages"][0], tmp_path, writer, brief="add the SOW preview",
                           current={"load": LOAD, "view": VIEW}, critic=object(), on_look=seen.append)
    assert len(looks) == 2                 # not five
    assert len(seen) == 2 and page_look.faults(seen[-1]) == (WIDE,)
    assert "Portal 1" in body["view"]      # the better-scoring version is the one kept


def test_smith_says_what_the_browser_still_shows(monkeypatch, tmp_path):
    from services.smith import compose, writes
    doc = {"pages": [{"id": "PAGE-016", "route": "/portal"}],
           "pageCode": [{"page": "PAGE-016", "view": "x", "load": "y"}]}
    monkeypatch.setattr("services.blueprint.service.BlueprintService.load",
                        classmethod(lambda cls, output_dir: SimpleNamespace(doc=doc)))
    monkeypatch.setattr(compose, "recode_page", lambda *a, **k: {
        "applied": True, "committed": ["pageCode"], "version": 210, "missing": [],
        "rationale": "Added the full SOW preview with approval.", "still": [WIDE]})
    said = writes.write_page_code(str(tmp_path), "/portal", "add the SOW preview")["said"]
    assert said.startswith("Rewrote **/portal** (version 210): Added the full SOW preview with approval.")
    assert "The browser still shows, at the last look: " + WIDE in said
