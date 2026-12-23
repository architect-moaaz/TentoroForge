"""Data Studio phases 2–3 (2026-12-09): saved reports and boards, sharing,
whose rows a viewer sees, links, exports, versions, schedules and terms.

Real sign-ups and a real (test) platform database; the apps' copy is real
Parquet from a stand-in app database; each app's door (which rows a person may
read) and the model are stood in.
"""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app
from tests.test_data_studio_answers_from_the_apps_data import _cat, _reader

REPORT = {"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                    "dimensions": [{"field": "status"}]}}


async def _signup(email: str):
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0], "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, (await c.get("/api/auth/me")).json()["id"]


@pytest_asyncio.fixture
async def studio(auth_client, org_id, tmp_path, monkeypatch):
    from database import async_session
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    from routers import data_studio as RD
    from services.data_studio import door, org as O, slices, sync

    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "x" * 32)
    cat = _cat()
    oid = uuid.UUID(org_id)
    sync.copy_all(oid, cat, {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)
    project = SimpleNamespace(short_id="ab12", name="Claimsdesk", output_dir=None, id=uuid.uuid4())

    async def catalogue_for(db, o):
        import copy
        return copy.deepcopy(cat), [project]

    door_calls = []

    async def fake_door(db, project, side, *, op, email, entity, **k):
        door_calls.append((email, entity))
        # the member may read the first two claims and every carrier
        return {"ids": ["k1", "k2"] if entity == "claims" else ["c1", "c2", "c3"], "complete": True}

    async def on(*a, **k):
        return None

    monkeypatch.setattr(O, "apps_catalogue", catalogue_for)
    monkeypatch.setattr(door, "call", fake_door)
    monkeypatch.setattr("services.features.require_enabled", on)
    monkeypatch.setattr("services.credits.gate", on)
    slices.forget()
    gate = RD.router.dependencies[0].dependency
    app.dependency_overrides[gate] = lambda: None

    member, mid = await _signup("studio-member@example.com")
    async with async_session() as db:
        db.add(OrgMember(org_id=oid, user_id=uuid.UUID(mid), role=OrgMemberRole.member, invite_status=InviteStatus.accepted))
        await db.commit()
    base = f"/api/orgs/{org_id}/studio"
    try:
        yield SimpleNamespace(owner=auth_client, member=member, base=base, mid=mid, door=door_calls, org=org_id)
    finally:
        app.dependency_overrides.pop(gate, None)
        await member.aclose()


@pytest.mark.asyncio
async def test_a_saved_report_is_versioned_and_put_back(studio):
    o, b = studio.owner, studio.base
    r = await o.post(f"{b}/items", json={"kind": "report", "name": "Claims by status", "body": REPORT})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    bad = await o.post(f"{b}/items", json={"kind": "report", "name": "x",
                                          "body": {"query": {"from": {"record": "ab12.claims"}, "dimensions": [{"field": "nope"}]}}})
    assert bad.status_code == 422 and "no field" in bad.json()["detail"]
    await o.put(f"{b}/items/{rid}", json={"name": "Claims by status, renamed"})
    versions = (await o.get(f"{b}/items/{rid}/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]
    back = (await o.post(f"{b}/items/{rid}/restore", json={"version": 1})).json()
    assert back["name"] == "Claims by status" and back["version"] == 3


@pytest.mark.asyncio
async def test_nothing_is_seen_until_it_is_shared_and_a_viewer_cannot_change_it(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "Private", "body": REPORT})).json()["id"]
    assert (await m.get(f"{b}/items/{rid}")).status_code == 403
    assert rid not in [i["id"] for i in (await m.get(f"{b}/items")).json()]
    r = await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "member_role", "principal_id": "member", "level": "viewer"}]})
    assert r.status_code == 200, r.text
    assert (await m.get(f"{b}/items/{rid}")).json()["level"] == "viewer"
    refused = await m.put(f"{b}/items/{rid}", json={"name": "mine now"})
    assert refused.status_code == 403
    # the organisation decides who may create: admins only, by default
    assert (await m.post(f"{b}/items", json={"kind": "report", "name": "x", "body": REPORT})).status_code == 403
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    assert (await m.post(f"{b}/items", json={"kind": "report", "name": "x", "body": REPORT})).status_code == 201


@pytest.mark.asyncio
async def test_each_person_sees_their_own_rows_unless_the_owner_shows_the_same_numbers(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    mine = (await m.post(f"{b}/items/{rid}/run", json={})).json()
    rows = dict(mine["tiles"][0]["rows"])
    assert rows == {"Settled": 2} and mine["rows_mode"] == "own"         # only k1 and k2, as the app said
    assert ("studio-member@example.com", "claims") in studio.door
    owners = dict((await o.post(f"{b}/items/{rid}/run", json={})).json()["tiles"][0]["rows"])
    assert owners == {"Settled": 3, "Open": 1}                             # an owner sees every row
    await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}],
                                                 "rows": "same"})
    same = (await m.post(f"{b}/items/{rid}/run", json={})).json()
    assert dict(same["tiles"][0]["rows"]) == owners and same["rows_mode"] == "same"
    # Explore and Ask follow the person's rows too
    ex = (await m.post(f"{b}/explore", json={"record": "ab12.claims"})).json()
    assert ex["total"] == 2


