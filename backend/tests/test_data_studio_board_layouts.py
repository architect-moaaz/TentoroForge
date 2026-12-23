"""Board layouts and looks (plan 2026-12-22-data-studio-beyond.md, part E): pages, a free layout on a 12-column
grid, a theme and density, tiles hidden on phones, and saved views. A board is cleaned like every other body: anything
out of range is brought into it, anything unknown is dropped, and a board without any of it reads as before.
"""
from __future__ import annotations

from services.data_studio import boards as B
from services.data_studio import items as I
from tests.test_data_studio_answers_from_the_apps_data import ORG, _cat, copied  # noqa: F401 — the fixture

Q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]}


def test_a_board_without_pages_or_looks_reads_as_before():
    out = I._clean_board({"tiles": [{"id": "t1", "kind": "report", "query": Q, "w": 2}]})
    assert set(out) == {"tiles", "filters", "period", "rows", "description"}
    assert set(out["tiles"][0]) == {"id", "kind", "report_id", "query", "title", "text", "w", "h"}


def test_pages_are_kept_and_a_tile_on_no_page_goes_on_the_first():
    out = I._clean_board({"pages": [{"id": "p1", "name": "Summary"}, {"id": "p2", "name": "Detail"}, {"id": "p1", "name": "again"}],
                          "tiles": [{"id": "a", "query": Q, "page": "p2"}, {"id": "b", "query": Q, "page": "nowhere"}, {"id": "c", "query": Q}]})
    assert out["pages"] == [{"id": "p1", "name": "Summary"}, {"id": "p2", "name": "Detail"}]
    assert [t["page"] for t in out["tiles"]] == ["p2", "p1", "p1"]


def test_a_free_place_is_brought_onto_the_grid():
    out = I._clean_board({"layout": "free", "tiles": [{"id": "a", "query": Q, "pos": {"x": 11, "y": -3, "w": 6, "h": 99}},
                                                      {"id": "b", "query": Q, "pos": {"x": "two", "w": "x"}}]})
    assert out["layout"] == "free"
    assert out["tiles"][0]["pos"] == {"x": 6, "y": 0, "w": 6, "h": 12}
    assert out["tiles"][1]["pos"] == {"x": 0, "y": 0, "w": 4, "h": 3}


def test_a_look_is_one_of_the_known_ones_and_the_default_is_not_stored():
    assert I._clean_board({"theme": "ocean", "density": "compact"})["theme"] == "ocean"
    assert "theme" not in I._clean_board({"theme": "neon"}) and "theme" not in I._clean_board({"theme": "studio"})
    assert "layout" not in I._clean_board({"layout": "flow"})


def test_a_tile_can_be_hidden_on_phones():
    out = I._clean_board({"tiles": [{"id": "a", "query": Q, "phone": False}, {"id": "b", "query": Q, "phone": "no"}]})
    assert out["tiles"][0]["phone"] is False and "phone" not in out["tiles"][1]


def test_saved_views_keep_their_filters_period_and_page():
    out = I._clean_board({"pages": [{"id": "p1", "name": "One"}],
                          "views": [{"name": " Riyadh this quarter ", "filters": [{"label": "City", "value": "Riyadh"},
                                                                                  {"label": "Paid", "op": "drop", "value": 1}],
                                     "period": "this_quarter", "page": "p1"},
                                    {"name": ""}, {"name": "Elsewhere", "page": "p9"}]})
    assert out["views"][0] == {"id": "v1", "name": "Riyadh this quarter", "period": "this_quarter", "page": "p1",
                               "filters": [{"label": "City", "value": "Riyadh"}, {"label": "Paid", "value": 1}]}
    assert len(out["views"]) == 2 and out["views"][1]["page"] is None


def test_a_page_answers_only_its_own_tiles(copied):
    body = {"pages": [{"id": "p1", "name": "One"}, {"id": "p2", "name": "Two"}],
            "tiles": [{"id": "a", "kind": "report", "query": Q, "page": "p1"}, {"id": "b", "kind": "report", "query": Q, "page": "p2"},
                      {"id": "c", "kind": "text", "text": "x"}]}
    assert [t["id"] for t in B.run(ORG, _cat(), body, {}, page="p2")["tiles"]] == ["b"]
    assert [t["id"] for t in B.run(ORG, _cat(), body, {}, page="p1")["tiles"]] == ["a", "c"]      # a tile on no page is on the first
    assert [t["id"] for t in B.run(ORG, _cat(), body, {})["tiles"]] == ["a", "b", "c"]              # an export takes every page
    assert [t["id"] for t in B.run(ORG, _cat(), body, {}, page="p9")["tiles"]] == ["a", "b", "c"]


def test_a_link_shows_the_layout_but_never_a_tiles_report():
    from routers.data_studio_links import _layout
    out = _layout({"theme": "ocean", "pages": [{"id": "p1", "name": "One"}],
                   "tiles": [{"id": "a", "kind": "report", "query": Q, "report_id": "r1", "w": 2, "page": "p1"}]})
    assert out == {"tiles": [{"id": "a", "kind": "report", "w": 2, "page": "p1"}], "pages": [{"id": "p1", "name": "One"}], "theme": "ocean"}


def test_an_answered_tile_says_where_it_sits(copied):
    body = {"layout": "free", "tiles": [{"id": "a", "kind": "report", "query": Q, "pos": {"x": 0, "y": 0, "w": 6, "h": 3}, "phone": False}]}
    t = B.run(ORG, _cat(), body, {})["tiles"][0]
    assert t["pos"] == {"x": 0, "y": 0, "w": 6, "h": 3} and t["phone"] is False and "query" not in t
