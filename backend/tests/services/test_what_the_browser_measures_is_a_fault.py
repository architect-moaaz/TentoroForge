"""Unreadable text and a squeezed headline are measured, not hoped for.

Claimsdesk's sign-in set its eyebrow and subhead in dark blue on its dark
brand band — 1.2:1 — and Stay's set its headline in a column so narrow it
stacked five lines high (2026-11-06). Both pages passed review: neither fault
is in the markup, and a reviewer reading a screenshot lets a faint line go.
The browser now measures every line of text against what is behind it
(gradient stops included) and every large headline's line count, and either
fault is a high-severity issue the page cannot pass with.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from services.blueprint import page_look
from services.blueprint.design_theory import PERCEPTION
from services.blueprint.verification import check_palette_contrast

pw = pytest.importorskip("playwright.sync_api")


def _measure(body: str, desk: bool = True) -> list[str]:
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001 — no browser here
            pytest.skip(f"no chromium: {exc}")
        try:
            tab = browser.new_page(viewport={"width": 1280, "height": 900})
            tab.set_content(f"<html><body><div id='root'>{body}</div></body></html>")
            return tab.evaluate(page_look._measure_script(), desk)
        finally:
            browser.close()


BAND = "background-image: linear-gradient(90deg, #1b394b, #2c2e63)"


def test_dark_ink_on_a_brand_band_is_found():
    out = _measure(f"<div style='{BAND}; padding:40px'><p style='color:#1a2a32'>Claimsdesk keeps the queue</p>"
                   f"<p style='color:#1a2a32'>and the deadline</p></div>")
    assert len(out) == 1 and out[0].startswith("contrast:")
    assert "a gradient (#1b394b to #2c2e63)" in out[0] and "own light ink" in out[0]
    assert "(And 1 more text in the same colours.)" in out[0]


def test_light_ink_on_the_band_passes():
    assert _measure(f"<div style='{BAND}; padding:40px'><p style='color:#ffffff'>Every claim has a clock</p></div>") == []


def test_too_pale_an_ink_on_a_light_ground_says_so():
    out = _measure("<div style='background:#fff7f0;padding:20px'><label style='color:#b8aea6'>Email</label></div>")
    assert out and "too pale for its ground" in out[0]


def test_a_headline_stacked_five_high_is_found_at_a_desk():
    body = ("<div style='width:300px'><h1 style='font-size:70px;line-height:1.05;margin:0'>"
            "Everything about your stay, waiting when you arrive</h1></div>")
    out = _measure(body)
    assert any(o.startswith("headline:") and "lines at 1280px" in o for o in out)
    assert not _measure(body, desk=False), "a phone column is narrow by nature"


def test_the_same_headline_given_the_panel_reads():
    body = ("<div style='width:1100px'><h1 style='font-size:70px;line-height:1.05;margin:0'>"
            "Everything about your stay, waiting when you arrive</h1></div>")
    assert _measure(body) == []


# --- what a measured fault does -------------------------------------------------

def test_a_measured_fault_is_never_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(page_look, "render", lambda *a, **k: {
        "shots": {}, "errors": [], "measured": ["desktop: contrast: x"], "viewports": {}})
    monkeypatch.setattr(page_look, "judge", lambda *a, **k: ({"score": 9, "verdict": "pass", "issues": []}, (None, 0)))
    verdict, _ = page_look.look_at({}, {"id": "P"}, tmp_path / "app", "", "", object(), under=tmp_path / "l")
    assert verdict["verdict"] == "revise" and verdict["measured"] == ["desktop: contrast: x"]
    assert page_look.worth_another_look(verdict, 9), "a fact the browser proved keeps its looks"
    assert "MEASURED IN THE BROWSER" in page_look.look_brief(verdict)


def test_a_clean_version_outranks_a_higher_scored_faulty_one():
    assert page_look.rank({"score": 7}) > page_look.rank({"score": 8, "measured": ["x"]})
    assert page_look.rank({"score": 8, "measured": ["x"]}) > page_look.rank({"score": 9, "broken": ["y"]})


def test_the_reviewer_is_shown_what_was_measured(monkeypatch):
    seen = {}

    class Client:
        accepts_images = False

        def __call__(self, *, system, user, schema, **_):
            seen["user"] = user
            from types import SimpleNamespace
            return SimpleNamespace(text='{"score": 6, "verdict": "revise", "issues": [], "strengths": []}', usage=None)

    page_look.judge({"composition": {}, "designSystem": {"colors": {}}}, {"id": "P", "name": "x"},
                    {"shots": {}, "errors": [], "measured": ["desktop: headline: five lines"]}, Client())
    assert "What the browser MEASURED" in seen["user"] and "five lines" in seen["user"]


# --- and the rules that keep it from happening ---------------------------------

def test_headlines_are_measured_in_lines_and_text_takes_its_surfaces_ink():
    flat = " ".join(PERCEPTION.split())
    assert "measured in lines — two or three" in flat and "TEXT IS READ AGAINST WHAT IS BEHIND IT" in flat


def test_the_faintest_ink_is_held_to_the_floor():
    doc = {"designSystem": {"colors": {"background": "#F6F8FA", "surface": "#FFFFFF", "inkFaint": "#8B949E",
                                       "textPrimary": "#1A1A1A", "primary": "#125E8A"}}}
    hits = [f for f in check_palette_contrast(doc) if f.artifact_id == "colors.inkFaint"]
    assert hits and "2.89:1" in hits[0].detail
    doc["designSystem"]["colors"]["inkFaint"] = "#7C8590"
    assert not [f for f in check_palette_contrast(doc) if f.artifact_id == "colors.inkFaint"]
