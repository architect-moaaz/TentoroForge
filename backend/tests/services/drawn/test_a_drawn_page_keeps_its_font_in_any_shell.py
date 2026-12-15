"""A drawn page keeps its typeface whatever shell it is shown in (Ditans CW.W1, 2026-12-07).

The converted views name their face in their classes (`font-['Inter']`). Only the drawn shell's own markup loaded
it, so with the drawn sidebar taken out and Forge's shell in its place, every drawn page fell back to the browser's
serif. The families the drawn views use are now loaded with the design system's.
"""
from __future__ import annotations

from pathlib import Path

from services.blueprint.projection import project_design_tokens


def _doc(code: str) -> dict:
    return {"designSystem": {}, "drawnViews": [{"key": "2:1", "kind": "screen", "name": "JobsContent", "code": code}]}


def test_the_face_a_drawn_view_names_is_loaded(tmp_path: Path):
    project_design_tokens(_doc('<p className="font-[\'Inter\'] text-[16px]">Search</p>'), tmp_path)
    css = "".join(p.read_text("utf-8") for p in (tmp_path / "src" / "app").glob("*.css"))
    assert "fonts.googleapis.com" in css and "family=Inter" in css


def test_a_system_face_is_not_fetched(tmp_path: Path):
    project_design_tokens(_doc('<p className="font-[\'Arial\']">x</p>'), tmp_path)
    css = "".join(p.read_text("utf-8") for p in (tmp_path / "src" / "app").glob("*.css"))
    assert "family=Arial" not in css
