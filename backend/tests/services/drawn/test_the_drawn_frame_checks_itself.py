"""The drawn frame's faults found in the Ditans by-hand build — a menu link to an address with a hole,
a breadcrumb held to the drawing's words, a `nav` given to a frame that takes none — are not written,
and are found in the frame's own text when they are."""
import json

from services.drawn import project, rail
from services.drawn import rail_parts as R
from services.drawn.tsx import Assets, Emitter

from tests.services.drawn.test_a_drawn_sidebar_is_written_as_a_working_menu import ROUTES, built


def test_a_frame_link_to_an_address_with_a_hole_is_found():
    found = project.frame_findings('onOffers={() => router.push("/offers/[id]")}')
    assert found == ["a frame link goes to /offers/[id], an address that needs a record"]
    assert project.frame_findings('onOffers={() => router.push("/offers")}') == []


def test_a_breadcrumb_held_to_the_drawings_words_is_found():
    held = 'breadcrumb={live(props.data, "breadcrumb", "My Jobs \\u203a Find jobs")}'
    assert project.frame_findings(held) and "on every page" in project.frame_findings(held)[0]
    fed = 'breadcrumb={live(props.data, "breadcrumb", railTrail(path) || "My Jobs \\u203a Find jobs")}'
    assert project.frame_findings(fed) == []


def test_a_breadcrumb_is_fed_the_page_you_are_on():
    shell = {"contract": {"data": [{"name": "breadcrumb", "kind": "value"}, {"name": "unread", "kind": "value"}]},
             "sample": {"breadcrumb": "My Jobs › Find jobs", "unread": "2"}}
    props = project._props(shell)
    assert "railTrail(path) || " + json.dumps("My Jobs \u203a Find jobs") in props
    assert 'live(props.data, "unread", "2")' in props                     # other words stay as drawn


def test_nav_is_given_only_to_a_frame_that_takes_it():
    assert project._takes_nav({"contract": {"data": [{"name": "nav", "kind": "list"}]}})
    assert not project._takes_nav({"contract": {"data": [{"name": "person", "kind": "record"}]}})
    shell = {"key": "shell", "name": "DrawnShell", "contract": {"data": []}, "sample": {}}
    text = project._wrapper([(shell, [])], [], {}, [], "App", [{}], [])
    assert "nav={nav as any}" not in text and "const NAV0: Entry[] = []" in text


def test_the_menu_says_where_you_are():
    out = rail.source(built(), ROUTES.get)
    assert "export function railTrail(path: string): string" in out
    assert "${item.label} › ${child.label}" in out


def test_a_menu_entry_never_targets_a_page_that_needs_a_record(monkeypatch):
    doc = {"pages": [{"id": "P1", "name": "Offer details", "route": "/offers/[id]", "figmaFrame": "2:2592"}]}
    shell = {"contract": {"actions": [{"name": "onOffers", "label": "Offers", "target": "2:2592"}]}}
    assert project.action_routes(doc, shell) == {}
