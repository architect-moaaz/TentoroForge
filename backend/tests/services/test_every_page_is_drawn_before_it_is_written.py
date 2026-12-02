"""Every page is designed as a picture before it is written.

Claimsdesk's supervisor dashboard shipped at 3/10 after one look (v8,
2026-11-06). Designed first as a picture — example content, the app's own
classes, nothing to compile — it climbed 4 → 5 → 6 → 7, and the page written
to it scored 7/10 under the same reviewer.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.blueprint import page_look, page_picture
from services.blueprint.component_kit import _nodes_in_paragraphs, findings
from services.blueprint.ui_engineer import _raw_values, mock_block, reference_block

PAGE = {"id": "PAGE-004", "name": "Supervisor Dashboard", "route": "/supervisor", "pattern": "dashboard"}
SEES = SimpleNamespace(accepts_images=True)


def test_a_fresh_page_with_no_drawing_is_drawn_first():
    assert page_picture.wanted(PAGE, reference=None, brief="", current=None, critic=SEES)


@pytest.mark.parametrize("why,kw", [
    ("a designer's drawing wins", {"reference": {"html": "<div/>"}}),
    ("a change keeps the page's own look", {"brief": "make the title bigger"}),
    ("a page being rewritten is not redrawn", {"current": {"view": "x"}}),
    ("no eye, no picture", {"critic": None}),
    ("a critic that cannot see images", {"critic": SimpleNamespace(accepts_images=False)}),
])
def test_when_a_page_is_not_drawn_first(why, kw):
    args = {"reference": None, "brief": "", "current": None, "critic": SEES, **kw}
    assert not page_picture.wanted(PAGE, **args), why


def test_a_sign_in_page_is_drawn_too():
    """Left out as "the kit's form", it stayed the plainest screen in every app."""
    assert page_picture.wanted({**PAGE, "pattern": "auth"}, reference=None, brief="",
                               current=None, critic=SEES)


def test_the_picture_reaches_the_writer_as_a_picture_in_the_apps_own_classes():
    ref = page_picture.reference_of(Path("/x"), {"view": "<div className='bg-card'/>", "size": [1280, 900],
                                                 "page": "Dashboard", "score": 7})
    assert ref["exact"] and ref["format"] == "forge-mock" and ref["images"] == ["/x/desktop.png"]
    block = reference_block(ref)
    assert block == mock_block(ref) and "THE SAME CLASSES AND THE SAME PARTS" in block
    assert "bg-card" in block


def test_a_page_built_to_a_picture_keeps_the_palette_rules():
    """`exact` lets a Figma page paint in hex; a picture is drawn in tokens."""
    assert _raw_values({"exact": True}) is True
    assert _raw_values({"exact": True, "format": "forge-mock"}) is False


class _Writer:
    accepts_images = True

    def __init__(self, views):
        self.views, self.calls, self.users = list(views), 0, []

    def __call__(self, *, system, user, schema):
        self.calls += 1
        self.users.append(user)
        return SimpleNamespace(text=json.dumps({"rationale": "r", "view": self.views.pop(0)}), usage=None)


def _doc():
    return {"application": {"name": "x"}, "designSystem": {"colors": {}}, "composition": {},
            "pages": [PAGE], "data": {"entities": []}}


def test_a_picture_is_revised_while_it_climbs_and_kept(tmp_path, monkeypatch):
    scores = iter([4, 6, 6, 5])
    shots = []

    def look_at(doc, page, app_root, load, view, critic, *, attempt, under, **_):
        d = Path(under) / f"look-{attempt}"
        d.mkdir(parents=True)
        from PIL import Image
        Image.new("RGB", (1280, 1000), "white").save(d / "desktop.png")
        shots.append(view)
        s = next(scores)
        return {"score": s, "verdict": "revise", "issues": [{"problem": "p", "fix": "f"}]}, (None, 0)

    monkeypatch.setattr(page_look, "look_at", look_at)
    writer = _Writer(['"use client";\nexport default function V(){return <div>one</div>}',
                      '"use client";\nexport default function V(){return <div>two</div>}',
                      '"use client";\nexport default function V(){return <div>three</div>}',
                      '"use client";\nexport default function V(){return <div>four</div>}'])
    ref, spent = page_picture.draw(_doc(), PAGE, tmp_path, writer, SEES)
    assert writer.calls == 4                          # stopped after two rounds that did not climb
    assert "two" in ref["html"] and ref["score"] == 6  # the best, not the last
    assert ref["size"] == [1280, 1000] and Path(ref["images"][0]).exists()

    again, _ = page_picture.draw(_doc(), PAGE, tmp_path, _Writer([]), SEES)
    assert again["html"] == ref["html"], "nothing it was drawn from changed, so nothing is drawn"


def test_a_picture_that_cannot_be_looked_at_costs_the_page_nothing(tmp_path, monkeypatch):
    def look_at(*a, **k):
        raise page_look.LookUnavailable("no chromium")
    monkeypatch.setattr(page_look, "look_at", look_at)
    ref, _ = page_picture.draw(_doc(), PAGE, tmp_path, _Writer(['"use client";']), SEES)
    assert ref is None


def test_the_looks_of_a_picture_are_kept_apart_from_the_pages():
    import inspect
    assert "under" in inspect.signature(page_look.look_at).parameters


# --- the kit part the picture tripped over ----------------------------------

LEAD = '''export interface LeadCardProps { value: React.ReactNode; caption?: React.ReactNode; label: string }
export function LeadCard({ value, caption, label }: LeadCardProps) {
  return <div><p className="text-label">{label}</p><p className="text-display">{value}</p><div>{caption}</div></div>;
}
'''


def test_a_react_node_in_a_paragraph_is_refused():
    """`LeadCard` drew `value: React.ReactNode` in a <p>; the picture passed two
    figures and the browser rejected a <div> inside a <p>."""
    assert _nodes_in_paragraphs(LEAD) == ["value"]
    out = findings({}, [{"file": "LeadCard.tsx", "code": LEAD}])
    assert any("puts `value`" in f and "<div> in a <p>" in f for f in out)


def test_a_setback_is_not_the_end_and_the_next_round_starts_from_the_best(tmp_path, monkeypatch):
    """One round that lost a point stopped every picture, though the prototype
    climbed 4, 5, 6, 7 — and the round after a setback was built on the worse
    picture (2026-12-03)."""
    scores = iter([4, 6, 5, 7, 7, 7])

    def look_at(doc, page, app_root, load, view, critic, *, attempt, under, **_):
        d = Path(under) / f"look-{attempt}"
        d.mkdir(parents=True)
        from PIL import Image
        Image.new("RGB", (1280, 1000), "white").save(d / "desktop.png")
        return {"score": next(scores), "verdict": "revise", "issues": [{"problem": "p", "fix": "f"}]}, (None, 0)

    monkeypatch.setattr(page_look, "look_at", look_at)
    views = [f'"use client";\nexport default function V(){{return <div>v{i}</div>}}' for i in range(1, 7)]
    writer = _Writer(views)
    ref, _ = page_picture.draw(_doc(), PAGE, tmp_path, writer, SEES)
    assert ref["score"] == 7 and "v4" in ref["html"]          # the setback at v3 did not end it
    assert "v2" in writer.users[3] and "v3" not in writer.users[3]   # round 4 started from the best (v2)
    assert "scored lower" in writer.users[3]
