"""What a person can touch on a frame is found by its shape and place, never by a design system's names.

Tried on two very different files (2026-12-07): the Ditans candidate flow (components, auto layout, "DH / Button")
and a hand-made portfolio (loose shapes and texts, nothing named). Every rule here is one of those files' cases,
with the layer names made meaningless so only the shape can decide.
"""
from __future__ import annotations

from services.figma_pipeline.touchables import read_frame

BLUE = {"r": 0.02, "g": 0.26, "b": 0.98}
INK = {"r": 0.12, "g": 0.12, "b": 0.13}
WHITE = {"r": 1, "g": 1, "b": 1}


def _box(x, y, w, h):
    return {"x": x, "y": y, "width": w, "height": h}


def _fill(c):
    return [{"type": "SOLID", "color": c}]


def _text(nid, x, y, w, h, words, colour=INK, align="LEFT", **extra):
    return {"id": nid, "type": "TEXT", "name": "t", "characters": words, "absoluteBoundingBox": _box(x, y, w, h),
            "fills": _fill(colour), "style": {"fontSize": 14, "textAlignHorizontal": align}, **extra}


def _node(nid, x, y, w, h, *children, type_="FRAME", fills=None, strokes=None, radius=0, layout=None):
    out = {"id": nid, "type": type_, "name": "x", "absoluteBoundingBox": _box(x, y, w, h), "children": list(children),
           "fills": fills or [], "strokes": strokes or [], "cornerRadius": radius}
    if layout:
        out["layoutMode"] = layout
    return out


def _page(*children):
    body = [_text("9:1", 40, 900, 600, 200, "A long paragraph of body text so the page has a body colour. " * 6)]
    return _node("0:1", 0, 0, 1440, 1200, *children, *body)


def _kinds(frame):
    return {(i["kind"], i["label"]) for i in read_frame(frame)["items"]}


def test_a_filled_box_with_one_centred_word_is_a_button():
    button = _node("1:1", 100, 100, 160, 44, _text("1:2", 140, 112, 80, 20, "Apply now", WHITE, "CENTER"),
                   fills=_fill(BLUE), radius=12)
    assert ("button", "Apply now") in _kinds(_page(button))


def test_a_rounded_padded_box_with_no_fill_is_still_a_button():
    plain = _node("1:1", 100, 100, 120, 40, _text("1:2", 130, 110, 60, 20, "Share", INK, "CENTER"),
                  radius=12, layout="HORIZONTAL")
    assert ("button", "Share") in _kinds(_page(plain))


def test_a_small_square_beside_a_word_is_a_tick_box_under_its_heading():
    group = _node("2:1", 40, 300, 280, 120,
                  _text("2:2", 40, 300, 100, 16, "SHIFT"),
                  _node("2:3", 40, 330, 230, 20, _node("2:4", 40, 331, 18, 18, fills=_fill(WHITE),
                                                      strokes=_fill(INK), radius=5),
                        _text("2:5", 66, 330, 200, 20, "Rotating")),
                  _node("2:6", 40, 360, 230, 20, _node("2:7", 40, 361, 18, 18, fills=_fill(WHITE),
                                                      strokes=_fill(INK), radius=5),
                        _text("2:8", 66, 360, 200, 20, "Day shifts")))
    items = read_frame(_page(group))["items"]
    ticks = [i for i in items if i["kind"] == "tick box"]
    assert {t["label"] for t in ticks} == {"Rotating", "Day shifts"}
    assert {t["group"] for t in ticks} == {"SHIFT"}


def test_a_wide_bordered_box_with_words_on_the_left_is_a_text_box():
    field = _node("3:1", 100, 100, 560, 52, _text("3:2", 116, 114, 520, 24, "ICU nurse · Abu Dhabi"),
                  fills=_fill(WHITE), strokes=_fill(INK), radius=14)
    assert ("text box", "ICU nurse · Abu Dhabi") in _kinds(_page(field))


def test_initials_in_a_tile_are_shown_not_touched():
    tile = _node("4:1", 100, 100, 52, 52, _text("4:2", 112, 116, 28, 20, "HO", BLUE, "CENTER"),
                 fills=_fill(WHITE), radius=12)
    assert not any(label == "HO" for _, label in _kinds(_page(tile)))


def test_a_coloured_word_inside_a_sentence_and_an_email_are_links():
    sentence = "Currently, I'm a Software Engineer at Facebook, and I write about design every week."
    start = sentence.index("Facebook")
    marks = [0] * len(sentence)
    for i in range(start, start + len("Facebook")):
        marks[i] = 7
    text = _text("5:1", 100, 100, 700, 40, sentence, characterStyleOverrides=marks,
                 styleOverrideTable={"7": {"fills": _fill({"r": 0.09, "g": 0.47, "b": 0.95})}})
    mail = _text("5:2", 100, 200, 700, 40, "Have a project in mind? Let's connect. someone@example.com")
    kinds = _kinds(_page(text, mail))
    assert ("link", "Facebook") in kinds
    assert ("link", "someone@example.com") in kinds


def test_a_row_of_same_size_icons_with_no_words_is_a_row_of_icon_buttons():
    icons = _node("6:1", 100, 100, 110, 18, *[_node(f"6:{n}", 100 + 46 * n, 100, 18, 18, type_="VECTOR",
                                                    fills=_fill(INK)) for n in range(2, 5)], type_="GROUP")
    found = [i for i in read_frame(_page(icons))["items"] if i["kind"] == "icon button"]
    assert len(found) == 3 and all(not i["sure"] for i in found), "a link or only a picture: unsure"


def _card(n, y):
    return _node(f"7:{n}", 600, y, 680, 120,
                 _text(f"7:{n}1", 620, y + 20, 300, 24, f"Job {n}"),
                 _text(f"7:{n}2", 620, y + 50, 300, 20, f"Employer {n}"),
                 _node(f"7:{n}3", 1150, y + 40, 110, 44, _text(f"7:{n}4", 1180, y + 52, 50, 20, "View", WHITE, "CENTER"),
                       fills=_fill(BLUE), radius=12),
                 fills=_fill(WHITE), radius=16)


def test_cards_built_the_same_way_are_a_list_and_their_button_acts_on_each():
    results = _node("7:0", 600, 200, 680, 400, _card(1, 200), _card(2, 340), _card(3, 480), layout="VERTICAL")
    views = [i for i in read_frame(_page(results))["items"] if i["label"] == "View"]
    assert views and all(i.get("in_list") for i in views), "pressed on a card: that card's record"


def test_a_frame_says_how_many_prototype_links_it_holds():
    linked = _node("8:1", 100, 100, 160, 44, _text("8:2", 140, 112, 80, 20, "Next", WHITE, "CENTER"),
                   fills=_fill(BLUE), radius=12)
    linked["interactions"] = [{"trigger": {"type": "ON_CLICK"},
                               "actions": [{"type": "NODE", "destinationId": "5:5", "navigation": "NAVIGATE"}]}]
    out = read_frame(_page(linked))
    assert out["prototypeLinks"] == 1
    button = next(i for i in out["items"] if i["label"] == "Next")
    assert button["links"] == [{"to": "5:5", "kind": "navigate", "via": "ON_CLICK"}]