@pytest.mark.asyncio
async def test_a_board_runs_its_tiles_under_one_filter_bar(studio):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    board = {"tiles": [{"kind": "report", "report_id": rid, "title": "By status", "w": 2},
                       {"kind": "report", "title": "Paid", "w": 1, "query": {"from": {"record": "ab12.claims"},
                        "measures": [{"key": "p", "aggregation": "sum", "field": "approvedPayoutAmount"}]}},
                       {"kind": "text", "title": "Note", "text": "Demo"}]}
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Weekly", "body": board})).json()["id"]
    out = (await o.post(f"{b}/items/{bid}/run", json={"filters": [{"label": "Status", "value": "Settled"}]})).json()
    tiles = {t["title"]: t for t in out["tiles"]}
    assert dict(tiles["By status"]["rows"]) == {"Settled": 3}
    assert tiles["Paid"]["rows"] == [[3900.0]] and tiles["Note"]["kind"] == "text"
    status = next(o for o in out["filter_options"] if o["label"] == "Status")
    assert status["choices"] == ["Open", "Settled"] and status["kind"] == "choice" and status["shown"]


@pytest.mark.asyncio
async def test_a_link_shows_only_its_cut_asks_for_its_password_and_can_be_turned_off(studio):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    made = await o.post(f"{b}/items/{rid}/links", json={"cut": [{"label": "Status", "value": "Open"}], "cut_label": "Open only",
                                                         "password": "s3cret", "expires_in_days": 30})
    assert made.status_code == 201, made.text
    token, lid = made.json()["token"], made.json()["id"]
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        about = (await anyone.get(f"/api/studio-links/{token}")).json()
        assert about["needs"]["password"] is True and "rows" not in about
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "wrong"})).status_code == 401
        opened = (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "s3cret"})).json()
        assert dict(opened["tiles"][0]["rows"]) == {"Open": 1} and opened["rows_mode"] == "link"
        x = await anyone.post(f"/api/studio-links/{token}/export", json={"password": "s3cret", "format": "csv"})
        assert x.status_code == 200 and b"Open" in x.content and b"Settled" not in x.content
        assert (await o.get(f"{b}/items/{rid}/links")).json()[0]["opens"] == 1
        await o.delete(f"{b}/items/{rid}/links/{lid}")
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "s3cret"})).status_code == 410
        assert (await anyone.get("/api/studio-links/not-a-token")).status_code == 404
    finally:
        await anyone.aclose()
    # sources, datasets and feeds are never linkable, and the organisation can turn links off
    fid = (await o.post(f"{b}/items", json={"kind": "folder", "name": "F", "body": {}})).json()["id"]
    assert (await o.post(f"{b}/items/{fid}/links", json={})).status_code == 422
    await o.put(f"{b}/settings", json={"links": False})
    assert (await o.post(f"{b}/items/{rid}/links", json={})).status_code == 403


@pytest.mark.asyncio
async def test_exports_are_native_files(studio):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    xl = await o.post(f"{b}/items/{rid}/export", json={"format": "xlsx"})
    assert xl.status_code == 200 and 'filename="By-status.xlsx"' in xl.headers["content-disposition"]
    assert any("chart" in n for n in zipfile.ZipFile(io.BytesIO(xl.content)).namelist())
    csv = await o.post(f"{b}/export", json={"query": REPORT["query"], "format": "csv", "title": "Answer"})
    assert csv.status_code == 200 and b"Settled" in csv.content
    assert (await o.post(f"{b}/items/{rid}/export", json={"format": "docx"})).status_code == 422


@pytest.mark.asyncio
async def test_a_schedule_sends_the_export_to_its_people(studio, monkeypatch):
    from database import async_session
    from models.data_studio import StudioSchedule
    from services.data_studio import clock

    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By status", "body": REPORT})).json()["id"]
    s = await o.post(f"{b}/items/{rid}/schedules", json={"every": {"kind": "weekly", "weekday": 0, "hour": 9},
                                                         "format": "csv", "recipients": ["boss@example.com"],
                                                         "share_with": [{"principal_kind": "user", "principal_id": studio.mid}]})
    assert s.status_code == 201, s.text
    assert s.json()["words"] == "Every Monday at 09:00"
    sent = []

    async def capture(to, subject, html, files=None):
        sent.append((to, [f[0] for f in files or []]))
        return True
    monkeypatch.setattr("services.email_service.send_with_files", capture)
    async with async_session() as db:
        sched = await db.get(StudioSchedule, uuid.UUID(s.json()["id"]))
        said = await clock.deliver(db, sched)
    assert said == "Sent to 2 people."
    assert sorted(t for t, _ in sent) == ["boss@example.com", "studio-member@example.com"]
    assert sent[0][1] == ["By-status.csv"]


@pytest.mark.asyncio
async def test_terms_are_agreed_by_admins_and_a_board_can_be_drafted(studio, monkeypatch):
    o, m, b = studio.owner, studio.member, studio.base
    term = {"definition": "A claim still being worked", "record": "ab12.claims",
            "where": [{"field": "status", "op": "is", "value": "Open"}]}
    assert (await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": term})).status_code == 201
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    # anyone who may create may propose a term (2026-12-22); it counts in no number until a data owner agrees it
    proposed = await m.post(f"{b}/items", json={"kind": "term", "name": "x", "body": term})
    assert proposed.status_code == 201 and proposed.json()["body"]["status"] == "proposed"
    reply = {"name": "Claims manager", "tiles": [
        {"title": "Open claims", "w": 1, "query": {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}],
                                                    "where": [{"field": "status", "op": "is", "value": "Open"}]}},
        {"title": "Broken", "query": {"from": {"record": "ab12.nothing"}}}]}
    monkeypatch.setattr("services.llm_client.complete", lambda **k: json.dumps(reply))
    d = await o.post(f"{b}/boards/draft", json={"for_whom": "the claims manager"})
    assert d.status_code == 201, d.text
    assert d.json()["dropped"] == 1 and [t["title"] for t in d.json()["body"]["tiles"]] == ["Open claims"]
