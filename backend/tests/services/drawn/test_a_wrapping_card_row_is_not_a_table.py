"""A row of cards that wraps is not a table (DITANS CM-11, 2026-12-21).

On a phone, `DrawnFrame.css` lets a row of three or more fixed-width cells
scroll sideways like a table, by holding the row at the width of all of them
(`min-width: max-content`). A grid of fixed-width cards drawn to wrap matched
too. The DITANS career toolkit came out 1979px wide on a 360px phone, the
cards in one line off the screen. A row that wraps is now left to wrap.
"""
from __future__ import annotations

import re
from pathlib import Path

from services.blueprint import ui_engineer

CSS = (Path(ui_engineer.__file__).resolve().parents[2]
       / "templates/app-foundation/src/components/DrawnFrame.css").read_text()


def _rules(prop: str) -> list[str]:
    return [sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS) if prop in body]


def test_only_a_row_that_does_not_wrap_is_held_at_its_full_width():
    held = [s for s in _rules("min-width: max-content") if 'shrink-0[class*="w-["]' in s]
    assert held, "the table rule is still there"
    assert all(".flex-row:not(.flex-wrap)" in s for s in held)


def test_only_a_table_rows_column_scrolls_sideways():
    scrolls = [s for s in _rules("overflow-x: auto") if 'shrink-0[class*="w-["]' in s]
    assert scrolls and all("> .flex-row:not(.flex-wrap) >" in s for s in scrolls)
