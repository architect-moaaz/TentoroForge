"""Cross-app links end to end (spec §3.3): an admin sees proposals and answers; a Yes changes what reports can group by;
taking it away says so in words; a member cannot answer."""
from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture
from tests import test_data_studio_links_two_apps_by_a_value_they_share as T

BAD = {"a": {"record": "sh01.orders", "field": "customerEmail"}, "b": {"record": "st01.guests", "field": "email"}, "answer": "yes"}
GOOD = {"a": {"record": "sh01.customers", "field": "email"}, "b": {"record": "st01.guests", "field": "email"}}


@pytest.fixture
def two_apps(studio, monkeypatch):  # noqa: F811
    from services.data_studio import org as O, slices, sync

    cat = T._cat()
    projects = [SimpleNamespace(short_id=s, name=n, output_dir=None, id=uuid.uuid4()) for s, n in (("sh01", "Shop"), ("st01", "Stay"))]

    async def apps_catalogue(db, o):
        return copy.deepcopy(cat), projects

    monkeypatch.setattr(O, "apps_catalogue", apps_catalogue)
    sync.copy_all(uuid.UUID(studio.org), cat, {"sh01": ("x", "preview"), "st01": ("y", "preview")}, reader=T._reader)
    slices.forget()
    return studio


@pytest.mark.asyncio
async def test_an_admin_sees_the_proposal_says_yes_and_reports_can_group_by_the_other_app(two_apps):
    o, b = two_apps.owner, two_apps.base
    got = (await o.get(f"{b}/matches")).json()
    assert len(got["proposals"]) == 1 and got["answered"] == []
    assert "matched on email for 75%" in got["proposals"][0]["say"]

    done = await o.post(f"{b}/matches", json={**GOOD, "answer": "yes"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "yes" and done.json()["in_use"] and done.json()["shared"] == 3
    name = "match_" + done.json()["id"][:8]

    after = (await o.get(f"{b}/matches")).json()
    assert after["proposals"] == [] and [a["status"] for a in after["answered"]] == ["yes"]

    overview = (await o.get(b)).json()
    guests = next(r for a in overview["apps"] for r in a["records"] if r["key"] == "st01.guests")
    link = next(f for f in guests["fields"] if f["name"] == name)
    assert link["same_in_another_app"] and link["links_to"] == "sh01.customers" and link["label"] == "Customer (Shop)"

    q = {"from": {"record": "st01.guests"}, "measures": [{"key": "n", "aggregation": "sum", "field": "nights"}],
         "dimensions": [{"field": name}], "sort": {"by": "n", "order": "desc"}}
    rows = (await o.post(f"{b}/query", json={"query": q})).json()["rows"]
    assert rows[0] == ["Li Wei", 6] and ["(none)", 1] in rows

    # saved in a report, it keeps working; taken away, it is refused in words and the report is not damaged
    rep = await o.post(f"{b}/items", json={"kind": "report", "name": "Nights by customer", "body": {"query": q}})
    assert rep.status_code == 201, rep.text
    assert (await o.delete(f"{b}/matches/{done.json()['id']}")).status_code == 204
    gone = await o.post(f"{b}/query", json={"query": q})
    assert gone.status_code == 422 and "no field" in gone.json()["detail"]
    assert (await o.get(f"{b}/items/{rep.json()['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_a_no_is_remembered_and_a_not_sure_can_be_answered_again(two_apps):
    o, b = two_apps.owner, two_apps.base
    assert (await o.post(f"{b}/matches", json={**GOOD, "answer": "no"})).json()["status"] == "no"
    got = (await o.get(f"{b}/matches")).json()
    assert got["proposals"] == [] and got["answered"][0]["status"] == "no" and not got["answered"][0]["in_use"]
    # the same pair, named the other way round, is the same answer
    swapped = {"a": GOOD["b"], "b": GOOD["a"], "answer": "unsure"}
    assert (await o.post(f"{b}/matches", json=swapped)).json()["status"] == "unsure"
    assert len((await o.get(f"{b}/matches")).json()["answered"]) == 1


@pytest.mark.asyncio
async def test_a_yes_is_measured_here_and_refused_when_it_does_not_fit(two_apps):
    o, b = two_apps.owner, two_apps.base
    r = await o.post(f"{b}/matches", json=BAD)
    assert r.status_code == 422 and ("too few" in r.json()["detail"] or "same value" in r.json()["detail"])
    same_app = await o.post(f"{b}/matches", json={"a": {"record": "sh01.customers", "field": "email"},
                                                 "b": {"record": "sh01.orders", "field": "customerEmail"}, "answer": "yes"})
    assert same_app.status_code == 422 and "different apps" in same_app.json()["detail"]
    sensitive = await o.post(f"{b}/matches", json={"a": {"record": "sh01.customers", "field": "iban"}, "b": GOOD["b"], "answer": "yes"})
    assert sensitive.status_code == 422
    assert (await o.post(f"{b}/matches", json={**GOOD, "answer": "maybe"})).status_code == 422


@pytest.mark.asyncio
async def test_only_an_owner_or_admin_may_see_or_answer(two_apps):
    m, b = two_apps.member, two_apps.base
    assert (await m.get(f"{b}/matches")).status_code == 403
    assert (await m.post(f"{b}/matches", json={**GOOD, "answer": "yes"})).status_code == 403


@pytest.mark.asyncio
async def test_the_answer_is_in_the_organisations_audit_trail(two_apps):
    from sqlalchemy import select
    from database import async_session
    from models.audit import AuditLog

    await two_apps.owner.post(f"{two_apps.base}/matches", json={**GOOD, "answer": "yes"})
    async with async_session() as db:
        actions = (await db.execute(select(AuditLog.action))).scalars().all()
    assert "studio.match_answered" in actions
