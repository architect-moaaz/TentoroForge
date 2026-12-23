"""Map charts (spec §3.4: places → map): a field that holds countries is a `place`; a report grouped by it can be drawn as
a bubble map, with no map service. A value is a code or a name; what is neither is listed, never guessed; a file or a still
page draws the map as the bars it is made of."""
from __future__ import annotations

import uuid

import pytest

from services.data_studio import catalogue as C
from services.data_studio import export as X
from services.data_studio import places as P
from services.data_studio import query as Q
from services.data_studio import store, sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000cc")
DOC = {"data": {"entities": [{"id": "O1", "name": "Order", "table": "orders", "labelField": "ref", "fields": [
    {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"}, {"name": "country", "type": "string"},
    {"name": "shipTo", "type": "country"}, {"name": "total", "type": "money"}, {"name": "note", "type": "string"}]}]}}
ORDERS = [("o1", "A", "Germany", "DE", 100.0, "x"), ("o2", "B", "germany", "DEU", 50.0, "x"), ("o3", "C", "UK", "GB", 70.0, "x"),
          ("o4", "D", "United States", "US", 10.0, "x"), ("o5", "E", "Atlantis", "ZZ", 5.0, "x"), ("o6", "F", "United States", "US", 20.0, "x")]


def _reader(url):
    names = ["id", "ref", "country", "ship_to", "total", "note"]

    def rows(table, cols):
        for r in ORDERS:
            yield tuple(r[names.index(c)] for c in cols)

    class Con:
        def close(self): pass
        def rollback(self): pass
    return Con(), lambda t: names, rows


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    c = C.build([("sh01", "Shop", "/x", DOC)])
    sync.copy_all(ORG, c, {"sh01": ("x", "preview")}, reader=_reader)
    return c


def _q(**extra):
    return {"from": {"record": "sh01.orders"}, "measures": [{"key": "t", "aggregation": "sum", "field": "total"}],
            "dimensions": [{"field": "country"}], **extra}


def test_countries_are_a_kind_of_field_by_the_blueprints_word_or_the_fields_name(cat):
    r = cat.record("sh01.orders")
    assert r.field("country").kind == "place" and r.field("shipTo").kind == "place" and r.field("note").kind == "text"


def test_a_code_a_name_or_a_usual_variant_is_the_same_country_and_a_stranger_is_not_guessed():
    assert {P.find(v) for v in ("DE", "DEU", "Germany", " germany ")} == {"DE"}
    assert {P.find(v) for v in ("UK", "United Kingdom", "GBR", "great britain")} == {"GB"}
    assert P.find("USA") == P.find("United States of America") == "US"
    assert P.find("Atlantis") is None and P.find("") is None and P.find(None) is None
    assert len(P.BY_CODE) >= 190 and all(-90 <= v[2] <= 90 and -180 <= v[3] <= 180 for v in P.BY_CODE.values())


def test_places_are_drawn_as_a_map_by_default_and_the_points_add_up(cat):
    out = Q.run(ORG, cat, _q())
    assert out["chart"] == "map"
    pts = {p["code"]: p["value"] for p in out["map"]["points"]}
    assert pts == {"DE": 150.0, "GB": 70.0, "US": 30.0}                    # "Germany" and "germany" are one country
    assert out["map"]["unplaced"] == ["Atlantis"]
    assert out["map"]["points"][0]["code"] == "DE" and 47 < out["map"]["points"][0]["lat"] < 55


def test_a_map_can_be_asked_for_and_where_it_makes_no_sense_the_nearest_fit_is_drawn_and_said(cat):
    assert Q.run(ORG, cat, _q(show="map"))["chart"] == "map"
    assert Q.run(ORG, cat, _q(show="bar"))["chart"] == "bar"               # a bar can still be asked for
    # one rule for every chart kind (query.fits): a way that doesn't fit is drawn as the nearest that does, and said
    for bad in ({"dimensions": [{"field": "note"}]}, {"dimensions": []}, {"dimensions": [{"field": "country"}, {"field": "note"}]}):
        out = Q.run(ORG, cat, _q(show="map", **bad))
        assert out["chart"] != "map" and "map" not in out["fits"] and "can't be drawn as" in out["note"]


def test_nothing_that_can_be_placed_is_a_bar_not_an_empty_map(cat):
    out = Q.run(ORG, cat, {**_q(show="auto"), "where": [{"field": "country", "op": "is", "value": "Atlantis"}],
                           "dimensions": [{"field": "country"}]})
    assert out["chart"] != "map" or out["map"]["points"]


def test_a_page_and_a_file_draw_the_map_as_bars(cat):
    out = Q.run(ORG, cat, _q())
    tile = {"title": "Sales by country", "kind": "report", "w": 2, **out}
    html = X._tile_html(tile) if hasattr(X, "_tile_html") else None
    assert X._draw(tile) == "bar"
    if html is not None:
        assert 'class="bar"' in html and "Germany" in html
