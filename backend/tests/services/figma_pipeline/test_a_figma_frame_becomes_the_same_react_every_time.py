"""Milestone 1: a Figma frame becomes React with no model, the same every time."""
import copy

import pytest

from services.figma_pipeline import figma_to_react, find_frame


def _frame() -> dict:
    """A small page: a column (auto layout) holding a heading and a blue button with an icon."""
    return {
        "id": "1:1", "type": "FRAME", "name": "Job details",
        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 400, "height": 200},
        "layoutMode": "VERTICAL", "itemSpacing": 16,
        "paddingTop": 24, "paddingRight": 24, "paddingBottom": 24, "paddingLeft": 24,
        "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
        "children": [
            {"id": "1:2", "type": "TEXT", "name": "Title", "characters": "Nurse, ICU",
             "absoluteBoundingBox": {"x": 24, "y": 24, "width": 352, "height": 32},
             "layoutSizingHorizontal": "FILL",
             "style": {"fontFamily": "Inter", "fontWeight": 600, "fontSize": 24, "lineHeightPx": 32},
             "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0, "a": 1}}]},
            {"id": "1:3", "type": "INSTANCE", "name": "DH / Button",
             "absoluteBoundingBox": {"x": 24, "y": 72, "width": 160, "height": 48},
             "layoutMode": "HORIZONTAL", "itemSpacing": 8, "cornerRadius": 12,
             "primaryAxisAlignItems": "CENTER", "counterAxisAlignItems": "CENTER",
             "fills": [{"type": "SOLID", "color": {"r": 0.016, "g": 0.263, "b": 0.98, "a": 1}}],
             "children": [
                 {"id": "1:4", "type": "VECTOR", "name": "Icon",
                  "absoluteBoundingBox": {"x": 40, "y": 88, "width": 16, "height": 16}},
                 {"id": "1:5", "type": "TEXT", "name": "Label", "characters": "Apply now",
                  "absoluteBoundingBox": {"x": 64, "y": 84, "width": 80, "height": 24},
                  "style": {"fontFamily": "Inter", "fontWeight": 600, "fontSize": 16, "lineHeightPx": 24},
                  "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}]},
             ]},
            {"id": "1:6", "type": "TEXT", "name": "Hidden note", "characters": "do not show",
             "visible": False, "absoluteBoundingBox": {"x": 0, "y": 0, "width": 10, "height": 10}},
        ],
    }


def test_the_same_frame_gives_byte_for_byte_the_same_code():
    first, second = figma_to_react(_frame()), figma_to_react(copy.deepcopy(_frame()))
    assert first.code == second.code
    assert first.fingerprint == second.fingerprint


def test_auto_layout_becomes_flexbox_with_the_drawn_gap_and_padding():
    code = figma_to_react(_frame()).code
    assert "flex flex-col" in code
    assert "gap-y-[16px]" in code
    assert "p-[24px]" in code
    assert "justify-center items-center" in code  # the button centres its content


def test_drawn_values_are_kept_exactly():
    code = figma_to_react(_frame()).code
    assert "Nurse, ICU" in code and "Apply now" in code
    assert "text-[24px]" in code and "font-[600]" in code
    assert "rounded-[12px]" in code
    assert "bg-[#0443fa]" in code  # r .016, g .263, b .98 -> #0443fa


def test_every_element_is_traceable_to_its_figma_node():
    page = figma_to_react(_frame())
    for node_id in ("1:1", "1:3", "1:4"):
        assert f'data-node="{node_id}"' in page.code
    assert page.traced_nodes >= 4


def test_an_icon_is_an_exported_svg_not_drawn_markup():
    page = figma_to_react(_frame())
    assert 'src="/drawn/1-4.svg"' in page.code
    assert page.assets == {"1-4.svg": ("1:4", "svg")}


def test_a_hidden_layer_is_left_out():
    assert "do not show" not in figma_to_react(_frame()).code


def test_the_component_is_named_after_the_frame():
    assert figma_to_react(_frame()).component == "JobDetailsView"


def test_a_frame_inside_a_saved_section_is_found_by_its_id():
    saved = {"nodes": {"9:9": {"document": {"id": "9:9", "type": "SECTION", "children": [_frame()]}}}}
    assert find_frame(saved, "1:3")["name"] == "DH / Button"
    with pytest.raises(KeyError):
        find_frame(saved, "404:404")
