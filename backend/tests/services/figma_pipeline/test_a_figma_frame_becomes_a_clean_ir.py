"""Milestone 3: Figma JSON -> IR, one plain shape for everything, the same every time."""
import copy

from services.figma_pipeline.ir import figma_json_to_ir, ir_stats, ir_to_json

KEYS = {"id", "name", "kind", "component", "box", "position", "size", "layout", "fill", "border",
        "radius", "shadows", "opacity", "clips", "text", "unsupported", "children",
        "asset", "constraints", "grow", "stretch", "shape"}


def _frame() -> dict:
    return {
        "id": "1:1", "type": "FRAME", "name": "Job details", "layoutMode": "VERTICAL", "itemSpacing": 16,
        "paddingTop": 24, "paddingRight": 24, "paddingBottom": 24, "paddingLeft": 24, "clipsContent": True,
        "absoluteBoundingBox": {"x": 1000, "y": 500, "width": 400, "height": 300},
        "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
        "children": [
            {"id": "1:2", "type": "TEXT", "name": "Title", "characters": "Nurse, ICU",
             "absoluteBoundingBox": {"x": 1024, "y": 524, "width": 352, "height": 29},
             "layoutSizingHorizontal": "FILL",
             "style": {"fontFamily": "Inter", "fontWeight": 600, "fontSize": 24,
                       "lineHeightPx": 29.05, "lineHeightUnit": "INTRINSIC_%"},
             "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0, "a": 1}}]},
            {"id": "1:3", "type": "INSTANCE", "name": "DH / Button", "layoutMode": "HORIZONTAL", "itemSpacing": 8,
             "primaryAxisAlignItems": "CENTER", "counterAxisAlignItems": "CENTER", "cornerRadius": 12,
             "absoluteBoundingBox": {"x": 1024, "y": 569, "width": 160, "height": 48},
             "fills": [{"type": "GRADIENT_LINEAR",
                        "gradientHandlePositions": [{"x": 0, "y": 0.5}, {"x": 1, "y": 0.5}],
                        "gradientStops": [{"color": {"r": 0.016, "g": 0.263, "b": 0.98, "a": 1}, "position": 0},
                                          {"color": {"r": 0.039, "g": 0.455, "b": 0.812, "a": 1}, "position": 1}]}],
             "effects": [{"type": "DROP_SHADOW", "offset": {"x": 0, "y": 4}, "radius": 12, "spread": 0,
                          "color": {"r": 0, "g": 0, "b": 0, "a": 0.2}},
                         {"type": "LAYER_BLUR", "radius": 4}],
             "children": [
                 {"id": "1:4", "type": "VECTOR", "name": "Icon",
                  "absoluteBoundingBox": {"x": 1040, "y": 585, "width": 16, "height": 16}},
                 {"id": "1:5", "type": "TEXT", "name": "Label", "characters": "Apply now",
                  "absoluteBoundingBox": {"x": 1064, "y": 581, "width": 80, "height": 24},
                  "style": {"fontFamily": "Inter", "fontWeight": 600, "fontSize": 16, "lineHeightPx": 24},
                  "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}]},
             ]},
            {"id": "1:6", "type": "RECTANGLE", "name": "Photo", "absoluteBoundingBox":
                {"x": 1024, "y": 633, "width": 40, "height": 40},
             "fills": [{"type": "IMAGE", "scaleMode": "FILL"}]},
            {"id": "1:7", "type": "TEXT", "name": "Hidden", "characters": "x", "visible": False,
             "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1, "height": 1}},
        ],
    }


def _all(ir):
    yield ir
    for c in ir["children"]:
        yield from _all(c)


def test_every_node_has_the_same_keys_and_keeps_its_figma_id():
    ir = figma_json_to_ir(_frame())
    nodes = list(_all(ir))
    assert all(KEYS <= set(n) for n in nodes)
    assert [n["id"] for n in nodes] == ["1:1", "1:2", "1:3", "1:4", "1:5", "1:6"]  # hidden 1:7 left out


def test_the_same_frame_gives_the_same_ir_bytes():
    assert ir_to_json(figma_json_to_ir(_frame())) == ir_to_json(figma_json_to_ir(copy.deepcopy(_frame())))


def test_layout_and_positions_are_plain_values():
    ir = figma_json_to_ir(_frame())
    assert ir["layout"] == {"direction": "column", "gap": 16, "gap_cross": 0, "padding": [24, 24, 24, 24],
                            "justify": "start", "align": "start", "wrap": False}
    title = ir["children"][0]
    assert title["box"] == {"x": 24, "y": 24, "w": 352, "h": 29}    # from the page's top-left
    assert title["position"] == "flow" and title["size"]["w"] == "fill"


def test_the_button_says_what_it_is_in_one_shape():
    button = figma_json_to_ir(_frame())["children"][1]
    assert button["kind"] == "box" and button["component"] == "DH / Button"
    assert button["fill"] == {"gradient": {"type": "linear", "angle": 90,
                                           "stops": [["#0443fa", 0], ["#0a74cf", 1]]}}
    assert button["radius"] == 12
    assert button["shadows"] == [{"x": 0, "y": 4, "blur": 12, "spread": 0,
                                  "color": "rgba(0,0,0,0.2)", "inset": False}]
    assert button["layout"]["justify"] == "center" and button["layout"]["align"] == "center"


def test_text_keeps_font_colour_and_the_auto_line_height():
    title = figma_json_to_ir(_frame())["children"][0]["text"]
    assert title["content"] == "Nurse, ICU" and title["family"] == "Inter"
    assert (title["size"], title["weight"], title["line_height"], title["color"]) == (24, 600, 29.05, "#000000")


def test_icons_and_photos_are_their_own_kinds():
    ir = figma_json_to_ir(_frame())
    assert ir["children"][1]["children"][0]["kind"] == "icon"
    assert ir["children"][2]["kind"] == "image" and ir["children"][2]["fill"] == {"image": "fill"}
    # the same file names Forge's converter uses, so exported pictures are shared
    assert ir["children"][1]["children"][0]["asset"] == "/drawn/1-4.svg"
    assert ir["children"][2]["asset"] == "/drawn/1-6.png"


def test_what_the_ir_cannot_say_is_recorded_not_dropped():
    stats = ir_stats(figma_json_to_ir(_frame()))
    assert stats["unsupported"] == {"effect layer_blur": 1}
    assert stats["kinds"] == {"box": 2, "icon": 1, "image": 1, "text": 2}
