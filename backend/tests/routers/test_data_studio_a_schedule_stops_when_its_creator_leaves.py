"""A scheduled export goes out as the person who set it up. When that person leaves the organisation it stops, and
says why, instead of sending the organisation's data under a name with no standing (2026-12-16)."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import delete, select

from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, studio  # noqa: F401 — the fixture


async def _make_due(sched_id: str) -> None:
    from database import async_session
    from models.data_studio import StudioSchedule

    async with async_session() as db:
        s = await db.get(StudioSchedule, uuid.UUID(sched_id))
        s.next_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        s.enabled = True
        await db.commit()


async def _sched(sched_id: str):
    from database import async_session
    from models.data_studio import StudioSchedule

    async with async_session() as db:
        s = await db.get(StudioSchedule, uuid.UUID(sched_id))
        await db.refresh(s)
        return s


@pytest.mark.asyncio
async def test_an_export_stops_when_the_person_who_set_it_up_leaves(studio, monkeypatch):
    from database import async_session
    from models.org import OrgMember
    from services.data_studio import clock

    sent = []

    async def fake_send(to, subject, body, files=None, *a, **k):
        sent.append((to, subject))
        return True

    monkeypatch.setattr("services.email_service.send_with_files", fake_send)
    o, m, b = studio.owner, studio.member, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "Weekly claims", "body": REPORT})).json()["id"]
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "editor"}]})
    made = await m.post(f"{b}/items/{rid}/schedules", json={"every": {"kind": "daily", "hour": 7}, "format": "csv", "recipients": ["kim@example.com"]})
    assert made.status_code == 201, made.text
    sid = made.json()["id"]

    # while they are in the organisation it goes out
    await _make_due(sid)
    await clock.due_schedules()
    assert [to for to, _ in sent] == ["kim@example.com"]
    assert (await _sched(sid)).enabled is True

    # they leave: it stops, sends nothing, and says why
    async with async_session() as db:
        await db.execute(delete(OrgMember).where(OrgMember.org_id == uuid.UUID(studio.org), OrgMember.user_id == uuid.UUID(studio.mid)))
        await db.commit()
    await _make_due(sid)
    await clock.due_schedules()
    after = await _sched(sid)
    assert [to for to, _ in sent] == ["kim@example.com"]                    # nothing more was sent
    assert after.enabled is False and "no longer in the organisation" in (after.last_result or "")


@pytest.mark.asyncio
async def test_an_export_set_up_by_someone_still_here_is_not_stopped(studio, monkeypatch):
    from services.data_studio import clock

    sent = []

    async def fake_send(to, subject, body, files=None, *a, **k):
        sent.append(to)
        return True

    monkeypatch.setattr("services.email_service.send_with_files", fake_send)
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "Mine", "body": REPORT})).json()["id"]
    sid = (await o.post(f"{b}/items/{rid}/schedules", json={"every": {"kind": "daily", "hour": 7}, "format": "csv",
                                                           "recipients": ["a@example.com", "b@example.com"]})).json()["id"]
    await _make_due(sid)
    await clock.due_schedules()
    assert sorted(sent) == ["a@example.com", "b@example.com"] and (await _sched(sid)).enabled is True
