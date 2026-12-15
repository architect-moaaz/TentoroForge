"""What changes who sees data, sends it out, connects to it or writes into an app is in the organisation's audit
trail, with who did it (2026-12-16); and an unremarkable action is not."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, studio  # noqa: F401 — the fixture
from tests.routers.test_data_studio_feeds import app_door  # noqa: F401


async def _trail(org_id: str) -> list:
    from database import async_session
    from models.audit import AuditLog

    async with async_session() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.org_id == uuid.UUID(org_id), AuditLog.action.like("studio.%")))).scalars().all()
    return rows


@pytest.mark.asyncio
async def test_the_actions_that_matter_are_in_the_trail_with_who(studio, app_door):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "Audit me", "body": REPORT})).json()["id"]
    await o.get(f"{b}/items/{rid}")                                        # opening is not a trail entry
    await o.put(f"{b}/items/{rid}", json={"name": "Audit me, renamed"})     # nor is saving
    made = (await o.post(f"{b}/items/{rid}/links", json={"password": "p4ss"})).json()
    await o.delete(f"{b}/items/{rid}/links/{made['id']}")
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    await o.post(f"{b}/explore/rows", json={"record": "ab12.claims", "rows": [{"claimNumber": "A-1", "status": "Open"}]})
    await o.post(f"{b}/explore/cell", json={"record": "ab12.claims", "id": "k1", "changes": {"status": "Settled"}})
    await o.delete(f"{b}/items/{rid}")

    got = await _trail(studio.org)
    actions = [r.action for r in got]
    for wanted in ("studio.created", "studio.link_made", "studio.link_revoked", "studio.shared", "studio.rows_added",
                   "studio.cell_changed", "studio.deleted"):
        assert wanted in actions, (wanted, actions)
    assert "studio.viewed" not in actions and "studio.saved" not in actions
    link = next(r for r in got if r.action == "studio.link_made")
    assert link.changes["by"] == "test@example.com" and link.org_id == uuid.UUID(studio.org)
    assert link.user_id is not None and link.resource_type == "studio_item" and link.resource_id == rid
    # what is kept is simple: never a password, a row or a settings object
    text = " ".join(str(r.changes) for r in got)
    assert "p4ss" not in text


@pytest.mark.asyncio
async def test_a_folder_is_not_audit_noise_and_a_failed_trail_never_stops_the_action(studio, monkeypatch):
    o, b = studio.owner, studio.base
    await o.post(f"{b}/items", json={"kind": "folder", "name": "Just a folder", "body": {}})
    assert [r for r in await _trail(studio.org) if r.action == "studio.created"] == []

    import services.audit_service as AS

    async def broken(*a, **k):
        raise RuntimeError("the trail is down")

    monkeypatch.setattr(AS, "audit_log", broken)
    made = await o.post(f"{b}/items", json={"kind": "report", "name": "Still saved", "body": REPORT})
    assert made.status_code == 201                                         # the person's work goes through
    assert (await o.get(f"{b}/items/{made.json()['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_a_database_failure_in_the_trail_rolls_back_only_the_trail(studio, monkeypatch):
    """A real write error (not just a raised exception) poisons a transaction unless it is isolated in a savepoint."""
    import services.audit_service as AS
    from models.audit import AuditLog

    real = AS.audit_log

    async def poisoned(db, *a, **k):
        db.add(AuditLog(action="x" * 500, resource_type="y"))        # too long / invalid for its column on a real database
        entry = await real(db, *a, **k)
        raise RuntimeError("fails after a write was attempted")

    monkeypatch.setattr(AS, "audit_log", poisoned)
    o, b = studio.owner, studio.base
    made = await o.post(f"{b}/items", json={"kind": "report", "name": "Survives", "body": REPORT})
    assert made.status_code == 201
    assert (await o.get(f"{b}/items/{made.json()['id']}")).json()["name"] == "Survives"
    assert [r for r in await _trail(studio.org) if r.action == "studio.created"] == []     # and the trail kept none of it
