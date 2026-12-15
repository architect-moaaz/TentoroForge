"""A chip drawn selected as "✓ Notice period" keeps every chip's own words (Ditans CW-05a, 2026-12-07).

The selected look has two texts, the tick and the words; an unselected chip has one. Paired by kind alone, the tick
took the place of the words: "Competing offer" read "Notice period" when picked, and "Notice period" unselected kept
its tick and lost its words. A text with no letter or digit (a tick, a bullet) now pairs only with another such text.
"""
from __future__ import annotations

import json

from services.drawn import markup as M


def _chip(nid: str, *texts: str) -> M.Node:
    chip = M.Node("div", [("className", '"rounded-full border"'), ("data-node", f'"{nid}"')], id=nid)
    for n, words in enumerate(texts):
        chip.children.append(M.Node("p", [("className", f'"t{n}"')], body=words, id=f"{nid}-{n}", parent=chip))
    return chip


SELECTED = _chip("on", "✓", "Notice period")
PLAIN = _chip("off", "Competing offer")


def _words(n: M.Node) -> list[str]:
    return [c.body for c in n.children]


def test_a_plain_chip_picked_gets_the_tick_and_keeps_its_words():
    picked = M.relook(PLAIN, SELECTED, set(), own_pictures=True)
    assert _words(picked) == ["✓", "Competing offer"]
    assert picked.children[1].attr("className") == '"t1"', "its words take the selected words' look"


def test_the_chip_drawn_selected_unpicked_drops_the_tick_and_keeps_its_words():
    unpicked = M.relook(SELECTED, PLAIN, set(), own_pictures=True)
    assert _words(unpicked) == ["Notice period"]


def test_a_tick_still_pairs_with_a_tick():
    other = _chip("other", "✓", "Experience level")
    assert _words(M.relook(other, SELECTED, set(), own_pictures=True)) == ["✓", "Experience level"]


def _component_chip(nid: str, words: str) -> M.Node:
    """A chip drawn as a shared component, in its sizing box: `<div><DhChoiceChip label={"…"} /></div>`."""
    box = M.Node("div", [], id=nid)
    chip = M.Node("DhChoiceChip", [("label", "{" + json.dumps(words) + "}")], id=nid + "-c")
    box.children.append(chip)
    chip.parent = box
    return box


def test_a_shared_component_chip_picked_in_an_inline_look_keeps_its_words():
    """Forge's own conversion draws three chips as a shared component and the selected one inline: a picked
    "Competing offer" read "Notice period", and "Notice period" unpicked read "Competing offer"."""
    plain = _component_chip("c1", "Competing offer")
    picked = M.relook(plain, SELECTED, set(), own_pictures=True)
    assert [c.body for c in picked.children] == ["✓", "Notice period"] or _words(picked)[-1] == "Competing offer", \
        "the look is the selected one and the words are its own"
    assert _words(picked)[-1] == "Competing offer"

    unpicked = M.relook(SELECTED, plain, set(), own_pictures=True)
    (component,) = unpicked.children
    assert component.attrs == [("label", '{"Notice period"}')], "the unselected look, saying Notice period"
