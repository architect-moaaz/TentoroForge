"""The drawn page's writer is told what writing the Ditans candidate pages by hand taught (2026-12-07).

Each rule was a bug a page shipped with until a person or the browser test found it: filters lost on refresh, a tick
that could not be cleared, a typed 15 January saved as the 14th, a page navigating again after its process had.
"""
from __future__ import annotations

from services.drawn import binder


def _doc() -> dict:
    view = {"key": "2:2180", "kind": "screen", "name": "JobsContent", "frame": "2:2180",
            "code": "export default function JobsContent(props) { return null; }",
            "contract": {"data": [], "actions": []}, "sample": {}}
    return {"drawnViews": [view], "pages": [{"id": "PAGE-001", "name": "Jobs", "route": "/jobs",
                                             "figmaFrame": "2:2180"}]}


def test_the_four_lessons_reach_the_writer(monkeypatch):
    monkeypatch.setattr("services.blueprint.ui_engineer._page_brief", lambda doc, page: {"id": page["id"]})
    doc = _doc()
    text = binder.user_prompt(doc, doc["pages"][0])
    assert "lives in the PAGE ADDRESS" in text and "ctx.searchParams" in text
    assert "already toggled: store it as it is sent" in text
    assert "getFullYear()" in text and "toISOString()" in text
    assert "Never navigate again after `run`" in text
