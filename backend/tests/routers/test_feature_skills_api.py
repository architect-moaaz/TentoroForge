"""/api/orgs/{org}/feature-skills and /api/projects/{id}/feature-skills: the library, its versions, and an app."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import models  # noqa: F401
from main import app
from services.blueprint.service import BlueprintService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))
from test_feature_skills import _helpdesk, _shop, approval_chain  # noqa: E402


def body(**over) -> dict:
    pkg = approval_chain()
    for k in ("slug", "version"):
        pkg.pop(k, None)
    pkg.update(over)
    return pkg


async def _signup(email: str):
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0].title(), "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, (await c.get("/api/auth/me")).json()["id"]


@pytest_asyncio.fixture
async def world(auth_client, org_id):
    """`owner` owns the organisation; `ann` is a plain member; `eve` belongs to another organisation."""
    from database import async_session
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    ann, ann_id = await _signup("ann@example.com")
    async with async_session() as db:
        db.add(OrgMember(org_id=uuid.UUID(org_id), user_id=uuid.UUID(ann_id), role=OrgMemberRole.member,
                         invite_status=InviteStatus.accepted))
        await db.commit()
    eve, _ = await _signup("eve@example.com")
    r = await eve.post("/api/orgs", json={"name": "Other Org", "slug": "other-org"})
    assert r.status_code in (200, 201), r.text
    try:
        yield {"owner": auth_client, "ann": ann, "eve": eve, "org": org_id}
    finally:
        for c in (ann, eve):
            await c.aclose()


def url(w, *rest) -> str:
    return "/".join([f"/api/orgs/{w['org']}/feature-skills", *rest])


@pytest.mark.asyncio
async def test_a_member_keeps_a_feature_skill_and_each_save_is_a_new_version(world):
    r = await world["ann"].post(url(world), json=body())
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["slug"] == "approval-chain" and s["version"] == "1.0.0" and s["author"] == "Ann" and s["can_edit"]
    assert s["holds"]["entities"] == 2 and "workflow" in s["agents"] and [p["name"] for p in s["parameters"]][:2] == ["entity", "approverRole"]
    listed = (await world["owner"].get(url(world))).json()
    assert [x["slug"] for x in listed["skills"]] == ["approval-chain"] and listed["can_manage"] is True

    r = await world["ann"].put(url(world, "approval-chain"), json=body(notes="Approvers see the amount.", bump="major"))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "2.0.0" and [v["version"] for v in r.json()["versions"]] == ["2.0.0", "1.0.0"]
    # The old version is still there, exactly as it was saved.
    old = (await world["owner"].get(url(world, "approval-chain"), params={"version": "1.0.0"})).json()
    assert old["version"] == "1.0.0" and old["notes"] == ""
    assert (await world["owner"].get(url(world, "approval-chain"), params={"version": "9.9.9"})).status_code == 404
    assert (await world["ann"].put(url(world, "approval-chain"), json=body(version="1.5.0"))).status_code == 409
    # A save that would not work is refused in words.
    bad = await world["ann"].post(url(world), json=body(name="Another", parameters=[{"name": "1x"}]))
    assert bad.status_code == 422 and "cannot be a parameter name" in bad.json()["detail"]
    dup = await world["owner"].post(url(world), json=body())
    assert dup.status_code == 409 and "next version" in dup.json()["detail"]


@pytest.mark.asyncio
async def test_only_its_writer_or_an_admin_changes_it_and_no_one_outside_sees_it(world, auth_client):
    await world["owner"].post(url(world), json=body())
    assert (await world["ann"].put(url(world, "approval-chain"), json=body())).status_code == 403
    assert (await world["ann"].delete(url(world, "approval-chain"))).status_code == 403
    for method, path, kw in [("get", url(world), {}), ("get", url(world, "approval-chain"), {}),
                             ("post", url(world), {"json": body(name="Sneaky one")}),
                             ("delete", url(world, "approval-chain"), {})]:
        assert (await getattr(world["eve"], method)(path, **kw)).status_code == 403, (method, path)
    assert (await world["owner"].delete(url(world, "approval-chain"))).status_code == 204
    assert (await world["owner"].get(url(world, "approval-chain"))).status_code == 404


@pytest.mark.asyncio
async def test_an_app_previews_applies_and_gives_a_feature_back(world, tmp_path, monkeypatch):
    shop = _shop(tmp_path / "shop")
    desk = _helpdesk(tmp_path / "desk")
    projects = {
        "shop": SimpleNamespace(id=uuid.uuid4(), org_id=uuid.UUID(world["org"]), output_dir=str(shop), name="Corner Shop"),
        "desk": SimpleNamespace(id=uuid.uuid4(), org_id=uuid.UUID(world["org"]), output_dir=str(desk), name="Acme Help Desk"),
    }
    by_id = {p.id: p for p in projects.values()}

    async def fake_get(project_id, user, db):
        return by_id[project_id]
    monkeypatch.setattr("routers.feature_skills.get_project_with_auth", fake_get)
    monkeypatch.setattr("routers.feature_skills._project_dir", lambda p: Path(p.output_dir))
    await world["owner"].post(url(world), json=body())
    pid = projects["shop"].id

    got = (await world["owner"].get(f"/api/projects/{pid}/feature-skills")).json()
    assert got["applied"] == [] and [e["name"] for e in got["parts"]["entities"]] == ["Order", "Customer"]
    refused = await world["owner"].post(f"/api/projects/{pid}/feature-skills/approval-chain/preview", json={"params": {}})
    assert refused.status_code == 422 and "is needed" in refused.json()["detail"]
    before = (shop / ".forge" / "blueprint" / "current.json").read_bytes()
    seen = (await world["owner"].post(f"/api/projects/{pid}/feature-skills/approval-chain/preview",
                                      json={"params": {"entity": "Order"}})).json()
    assert seen["dry_run"] is True and seen["diff"] and (shop / ".forge" / "blueprint" / "current.json").read_bytes() == before
    done = await world["owner"].post(f"/api/projects/{pid}/feature-skills/approval-chain/apply",
                                     json={"version": "1.0.0", "params": {"entity": "Order"}})
    assert done.status_code == 200, done.text
    assert done.json()["blueprint_version"] == 2 and any(a["name"] == "Order approvals" for a in done.json()["added"])
    got = (await world["owner"].get(f"/api/projects/{pid}/feature-skills")).json()
    assert got["applied"][0]["version"] == "1.0.0" and got["applied"][0]["newer"] == ""
    await world["owner"].put(url(world, "approval-chain"), json=body())
    got = (await world["owner"].get(f"/api/projects/{pid}/feature-skills")).json()
    assert got["applied"][0]["version"] == "1.0.0" and got["applied"][0]["newer"] == "1.1.0"
    apps = (await world["owner"].get(url(world, "approval-chain", "apps"))).json()["apps"]
    assert apps == [] or all(isinstance(a["versions"], list) for a in apps)
    # The app's guidance list now carries the feature's, and it can be switched off there.
    monkeypatch.setattr("routers.skills.get_project_with_auth", fake_get)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: Path(p.output_dir))
    r = await world["owner"].get(f"/api/projects/{pid}/skills")
    assert r.status_code == 200, r.text
    in_use = r.json()["in_use"]
    assert [(a["skill"]["source"], a["via"]) for a in in_use] == [("feature", "feature")]
    off = await world["owner"].put(f"/api/projects/{pid}/skills/feature/approval-chain", json={"on": False})
    assert off.status_code == 200 and off.json()["in_use"] == []

    draft = await world["owner"].post(f"/api/projects/{projects['desk'].id}/feature-skills/extract",
                                      json={"entities": ["ENTITY-001"], "workflows": ["FLOW-001"], "name": "Ticket assignment"})
    assert draft.status_code == 200, draft.text
    d = draft.json()
    assert d["version"] == "1.0.0" and {p["name"] for p in d["parameters"]} >= {"ticket", "customer"}
    saved = await world["owner"].post(url(world), json={k: d[k] for k in ("name", "description", "category", "guidance",
                                                                        "fragment", "parameters", "components", "proofs")})
    assert saved.status_code == 201, saved.text
    assert saved.json()["slug"] == "ticket-assignment"
    assert BlueprintService.load(output_dir=str(desk)).doc.get("appliedSkills") in (None, [])
