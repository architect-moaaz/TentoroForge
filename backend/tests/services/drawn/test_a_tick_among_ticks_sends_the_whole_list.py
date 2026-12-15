"""A tick among ticks sends its field's whole new list, and the view's props say so (Ditans Jobs filters, 2026-12-07).

The drawn option already toggles: pressed, it calls `onFiltersChange("shift", [...the list with or without it])`.
The props type said `value: string | boolean`, so the page toggled it again: ticking worked by luck (a list of one read
as its one word), and a tick could never be cleared (an empty list read as "", which was added).
"""
from __future__ import annotations

from services.drawn.contract import props_type


def _form(many: bool) -> dict:
    return {"data": [{"name": "filters", "kind": "form", "label": "Filters", "fields": [
        {"name": "shift", "label": "Shift", "type": "enum", "options": ["Days", "Rotating"], "many": many}]}],
        "actions": []}


def test_a_form_with_a_field_of_several_is_sent_lists():
    text = props_type("JobsContent", _form(True))
    assert "onFiltersChange(field: string, value: string | boolean | string[]): void;" in text
    assert "already toggled" in text


def test_a_form_of_single_values_is_unchanged():
    text = props_type("JobsContent", _form(False))
    assert "onFiltersChange(field: string, value: string | boolean): void;" in text
