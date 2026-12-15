"""A Figma frame is one screenful and clips what runs past it; the web page must grow and scroll instead."""
from services.figma_pipeline import figma_to_react
from services.figma_pipeline.figma_to_react import page_height_boxes


def _frame() -> dict:
    """A 1024px-tall page that clips, a sidebar and a main column whose list runs past the bottom."""
    return {
        "id": "1:1", "type": "FRAME", "name": "Job details", "clipsContent": True, "layoutMode": "HORIZONTAL",
        "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 1024},
        "children": [
            {"id": "1:2", "type": "FRAME", "name": "Sidebar", "layoutSizingVertical": "FILL",
             "absoluteBoundingBox": {"x": 0, "y": 0, "width": 248, "height": 1024}},
            {"id": "1:3", "type": "FRAME", "name": "Main", "layoutMode": "VERTICAL", "clipsContent": True,
             "layoutSizingHorizontal": "FILL", "layoutSizingVertical": "FILL",
             "absoluteBoundingBox": {"x": 248, "y": 0, "width": 1192, "height": 1024},
             "children": [
                 {"id": "1:4", "type": "FRAME", "name": "Top bar", "clipsContent": True,
                  "absoluteBoundingBox": {"x": 248, "y": 0, "width": 1192, "height": 72}},
                 {"id": "1:5", "type": "FRAME", "name": "Scroll", "layoutMode": "VERTICAL", "clipsContent": True,
                  "layoutSizingVertical": "FILL",
                  "absoluteBoundingBox": {"x": 248, "y": 72, "width": 1192, "height": 952},
                  "children": [
                      {"id": "1:6", "type": "TEXT", "name": "Last row", "characters": "Charge shift experience",
                       "absoluteBoundingBox": {"x": 280, "y": 1040, "width": 300, "height": 20},
                       "style": {"fontSize": 13}},
                  ]},
             ]},
        ],
    }


def _tag(code: str, node_id: str) -> str:
    return next(line for line in code.splitlines() if f'data-node="{node_id}"' in line)


def test_the_boxes_as_tall_as_the_page_are_found():
    assert page_height_boxes(_frame()) == {"1:1", "1:2", "1:3", "1:5"}  # not the 72px top bar


def test_the_sidebar_stays_on_screen_while_the_page_scrolls():
    from services.figma_pipeline.figma_to_react import side_panels
    assert side_panels(_frame()) == {"1:2"}  # narrow and full height; Main is too wide
    line = _tag(figma_to_react(_frame()).code, "1:2")
    assert "sticky" in line and "top-0" in line and "h-screen" in line
    assert "self-stretch" not in line


def test_no_sidebar_is_pinned_when_drawn_exactly():
    assert "sticky" not in figma_to_react(_frame(), scrolls=False).code


def test_a_page_height_box_no_longer_clips_or_shrinks():
    code = figma_to_react(_frame()).code
    for node_id in ("1:1", "1:3", "1:5"):
        assert "overflow-hidden" not in _tag(code, node_id)
    assert "min-h-0" not in _tag(code, "1:5")
    assert "Charge shift experience" in code


def test_a_small_box_still_clips_as_drawn():
    assert "overflow-hidden" in _tag(figma_to_react(_frame()).code, "1:4")


def test_exactly_as_drawn_is_still_available():
    code = figma_to_react(_frame(), scrolls=False).code
    assert "overflow-hidden" in _tag(code, "1:1")
    assert "min-h-0" in _tag(code, "1:5")


def test_the_fix_keeps_the_output_deterministic():
    assert figma_to_react(_frame()).fingerprint == figma_to_react(_frame()).fingerprint
