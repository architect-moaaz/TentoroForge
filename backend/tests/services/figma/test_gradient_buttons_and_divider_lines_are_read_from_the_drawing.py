"""Gradient buttons, divider lines and an accent no button wears, read from the drawing."""
from services.figma import styles

BLUE = {"r": 0.0157, "g": 0.2627, "b": 0.9804}
BLUE2 = {"r": 0.0392, "g": 0.4549, "b": 0.8118}
LINE = {"r": 0.8824, "g": 0.9098, "b": 0.9216}


def button(n):
    return {"type": "INSTANCE", "name": "DH / Button", "id": f"b{n}",
            "fills": [{"type": "GRADIENT_LINEAR", "gradientStops": [{"color": BLUE, "position": 0}, {"color": BLUE2, "position": 1}]}],
            "absoluteBoundingBox": {"width": 120, "height": 40}, "children": []}


def rule(n, w=300, h=1):
    return {"type": "RECTANGLE", "id": f"r{n}", "fills": [{"type": "SOLID", "color": LINE}],
            "absoluteBoundingBox": {"width": w, "height": h}}


def doc(*children):
    return {"type": "FRAME", "id": "0", "children": list(children)}


def test_a_gradient_button_counts_in_its_first_stop():
    assert styles.action_colours([doc(button(1), button(2))]) == {"#0443fa": 2}


def test_the_buttons_gradient_is_the_brand_gradient_when_they_agree():
    assert styles.action_gradient([doc(button(1), button(2), button(3))]) == ("#0443fa", "#0a74cf")
    assert styles.action_gradient([doc(button(1))]) is None  # once is a one-off


def test_the_lines_inside_things_name_the_hairline():
    assert styles.divider_colour([doc(rule(1), rule(2), rule(3, w=1, h=200))]) == "#e1e8eb"


def test_a_thin_saturated_bar_is_a_progress_bar_not_a_line():
    bar = {**rule(9), "fills": [{"type": "SOLID", "color": BLUE}]}
    assert styles.divider_colour([doc(bar, {**bar, "id": "x"}, {**bar, "id": "y"})]) == ""


def test_a_small_thin_shape_is_not_a_line():
    assert styles.divider_colour([doc(rule(1, w=8), rule(2, w=8), rule(3, w=8))]) == ""


def chip(n, ink, fill, name="DH / Tag", h=24):
    return {"type": "INSTANCE", "name": name, "id": f"c{n}", "fills": [{"type": "SOLID", "color": fill}],
            "absoluteBoundingBox": {"width": 80, "height": h},
            "children": [{"type": "TEXT", "id": f"t{n}", "characters": "x", "fills": [{"type": "SOLID", "color": ink}]}]}


GREEN, GREEN_BG = {"r": 0.0314, "g": 0.4784, "b": 0.3882}, {"r": 0.902, "g": 0.9569, "b": 0.9412}
AMBER, AMBER_BG = {"r": 0.5412, "g": 0.2941, "b": 0.0314}, {"r": 0.9843, "g": 0.9451, "b": 0.8902}
GREY, GREY_BG = {"r": 0.29, "g": 0.298, "b": 0.325}, {"r": 0.929, "g": 0.945, "b": 0.953}


def test_the_chips_name_the_status_colours_by_their_hue():
    got = styles.status_colours([doc(*(chip(i, GREEN, GREEN_BG) for i in range(3)),
                                     *(chip(10 + i, AMBER, AMBER_BG) for i in range(3)))])
    assert got == {"success": "#087a63", "successSubtle": "#e6f4f0",
                   "warning": "#8a4b08", "warningSubtle": "#fbf1e3"}


def test_a_status_no_chip_is_drawn_in_is_left_out():
    got = styles.status_colours([doc(*(chip(i, GREEN, GREEN_BG) for i in range(3)))])
    assert "danger" not in got and "warning" not in got


def test_grey_chips_once_seen_and_big_boxes_are_no_status():
    assert styles.status_colours([doc(*(chip(i, GREY, GREY_BG) for i in range(5)))]) == {}
    assert styles.status_colours([doc(chip(1, GREEN, GREEN_BG))]) == {}
    assert styles.status_colours([doc(*(chip(i, GREEN, GREEN_BG, h=120) for i in range(3)))]) == {}
