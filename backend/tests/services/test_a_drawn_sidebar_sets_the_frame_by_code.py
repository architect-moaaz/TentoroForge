"""A drawn sidebar cut into a working menu is the application's frame: code
sets `shell.chrome` to `drawn-rail`; a stale `drawn-rail` with none is put back."""
from types import SimpleNamespace

import pytest

from services.blueprint import orchestrator as O
from services.drawn import convert


class Svc:
    def __init__(self, doc):
        self.doc, self.output_dir, self.saved = doc, "out", 0

    def save(self):
        self.saved += 1


def doc(chrome="wide-rail", sources=True):
    return {"designSources": [{"id": "F", "treatAs": "specification"}] if sources else [],
            "designSystem": {"shell": {"chrome": chrome, "auth": "side-panel"}, "colors": {"primary": "#0443fa"}}}


def rails(monkeypatch, *items_per_rail):
    monkeypatch.setattr(convert, "prepare", lambda d, o: SimpleNamespace(
        rails={f"r{i}": SimpleNamespace(items=items) for i, items in enumerate(items_per_rail)}))


def test_a_drawn_sidebar_becomes_the_frame(monkeypatch):
    rails(monkeypatch, [{"label": "Home"}])
    svc = Svc(doc())
    O._project_drawn_rail(svc)
    assert svc.doc["designSystem"]["shell"] == {"chrome": "drawn-rail", "auth": "side-panel"}
    assert svc.doc["designSystem"]["colors"] == {"primary": "#0443fa"} and svc.saved == 1


def test_no_design_leaves_the_agents_frame(monkeypatch):
    rails(monkeypatch, [{"label": "Home"}])
    svc = Svc(doc(chrome="topbar", sources=False))
    O._project_drawn_rail(svc)
    assert svc.doc["designSystem"]["shell"]["chrome"] == "topbar" and svc.saved == 0


@pytest.mark.parametrize("found", [(), ([],), ([{"label": "a"}], [{"label": "b"}])])
def test_no_single_working_menu_leaves_the_agents_frame(monkeypatch, found):
    rails(monkeypatch, *found)
    svc = Svc(doc())
    O._project_drawn_rail(svc)
    assert svc.doc["designSystem"]["shell"]["chrome"] == "wide-rail"


def test_a_drawn_rail_with_nothing_drawn_is_put_back(monkeypatch):
    rails(monkeypatch)
    svc = Svc(doc(chrome="drawn-rail", sources=False))
    O._project_drawn_rail(svc)
    assert svc.doc["designSystem"]["shell"]["chrome"] == "wide-rail"


def test_a_drawing_that_cannot_be_read_leaves_the_agents_frame(monkeypatch):
    def broken(d, o):
        raise OSError("gone")
    monkeypatch.setattr(convert, "prepare", broken)
    svc = Svc(doc())
    O._project_drawn_rail(svc)
    assert svc.doc["designSystem"]["shell"]["chrome"] == "wide-rail"
