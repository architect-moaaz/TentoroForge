"""Asking for access (spec §4.1): opening something you cannot see offers a way to ask; its owner approves or declines."""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, _signup, studio  # noqa: F401 — the fixture


async def _private_report(studio):
    r = await studio.owner.post(f"{studio.base}/items", json={"kind": "report", "name": "Payouts by carrier", "body": REPORT})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_a_person_who_cannot_open_it_asks_and_the_owner_approves(studio):
    rid = await _private_report(studio)
    m, o, b = studio.member, studio.owner, studio.base
    assert (await m.get(f"{b}/items/{rid}")).status_code == 403

    asked = await m.post(f"{b}/items/{rid}/access-requests", json={"note": "I run the Riyadh team"})
    assert asked.status_code == 201, asked.text
    assert asked.json()["status"] == "pending" and asked.json()["item_name"] == "Payouts by carrier"

    mine = (await m.get(f"{b}/access-requests")).json()
    assert [x["status"] for x in mine["mine"]] == ["pending"] and mine["waiting"] == []  # not theirs to answer

    waiting = (await o.get(f"{b}/access-requests")).json()["waiting"]
    assert len(waiting) == 1 and waiting[0]["who"] == "studio-member@example.com" and waiting[0]["note"] == "I run the Riyadh team"

    done = await o.post(f"{b}/access-requests/{waiting[0]['id']}/decision", json={"approve": True})
    assert done.status_code == 200 and done.json()["status"] == "approved"
    assert (await m.get(f"{b}/items/{rid}")).status_code == 200            # now it opens
    assert (await o.get(f"{b}/access-requests")).json()["waiting"] == []
    assert (await m.get(f"{b}/access-requests")).json()["mine"][0]["status"] == "approved"
    shares = (await o.get(f"{b}/items/{rid}/shares")).json()["shares"]
    assert {"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"} in shares


@pytest.mark.asyncio
async def test_a_declined_ask_opens_nothing_and_cannot_be_answered_twice(studio):
    rid = await _private_report(studio)
    m, o, b = studio.member, studio.owner, studio.base
    ask = (await m.post(f"{b}/items/{rid}/access-requests", json={})).json()
    assert (await o.post(f"{b}/access-requests/{ask['id']}/decision", json={"approve": False})).json()["status"] == "declined"
    assert (await m.get(f"{b}/items/{rid}")).status_code == 403
    again = await o.post(f"{b}/access-requests/{ask['id']}/decision", json={"approve": True})
    assert again.status_code == 409 and "declined" in again.json()["detail"]
    # they may ask again after a no
    assert (await m.post(f"{b}/items/{rid}/access-requests", json={})).status_code == 201


@pytest.mark.asyncio
async def test_only_the_owner_answers_and_asking_twice_is_one_ask(studio):
    rid = await _private_report(studio)
    m, o, b = studio.member, studio.owner, studio.base
    first = (await m.post(f"{b}/items/{rid}/access-requests", json={})).json()
    second = (await m.post(f"{b}/items/{rid}/access-requests", json={"level": "editor"})).json()
    assert first["id"] == second["id"] and second["level"] == "editor"       # one ask, raised
    assert len((await o.get(f"{b}/access-requests")).json()["waiting"]) == 1
    # the person who asked cannot approve themselves
    me = await m.post(f"{b}/access-requests/{first['id']}/decision", json={"approve": True})
    assert me.status_code == 403
    assert (await m.get(f"{b}/items/{rid}")).status_code == 403


@pytest.mark.asyncio
async def test_asking_for_what_you_already_have_or_for_nothing_there_is_refused(studio):
    rid = await _private_report(studio)
    m, o, b = studio.member, studio.owner, studio.base
    assert (await o.post(f"{b}/items/{rid}/access-requests", json={})).status_code == 409      # the owner can already
    assert (await m.post(f"{b}/items/{rid}/access-requests", json={"level": "boss"})).status_code == 422
    import uuid
    assert (await m.post(f"{b}/items/{uuid.uuid4()}/access-requests", json={})).status_code == 404
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    assert (await m.post(f"{b}/items/{rid}/access-requests", json={})).status_code == 409      # already shared
    up = await m.post(f"{b}/items/{rid}/access-requests", json={"level": "editor"})              # but may ask for more
    assert up.status_code == 201


@pytest.mark.asyncio
async def test_approving_never_lowers_what_someone_has_and_the_trail_has_it(studio):
    from sqlalchemy import select
    from database import async_session
    from models.audit import AuditLog

    rid = await _private_report(studio)
    m, o, b = studio.member, studio.owner, studio.base
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    ask = (await m.post(f"{b}/items/{rid}/access-requests", json={"level": "editor"})).json()
    await o.post(f"{b}/access-requests/{ask['id']}/decision", json={"approve": True})
    shares = (await o.get(f"{b}/items/{rid}/shares")).json()["shares"]
    assert [s["level"] for s in shares if s["principal_id"] == studio.mid] == ["editor"]
    async with async_session() as db:
        actions = (await db.execute(select(AuditLog.action))).scalars().all()
    assert "studio.access_asked" in actions and "studio.access_approved" in actions
