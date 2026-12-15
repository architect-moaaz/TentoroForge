"""Figma's "Auto" line height is written as Figma's own px value, not left to the browser's default."""
from services.figma_pipeline import figma_to_react


def _frame(style: dict) -> dict:
    return {"id": "1:1", "type": "FRAME", "name": "Card", "layoutMode": "VERTICAL",
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 300, "height": 100},
            "children": [{"id": "1:2", "type": "TEXT", "name": "Must-haves", "characters": "You meet 5 of 6",
                          "absoluteBoundingBox": {"x": 0, "y": 0, "width": 300, "height": 16},
                          "style": {"fontFamily": "Inter", "fontSize": 13, **style}}]}


def _text_line(code: str) -> str:
    return next(line for line in code.splitlines() if 'data-node="1:2"' in line)


def test_an_auto_line_height_uses_figmas_px():
    line = _text_line(figma_to_react(_frame({"lineHeightPx": 15.732954, "lineHeightUnit": "INTRINSIC_%"})).code)
    assert "leading-[15.73px]" in line


def test_a_fixed_line_height_is_written_once():
    line = _text_line(figma_to_react(_frame({"lineHeightPx": 20, "lineHeightUnit": "PIXELS"})).code)
    assert line.count("leading-[") == 1 and "leading-[20px]" in line


def test_a_text_with_no_line_height_gets_none():
    assert "leading-[" not in _text_line(figma_to_react(_frame({})).code)
