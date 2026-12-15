"""An owner of one organisation holds ids from another and tries them under their own URL, or under the other's
(2026-12-16). Every item-scoped action must answer "not here" (404) or "not yours" (403) and never the item."""
from __future__ import annotations

import uuid

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, _signup, studio  # noqa: F401 — the fixture


@pytest.mark.asyncio
async def test_ids_from_another_organisation_open_nothing(studio):
    a, base_a = studio.owner, studio.base
    secret = await a.post(f"{base_a}/items", json={"kind": "report", "name": "Org A only", "body": REPORT})
    rid = secret.json()["id"]
    link = (await a.post(f"{base_a}/items/{rid}/links", json={})).json()
    sched = await a.post(f"{base_a}/items/{rid}/schedules", json={"every": {"kind": "weekly", "weekday": 1, "hour": 9}, "recipients": ["boss@example.com"]})

    b, _ = await _signup("studio-other-org-owner@example.com")
    try:
        mine = await b.post("/api/orgs", json={"name": "Other Org", "slug": "other-org-x"})
        assert mine.status_code in (200, 201), mine.text
        base_b = f"/api/orgs/{mine.json()['id']}/studio"

        reads = [("GET", f"/items/{rid}"), ("GET", f"/items/{rid}/versions"), ("GET", f"/items/{rid}/shares"),
                 ("GET", f"/items/{rid}/links"), ("GET", f"/items/{rid}/schedules"), ("GET", f"/items/{rid}/activity")]
        writes = [("PUT", f"/items/{rid}", {"name": "stolen"}), ("DELETE", f"/items/{rid}", None),
                  ("POST", f"/items/{rid}/run", {}), ("POST", f"/items/{rid}/export", {"format": "csv"}),
                  ("POST", f"/items/{rid}/links", {}), ("POST", f"/items/{rid}/trust", {"trusted": True}),
                  ("POST", f"/items/{rid}/restore", {"version": 1}),
                  ("PUT", f"/items/{rid}/shares", {"shares": []}),
                  ("DELETE", f"/items/{rid}/links/{link['id']}", None)]
        assert sched.status_code == 201, sched.text                       # the attack must really have something to attack
        writes.append(("DELETE", f"/items/{rid}/schedules/{sched.json()['id']}", None))

        for method, path, *body in [(m, p, None) for m, p in reads] + writes:
            # under the attacker's own organisation: the item is not there
            r = await b.request(method, base_b + path, json=(body[0] if body and body[0] is not None else None))
            assert r.status_code in (404, 403, 422), (method, path, r.status_code, r.text[:100])
            assert "Org A only" not in r.text
            # under the victim's organisation: not a member, so not allowed
            r = await b.request(method, base_a + path, json=(body[0] if body and body[0] is not None else None))
            assert r.status_code in (401, 403, 404), (method, path, r.status_code, r.text[:100])
            assert "Org A only" not in r.text

        # nothing changed
        still = (await a.get(f"{base_a}/items/{rid}")).json()
        assert still["name"] == "Org A only"
        assert (await a.get(f"{base_a}/items/{rid}/links")).json()[0]["revoked"] is False
        # and the listing in the other organisation is its own
        assert (await b.get(f"{base_b}/items")).json() == []
        assert (await b.get(base_a)).status_code in (401, 403, 404)           # not even the overview of A
    finally:
        await b.aclose()


@pytest.mark.asyncio
async def test_a_random_item_id_is_not_found_not_a_server_error(studio):
    for path in ("/items/not-a-uuid", f"/items/{uuid.uuid4()}", f"/sources/{uuid.uuid4()}", f"/feeds/{uuid.uuid4()}"):
        r = await studio.owner.get(studio.base + path)
        assert r.status_code in (404, 405, 422), (path, r.status_code)
