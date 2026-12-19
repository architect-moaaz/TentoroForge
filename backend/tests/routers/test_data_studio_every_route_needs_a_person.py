"""No Data Studio route answers a stranger, except the public link that exists to (2026-12-16).

Walks every route the Data Studio routers declare and calls it with no sign-in: anything but 401/403 means a door
was left open (or a new route was added without a guard)."""
from __future__ import annotations

import re
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from main import app

PUBLIC = re.compile(r"^/api/studio-links/")


def _studio_routes():
    from routers.data_studio import router as a
    from routers.data_studio_feeds import router as b
    from routers.data_studio_links import router as c
    from routers.data_studio_sources import router as d

    out = []
    for router in (a, b, c, d):
        for r in router.routes:
            for m in (getattr(r, "methods", None) or set()) - {"HEAD", "OPTIONS"}:
                out.append((m, r.path))
    return sorted(set(out))


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", lambda m: "x" if m.group(0) in ("{token}", "{short_id}") else str(uuid.uuid4()), path)


def test_the_walk_finds_the_routes():
    assert len(_studio_routes()) > 50          # if this drops, the walk is looking at the wrong prefix


@pytest.mark.asyncio
async def test_a_stranger_is_turned_away_from_every_private_route():
    open_doors = []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as stranger:
        for method, path in _studio_routes():
            if PUBLIC.match(path):
                continue
            r = await stranger.request(method, _fill(path), json={})
            if r.status_code not in (401, 403):
                open_doors.append((method, path, r.status_code))
    assert open_doors == []


@pytest.mark.asyncio
async def test_the_public_link_routes_reveal_nothing_for_a_made_up_token(auth_client):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as stranger:
        for method, path in _studio_routes():
            if not PUBLIC.match(path):
                continue
            r = await stranger.request(method, _fill(path), json={"format": "csv"})
            assert r.status_code in (404, 410, 422), (method, path, r.status_code, r.text[:120])
            assert "rows" not in r.text and "tiles" not in r.text
