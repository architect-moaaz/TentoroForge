"""How a page moves is reviewed, not only how it looks (2026-12-03).

A screenshot cannot show motion, so nothing judged it: a control that took
700ms to answer, a panel animating its height, an `ease-in` that delays the
moment a person watches all looked fine in a still. Two reviewers now:

* `motion_rules.motion_faults` reads what a page or a kit part WRITES — faults
  wrong wherever they appear — and is said to whoever wrote them, each round;
* `page_look._MOTION_JS` measures what the browser COMPUTED for the controls a
  look can see, and says it like contrast: a measured fault the next round fixes.

And a person who asked their system for less motion gets it (globals.css).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from services.blueprint import component_kit, page_look
from services.blueprint.motion_rules import motion_faults
from services.blueprint.ui_engineer import _static_findings

ROOT = Path(__file__).resolve().parents[2]
VIEW = '"use client";\nexport default function V(){return <div className="%s">x</div>}'


@pytest.mark.parametrize("classes, said", [
    ("transition-opacity ease-in duration-200", "eases in"),
    ("transition duration-1500", "moves for 1500ms"),
    ("transition duration-[1.2s]", "moves for 1200ms"),
    ("transition-[height] duration-200", "animates height"),
    ("transition-[margin,opacity] duration-200", "animates margin"),
    ("scale-0 group-hover:scale-100", "grows from nothing"),
])
def test_what_is_wrong_wherever_it_is_written_is_said(classes, said):
    assert any(said in f for f in motion_faults(VIEW % classes)), motion_faults(VIEW % classes)


@pytest.mark.parametrize("classes", [
    "transition-colors duration-fast ease-design",
    "transition ease-in-out duration-300",
    "transition-transform duration-500 ease-out scale-95 opacity-0",
    "duration-700",                        # a landing page's entrance may take longer: the browser decides
    "transition-[transform,opacity]",
])
def test_good_motion_says_nothing(classes):
    assert motion_faults(VIEW % classes) == []


def test_a_page_and_a_kit_part_are_both_told():
    assert any("view.tsx: eases in" in f for f in _static_findings("", VIEW % "ease-in"))
    found = component_kit.findings({}, [{"file": "Panel.tsx", "code": VIEW % "transition-[height]"}])
    assert any(f.startswith("Panel.tsx: animates height") for f in found)


def test_less_motion_is_honoured_everywhere():
    css = (ROOT / "templates/app-foundation/src/app/globals.css").read_text()
    block = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    assert "transition-duration: 0.01ms !important" in block and "animation-iteration-count: 1 !important" in block


HTML = """<!doctype html><html><head><style>
  .slow { transition: background-color 700ms ease; }
  .tall { transition: height 200ms ease-out; height: 40px; }
  .lazy { transition: opacity 150ms ease-in; }
  .fine { transition: background-color 150ms cubic-bezier(0.23, 1, 0.32, 1); }
  .sheet { transition: transform 450ms ease-out; }
</style></head><body><div id="root">
  <button class="slow">Save claim</button>
  <div class="tall">Details</div>
  <a class="lazy" href="#">Open</a>
  <button class="fine">Fine</button>
  <div role="dialog"><button class="sheet">In a dialog</button></div>
</div></body></html>"""


def test_what_the_browser_computed_is_measured():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                tab = browser.new_page()
                tab.set_content(HTML)
                said = tab.evaluate(page_look._motion_script())
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001 — no browser on this machine
        pytest.skip(f"no browser: {exc}")
    text = "\n".join(said)
    assert 'button "Save claim" takes 700ms to answer' in text and "within 300ms" in text
    assert "animates height" in text
    assert 'a "Open" eases in' in text
    assert "Fine" not in text
    assert "In a dialog" not in text            # a dialog's part may take 500ms


def test_a_motion_fault_keeps_the_page_looked_at():
    """Said like contrast: measured, so the look does not pass and the page earns another round."""
    assert page_look.worth_another_look({"score": 9, "measured": ["desktop: motion: …"]}, 9)
