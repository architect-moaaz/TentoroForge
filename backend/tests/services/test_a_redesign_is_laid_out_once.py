"""A redesign that took 3h20m (forge-v3, 6syqqixq "SOW app", 2026-12-13).

"Redesign the website based on the attached Design Language": Smith laid every
screen out, looked, re-decided the look and laid every screen out again; then
spent fifty minutes on one screen, whose writer was refused seven rounds
running with the same words — "the rewrite took away what the page had" —
for buttons it had kept, in one of the screen's part files.

- A change is held to the whole screen, parts and all, not to `view.tsx`.
- A round that lost something is set aside: the next starts from the page that
  still has it.
- The same refusal twice is told to take another way; three times, the rounds
  stop and say so instead of repeating it.
- A new look says it reaches every screen through the tokens, and the tool
  that lays screens out says to settle the look first, and lay them out once.
"""
from __future__ import annotations

import json

import pytest

from services.blueprint import ui_engineer
from services.blueprint.ui_engineer import compose_page

LOAD = 'import type { PageContext } from "@/sdk/server";\nexport async function load(ctx: PageContext) { return {}; }\n'

BUTTONS = '''<Button onClick={() => save()}>Save draft</Button>
<Button onClick={() => send()}>Send for e-signature</Button>'''

# the duplicate: the view and its part both draw the buttons
VIEW_WITH_COPY = f'"use client";\nexport default function View() {{ return <section>{BUTTONS}<Drafts /></section>; }}\n'
VIEW_WITHOUT = '"use client";\nexport default function View() { return <section><Drafts /></section>; }\n'
PART = f'"use client";\nexport function Drafts() {{ return <div>{BUTTONS}</div>; }}\n'


def _doc():
    return {
        "application": {"id": "t", "name": "SOWs", "description": "Statements of work."},
        "data": {"entities": [{"id": "ENTITY-001", "name": "Sow", "fields": [
            {"name": "title", "type": "string", "required": True}]}]},
        "pages": [{"id": "PAGE-001", "name": "Builder", "route": "/sows/builder", "purpose": "Build a SOW.",
                   "data": {"primaryEntity": "ENTITY-001"}}],
        "workflows": [],
        "composition": {"vision": "Plain.", "conventions": []},
    }


class _Client:
    max_tokens = 64000

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, *, system, user, schema):
        self.calls.append(user)
        return json.dumps(self.replies.pop(0))


@pytest.fixture(autouse=True)
def _no_compiler(monkeypatch):
    monkeypatch.setattr(ui_engineer, "typecheck", lambda *a, **k: [])
    monkeypatch.setattr(ui_engineer, "drop_repeated_sections", lambda doc, page, view, parts, **k: (view, parts, []))


def test_a_duplicate_taken_out_of_the_view_while_its_part_keeps_it_is_not_a_loss(tmp_path):
    client = _Client([{"rationale": "", "edits": [], "load": LOAD, "view": VIEW_WITHOUT, "needs": []}])
    body, _ = compose_page(_doc(), _doc()["pages"][0], tmp_path, client,
                           brief="the duplicated form has to come out, every button staying once",
                           current={"load": LOAD, "view": VIEW_WITH_COPY, "parts": {"drafts": PART}})
    assert body["view"] == VIEW_WITHOUT and body["parts"]["drafts"] == PART
    assert len(client.calls) == 1                       # accepted first time, not refused as "took away"


def test_a_round_that_lost_something_is_set_aside(tmp_path):
    lost = {"rationale": "", "edits": [], "load": LOAD, "view": VIEW_WITHOUT, "needs": []}
    kept = {"rationale": "", "edits": [], "load": LOAD, "view": VIEW_WITH_COPY.replace("<section>", '<section className="p-6">'), "needs": []}
    client = _Client([lost, kept])
    body, _ = compose_page(_doc(), _doc()["pages"][0], tmp_path, client, brief="more space",
                           current={"load": LOAD, "view": VIEW_WITH_COPY})
    assert "Save draft" in body["view"]
    second = client.calls[1]
    assert "set aside" in second and "Save draft" in second   # it was handed the page that still had them


def test_the_same_refusal_is_not_tried_a_fourth_time(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_engineer, "COMPILE_ROUNDS", 7)
    lost = {"rationale": "", "edits": [], "load": LOAD, "view": VIEW_WITHOUT, "needs": []}
    client = _Client([lost] * 7)
    with pytest.raises(ui_engineer.CompileError) as e:
        compose_page(_doc(), _doc()["pages"][0], tmp_path, client, brief="more space",
                     current={"load": LOAD, "view": VIEW_WITH_COPY})
    assert len(client.calls) == 3                       # not seven
    assert "same refusal came back 3 rounds running" in str(e.value) and "Save draft" in str(e.value)
    assert "SAME refusal as the round before" in client.calls[2]   # the second repeat was told to take another way


def test_a_new_look_says_it_reaches_every_screen_and_the_layout_tool_says_settle_it_first():
    from services.smith import writes
    desc = dict((name, text) for name, text, *_ in writes.WRITES)["rewrite_pages"]
    assert "only when the look is settled" in desc and "once" in desc
    src = open(writes.__file__, encoding="utf-8").read()
    assert "Every screen picks this up through its design tokens" in src
