"""Data quality and changing many records, through the routes (plan 2026-12-27, parts 1 and 2).

The quality page reads only; a change to many records is planned first, written through the app as the person
(never a sensitive field, never by a member the organisation does not let write), refused when the records changed
since the person looked, listed, and undone — the copy showing each at once.
"""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_feeds import app_door  # noqa: F401 — the fixture
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture


@pytest.mark.asyncio
async def test_quality_is_read_for_every_app_and_for_one_record(studio):
    o, b = studio.owner, studio.base
    q = (await o.get(f"{b}/quality")).json()
    assert q["can_fix"] is True and q["rows"] > 0
    claims = next(r for a in q["apps"] for r in a["records"] if r["record"] == "ab12.claims")
    assert claims["score"] is not None and all("ids" not in p for p in claims["problems"])
    one = (await o.get(f"{b}/quality/records/ab12.claims")).json()
    assert one["rows"] == claims["rows"] and one["can_fix"] is True
    assert (await o.get(f"{b}/quality/records/ab12.nothing")).status_code == 404


@pytest.mark.asyncio
async def test_many_records_are_planned_changed_listed_and_undone(studio, app_door):
    o, b = studio.owner, studio.base
    body = {"record": "ab12.claims", "ids": ["k1", "k3"], "set": {"status": "open"}}
    plan = (await o.post(f"{b}/bulk/plan", json=body)).json()
    assert plan["count"] == 1 and plan["already"] == 1 and plan["changes"] == {"status": "Open"}
    assert plan["sample"][0]["fields"] == [{"field": "Status", "before": "Settled", "after": "Open"}]
    assert "rows" not in plan and not [c for c in app_door if c["op"] == "update"]      # planning writes nothing

    stale = await o.post(f"{b}/bulk/apply", json={**body, "expect": 5})
    assert stale.status_code == 409 and "changed since you looked" in stale.json()["detail"]

    done = (await o.post(f"{b}/bulk/apply", json={**body, "expect": 1})).json()
    assert done["changed"] == 1 and done["shown"] is True
    call = [c for c in app_door if c["op"] == "update"][-1]
    assert call == {**call, "id": "k1", "data": {"status": "Open"}, "email": "test@example.com"}
    ex = (await o.post(f"{b}/explore", json={"record": "ab12.claims", "ids": ["k1"]})).json()
    status_at = [c["key"] for c in ex["columns"]].index("status")
    assert ex["rows"][0][status_at] == "Open"                                        # the copy shows it at once

    recent = (await o.get(f"{b}/bulk/recent")).json()["changes"]
    assert recent[0]["id"] == done["run"] and recent[0]["can_undo"] and recent[0]["words"].startswith("Set Status to Open")
    undone = (await o.post(f"{b}/bulk/{done['run']}/undo")).json()
    assert undone["put_back"] == 1 and undone["skipped"] == []
    assert [c for c in app_door if c["op"] == "update"][-1]["data"] == {"status": "Settled"}
    ex = (await o.post(f"{b}/explore", json={"record": "ab12.claims", "ids": ["k1"]})).json()
    assert ex["rows"][0][status_at] == "Settled"
    assert (await o.post(f"{b}/bulk/{done['run']}/undo")).status_code == 409
    assert (await o.get(f"{b}/bulk/recent")).json()["changes"][0]["undone"] is True


@pytest.mark.asyncio
async def test_a_wrong_value_a_sensitive_field_or_a_member_who_may_not_write_is_refused(studio, app_door):
    o, m, b = studio.owner, studio.member, studio.base
    bad = await o.post(f"{b}/bulk/plan", json={"record": "ab12.claims", "ids": ["k1"], "set": {"status": "Lost"}})
    assert bad.status_code == 422 and "is not a status" in bad.json()["detail"]
    secret = await o.post(f"{b}/bulk/plan", json={"record": "ab12.claims", "ids": ["k1"], "set": {"claimantBankAccount": "x"}})
    assert secret.status_code == 422 and "sensitive" in secret.json()["detail"]
    assert (await m.post(f"{b}/bulk/plan", json={"record": "ab12.claims", "ids": ["k1"], "set": {"status": "Open"}})).status_code == 403
    assert (await m.get(f"{b}/quality")).json()["can_fix"] is False
