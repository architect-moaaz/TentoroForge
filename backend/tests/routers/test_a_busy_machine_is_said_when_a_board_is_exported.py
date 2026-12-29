"""A Data Studio export the machine had no browser for says so (2026-12-29).

A PDF or a picture is drawn by a browser, and the one-look browsers share a few places on the machine
(`services.check_browsers.opened`). When every place stayed taken for the whole short wait, the person who pressed
Export reads that the machine is busy and to try again: a 503, not a 500 that reads as a broken board.
"""
from __future__ import annotations

import pytest

from services import check_browsers
from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, studio  # noqa: F401 - the fixture


@pytest.fixture
def no_browser_free(monkeypatch):
    from routers import data_studio as RD

    def busy(fmt, *a, **k):
        raise check_browsers.BrowserUnavailable("The machine is busy (4 browsers were already open for the whole "
                                                "45s wait). Try again in a minute.")
    monkeypatch.setattr(RD.X, "make", busy)


@pytest.mark.asyncio
async def test_a_saved_item_exported_with_no_browser_free_says_the_machine_is_busy(studio, no_browser_free):  # noqa: F811
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    r = await o.post(f"{b}/items/{rid}/export", json={"format": "pdf"})
    assert r.status_code == 503, r.text
    assert "The machine is busy" in r.json()["detail"] and "Try again in a minute" in r.json()["detail"]


@pytest.mark.asyncio
async def test_an_answer_exported_with_no_browser_free_says_the_machine_is_busy(studio, no_browser_free,  # noqa: F811
                                                                                monkeypatch):
    from routers import data_studio as RD
    # The answer itself is not what this is about: it is read as given, and only drawing it finds no browser.
    monkeypatch.setattr(RD.Q, "run", lambda *a, **k: {"query": REPORT["query"], "columns": [], "rows": []})
    o, b = studio.owner, studio.base
    r = await o.post(f"{b}/export", json={"query": REPORT["query"], "format": "png", "title": "Answer"})
    assert r.status_code == 503, r.text
    assert "The machine is busy" in r.json()["detail"] and "Try again in a minute" in r.json()["detail"]
