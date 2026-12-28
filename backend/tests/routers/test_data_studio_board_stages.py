"""Board stages (plan 2026-12-23 part H): with drafts on, an editor's saves are a draft and the board's viewers keep
seeing the published version, in the app, by link and through a key, until someone publishes. Publishing and going
back to an earlier version are audited, and neither makes a new version."""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

TILE = {"id": "t1", "kind": "report", "title": "By status", "w": 4, "h": 2,
        "query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                  "dimensions": [{"field": "status"}]}}
TEXT = {"id": "t2", "kind": "text", "title": "New note", "text": "draft only", "w": 2, "h": 1}


@pytest.mark.asyncio
async def test_viewers_see_the_published_board_until_a_draft_is_published(studio):
    o, m, b = studio.owner, studio.member, studio.base
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": {"tiles": [TILE]}})).json()["id"]
    await o.put(f"{b}/items/{bid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    on = (await o.post(f"{b}/items/{bid}/stage", json={"on": True})).json()
    assert on["body"]["stage"]["published"] == 1

    saved = (await o.put(f"{b}/items/{bid}", json={"name": "Desk v2", "body": {"tiles": [TILE, TEXT]}})).json()
    assert saved["version"] == 2 and saved["body"]["stage"]["published"] == 1, "an edit keeps the stage"
    seen = (await m.get(f"{b}/items/{bid}")).json()
    assert seen["name"] == "Desk" and [t["id"] for t in seen["body"]["tiles"]] == ["t1"] and "stage" not in seen["body"]
    ran = (await m.post(f"{b}/items/{bid}/run", json={})).json()
    assert [t["id"] for t in ran["tiles"]] == ["t1"], "the viewer's answer is the published board's"
    draft = (await o.post(f"{b}/items/{bid}/run", json={})).json()
    assert [t["id"] for t in draft["tiles"]] == ["t1", "t2"], "the editor works on the draft"
    as_viewers = (await o.post(f"{b}/items/{bid}/run", json={"published": True})).json()
    assert [t["id"] for t in as_viewers["tiles"]] == ["t1"]

    assert (await m.post(f"{b}/items/{bid}/stage", json={})).status_code == 403, "a viewer cannot publish"
    pub = (await o.post(f"{b}/items/{bid}/stage", json={})).json()
    assert pub["body"]["stage"]["published"] == 2 and pub["version"] == 2, "publishing is not a new version"
    seen = (await m.get(f"{b}/items/{bid}")).json()
    assert seen["name"] == "Desk v2" and [t["id"] for t in seen["body"]["tiles"]] == ["t1", "t2"]

    back = (await o.post(f"{b}/items/{bid}/stage", json={"publish": 1})).json()
    assert back["body"]["stage"]["published"] == 1
    assert (await m.get(f"{b}/items/{bid}")).json()["name"] == "Desk"
    assert (await o.post(f"{b}/items/{bid}/stage", json={"publish": 99})).status_code == 404

    restored = (await o.post(f"{b}/items/{bid}/restore", json={"version": 1})).json()
    assert restored["body"]["stage"]["published"] == 1, "bringing back an old draft keeps what is published"

    off = (await o.post(f"{b}/items/{bid}/stage", json={"on": False})).json()
    assert "stage" not in off["body"]
    assert (await m.get(f"{b}/items/{bid}")).json()["version"] == off["version"], "without drafts every save is seen"

    acts = (await o.get(f"{b}/items/{bid}/activity")).json()
    said = [a.get("action") or a.get("kind") or a.get("what") for a in (acts if isinstance(acts, list) else acts.get("events", []))]
    assert {"stages_on", "published", "rolled_back", "stages_off"} <= set(said)


@pytest.mark.asyncio
async def test_a_link_shows_the_published_board(studio):
    o, b = studio.owner, studio.base
    from httpx import ASGITransport, AsyncClient
    from main import app

    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": {"tiles": [TILE]}})).json()["id"]
    await o.post(f"{b}/items/{bid}/stage", json={"on": True})
    await o.put(f"{b}/items/{bid}", json={"name": "Desk", "body": {"tiles": [TILE, TEXT]}})
    made = await o.post(f"{b}/items/{bid}/links", json={"cut": [], "mode": "view"})
    if made.status_code == 403:
        pytest.skip("link sharing is off in this organisation")
    token = made.json()["token"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anyone:
        got = (await anyone.post(f"/api/studio-links/{token}/open", json={})).json()
    assert [t["id"] for t in got["layout"]["tiles"]] == ["t1"] and [t["id"] for t in got["tiles"]] == ["t1"]
