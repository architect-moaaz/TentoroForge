"""/api/orgs/{org}/skills and /api/projects/{id}/skills."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import models  # noqa: F401
from services import skill_library as lib

GOOD = "---\nname: Tidy Tables\ndescription: Makes tables tidy.\n---\n" + ("Use zebra rows and right-align numbers. " * 12)


def first_slug(category=None):
    items = sorted((s for s in lib.library().values() if category is None or s.category == category), key=lambda s: s.slug)
    return items[0].slug


@pytest.mark.asyncio
async def test_catalogue_lists_library(auth_client, org_id):
    r = await auth_client.get(f"/api/orgs/{org_id}/skills")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["skills"]) >= 50
    assert body["can_manage"] is True and body["max_in_use"] == 12
    assert {c["key"] for c in body["categories"]} <= set(lib.CATEGORIES)
    assert "body" not in body["skills"][0]


@pytest.mark.asyncio
async def test_detail_and_unknown(auth_client, org_id):
    slug = first_slug()
    r = await auth_client.get(f"/api/orgs/{org_id}/skills/library/{slug}")
    assert r.status_code == 200 and len(r.json()["body"]) > 200
    assert (await auth_client.get(f"/api/orgs/{org_id}/skills/library/nope-nope")).status_code == 404
    assert (await auth_client.get(f"/api/orgs/{org_id}/skills/evil/{slug}")).status_code == 404
    assert (await auth_client.get(f"/api/orgs/{org_id}/skills/library/..%2F..%2Fx")).status_code in (404, 422)


@pytest.mark.asyncio
async def test_file_path_traversal_refused(auth_client, org_id):
    slug = first_slug()
    for bad in ("../../../../etc/passwd", "/etc/passwd"):
        r = await auth_client.get(f"/api/orgs/{org_id}/skills/library/{slug}/file", params={"path": bad})
        assert r.status_code in (400, 404, 422)


@pytest.mark.asyncio
async def test_org_wide_use_and_counts(auth_client, org_id):
    slug = first_slug()
    r = await auth_client.put(f"/api/orgs/{org_id}/skills/library/{slug}/use", json={"on": True})
    assert r.status_code == 200, r.text
    rows = (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]
    assert [s for s in rows if s["slug"] == slug][0]["on_for_org"] is True
    await auth_client.put(f"/api/orgs/{org_id}/skills/library/{slug}/use", json={"on": False})
    rows = (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]
    assert [s for s in rows if s["slug"] == slug][0]["on_for_org"] is False


@pytest.mark.asyncio
async def test_org_wide_limit_is_twelve(auth_client, org_id):
    from services import skill_overlap as ov
    slugs = [s.slug for s in ov.keep_first(sorted(lib.library().values(), key=lambda s: s.slug))[0]]
    for s in slugs[:12]:
        assert (await auth_client.put(f"/api/orgs/{org_id}/skills/library/{s}/use", json={"on": True})).status_code == 200
    r = await auth_client.put(f"/api/orgs/{org_id}/skills/library/{slugs[12]}/use", json={"on": True})
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_import_from_github_and_delete(auth_client, org_id, monkeypatch):
    from services import skills as sk

    async def fake_fetch(url, slug="", category="", client=None):
        f = sk.skill_from_text(GOOD, source_url=url, source_ref="a" * 40, license_id="MIT")
        return f if isinstance(f, dict) else vars(f)
    monkeypatch.setattr("services.skill_import.fetch", fake_fetch)
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code in (200, 201), r.text
    slug = r.json()["slug"]
    cat = (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]
    assert any(s["slug"] == slug and s["source"] == "org" for s in cat)
    assert (await auth_client.delete(f"/api/orgs/{org_id}/skills/org/{slug}")).status_code in (200, 204)
    cat = (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]
    assert not any(s["slug"] == slug and s["source"] == "org" for s in cat)


@pytest.mark.asyncio
async def test_import_failure_is_422_with_reason(auth_client, org_id, monkeypatch):
    from services import skills as sk

    async def boom(url, slug="", category="", client=None):
        raise sk.SkillError("That repository was not found, or it is private.")
    monkeypatch.setattr("services.skill_import.fetch", boom)
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code == 422 and "private" in r.text
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://evil.com/a/b"})
    assert r.status_code == 422
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b", "category": "nope"})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_unauthenticated_refused(client, org_id=None):
    r = await client.get(f"/api/orgs/{uuid.uuid4()}/skills")
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_project_skills_flow(auth_client, org_id, tmp_path, monkeypatch):
    project = SimpleNamespace(id=uuid.uuid4(), org_id=uuid.UUID(org_id), output_dir=str(tmp_path), short_id="abc123")

    async def fake_get(project_id, user, db):
        return project
    monkeypatch.setattr("routers.skills.get_project_with_auth", fake_get)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: tmp_path)
    slug = first_slug()
    r = await auth_client.get(f"/api/projects/{project.id}/skills")
    assert r.status_code == 200 and r.json()["in_use"] == []
    r = await auth_client.put(f"/api/projects/{project.id}/skills/library/{slug}", json={"on": True})
    assert r.status_code == 200, r.text
    got = (await auth_client.get(f"/api/projects/{project.id}/skills")).json()
    assert [a["skill"]["slug"] for a in got["in_use"]] == [slug]
    # org-wide skill: turning it off in the app does not touch the org
    other = sorted(s.slug for s in lib.library().values())[-1]
    await auth_client.put(f"/api/orgs/{org_id}/skills/library/{other}/use", json={"on": True})
    got = (await auth_client.get(f"/api/projects/{project.id}/skills")).json()
    assert other in [a["skill"]["slug"] for a in got["in_use"]]
    await auth_client.put(f"/api/projects/{project.id}/skills/library/{other}", json={"on": False})
    got = (await auth_client.get(f"/api/projects/{project.id}/skills")).json()
    assert other not in [a["skill"]["slug"] for a in got["in_use"]]
    assert (await auth_client.put(f"/api/projects/{project.id}/skills/library/nope", json={"on": True})).status_code == 404


# ---- who may do what ---------------------------------------------------------

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from main import app  # noqa: E402


async def _signup(email: str):
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0], "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, (await c.get("/api/auth/me")).json()["id"]


@pytest_asyncio.fixture
async def people(auth_client, org_id):
    from database import async_session
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    member, mid = await _signup("skills-member@example.com")
    async with async_session() as db:
        db.add(OrgMember(org_id=uuid.UUID(org_id), user_id=uuid.UUID(mid), role=OrgMemberRole.member,
                         invite_status=InviteStatus.accepted))
        await db.commit()
    outsider, _ = await _signup("skills-outsider@example.com")
    try:
        yield {"member": member, "outsider": outsider}
    finally:
        await member.aclose()
        await outsider.aclose()


@pytest.mark.asyncio
async def test_member_reads_but_cannot_manage(auth_client, org_id, people, monkeypatch):
    m = people["member"]
    slug = first_slug()
    r = await m.get(f"/api/orgs/{org_id}/skills")
    assert r.status_code == 200 and r.json()["can_manage"] is False
    assert (await m.get(f"/api/orgs/{org_id}/skills/library/{slug}")).status_code == 200
    assert (await m.put(f"/api/orgs/{org_id}/skills/library/{slug}/use", json={"on": True})).status_code == 403
    assert (await m.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})).status_code == 403
    assert (await m.delete(f"/api/orgs/{org_id}/skills/org/whatever")).status_code in (403, 404)


@pytest.mark.asyncio
async def test_outsider_sees_nothing(org_id, people):
    o = people["outsider"]
    slug = first_slug()
    assert (await o.get(f"/api/orgs/{org_id}/skills")).status_code in (403, 404)
    assert (await o.get(f"/api/orgs/{org_id}/skills/library/{slug}")).status_code in (403, 404)
    assert (await o.put(f"/api/orgs/{org_id}/skills/library/{slug}/use", json={"on": True})).status_code in (403, 404)


@pytest.mark.asyncio
async def test_org_skill_of_one_org_is_invisible_to_another(auth_client, org_id, monkeypatch):
    from services import skills as sk

    async def fake_fetch(url, slug="", category="", client=None):
        f = sk.skill_from_text(GOOD, source_url=url, source_ref="a" * 40, license_id="MIT")
        return f if isinstance(f, dict) else vars(f)
    monkeypatch.setattr("services.skill_import.fetch", fake_fetch)
    await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    other = (await auth_client.post("/api/orgs", json={"name": "Other", "slug": "other-org"})).json()["id"]
    rows = (await auth_client.get(f"/api/orgs/{other}/skills")).json()["skills"]
    assert not any(s["source"] == "org" for s in rows)


@pytest.mark.asyncio
async def test_import_twice_does_not_duplicate_or_crash(auth_client, org_id, monkeypatch):
    from services import skills as sk

    async def fake_fetch(url, slug="", category="", client=None):
        f = sk.skill_from_text(GOOD, source_url=url, source_ref="a" * 40, license_id="MIT")
        return f if isinstance(f, dict) else vars(f)
    monkeypatch.setattr("services.skill_import.fetch", fake_fetch)
    a = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    b = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    assert a.status_code in (200, 201) and b.status_code in (200, 201, 409, 422), b.text
    rows = [s for s in (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"] if s["source"] == "org"]
    assert len({s["slug"] for s in rows}) == len(rows) and len(rows) <= 2


@pytest.mark.asyncio
async def test_signed_out_project_routes_refused(client):
    assert (await client.get(f"/api/projects/{uuid.uuid4()}/skills")).status_code in (401, 403)
    assert (await client.put(f"/api/projects/{uuid.uuid4()}/skills/library/x", json={"on": True})).status_code in (401, 403)


# ---- use a skill in some apps, or all -----------------------------------------

def _apps(tmp_path, n=3, built=True):
    out = []
    for i in range(n):
        d = tmp_path / f"app{i}"
        if built:
            (d / ".forge").mkdir(parents=True)
        out.append(SimpleNamespace(id=uuid.uuid4(), name=f"App {i}", short_id=f"a{i}", org_id=None, dir=d))
    return out


@pytest.fixture
def three_apps(tmp_path, monkeypatch):
    apps = _apps(tmp_path)
    async def fake(db, org_id):
        return apps
    monkeypatch.setattr("routers.skills._org_projects", fake)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: p.dir)
    return apps


@pytest.mark.asyncio
async def test_apply_to_some_asks_each_app(auth_client, org_id, three_apps):
    slug = first_slug()
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply",
                               json={"project_ids": [str(three_apps[0].id), str(three_apps[2].id)], "note": "for launch"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["offered"] == 2 and b["switched_on"] == 0
    st = {a["name"]: a["status"] for a in (await auth_client.get(f"/api/orgs/{org_id}/skills/library/{slug}/apps")).json()["apps"]}
    assert st == {"App 0": "offered", "App 1": "off", "App 2": "offered"}
    again = (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply",
                                    json={"project_ids": [str(three_apps[0].id)]})).json()
    assert again["offered"] == 0 and again["skipped"] == 1


@pytest.mark.asyncio
async def test_apply_all_now_switches_on(auth_client, org_id, three_apps):
    slug = first_slug()
    b = (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply", json={"all": True, "mode": "now"})).json()
    assert b["switched_on"] == 3
    st = [a["status"] for a in (await auth_client.get(f"/api/orgs/{org_id}/skills/library/{slug}/apps")).json()["apps"]]
    assert st == ["on", "on", "on"]


@pytest.mark.asyncio
async def test_apply_needs_a_choice_and_skips_full_and_unbuilt(auth_client, org_id, three_apps, tmp_path, monkeypatch):
    slug = first_slug()
    assert (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply", json={})).status_code == 422
    assert (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply",
                                   json={"project_ids": [str(uuid.uuid4())]})).status_code == 404
    from services import skills as sk
    from services import skill_overlap as ov
    others = [s for s in sorted(lib.library().values(), key=lambda s: s.slug) if s.slug != slug]
    full = [s for s in ov.keep_first(others)[0] if ov.compare(s, lib.library()[slug]) is None][: sk.MAX_IN_USE]
    for s in full:
        sk.turn_on(three_apps[1].dir, s)
    import shutil
    shutil.rmtree(three_apps[2].dir)
    b = (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{slug}/apply", json={"all": True, "mode": "now"})).json()
    res = {r["name"]: r["result"] for r in b["results"]}
    assert res == {"App 0": "on", "App 1": "full", "App 2": "error"}


@pytest.mark.asyncio
async def test_member_can_apply_outsider_cannot(auth_client, org_id, three_apps, people):
    slug = first_slug()
    ok = await people["member"].post(f"/api/orgs/{org_id}/skills/library/{slug}/apply", json={"all": True})
    assert ok.status_code == 200
    no = await people["outsider"].post(f"/api/orgs/{org_id}/skills/library/{slug}/apply", json={"all": True})
    assert no.status_code in (403, 404)
    assert (await people["outsider"].get(f"/api/orgs/{org_id}/skills/library/{slug}/apps")).status_code in (403, 404)


@pytest.mark.asyncio
async def test_app_answers_an_offer(auth_client, org_id, tmp_path, monkeypatch):
    from services import skills as sk
    project = SimpleNamespace(id=uuid.uuid4(), org_id=uuid.UUID(org_id), output_dir=str(tmp_path), short_id="x1")
    (tmp_path / ".forge").mkdir()
    async def fake_get(project_id, user, db):
        return project
    monkeypatch.setattr("routers.skills.get_project_with_auth", fake_get)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: tmp_path)
    a, b = sorted(lib.library().values(), key=lambda s: s.slug)[:2]
    sk.offer(tmp_path, a); sk.offer(tmp_path, b)
    got = (await auth_client.get(f"/api/projects/{project.id}/skills")).json()
    assert {o["skill"]["slug"] for o in got["offers"]} == {a.slug, b.slug}
    r = await auth_client.post(f"/api/projects/{project.id}/skills/library/{a.slug}/answer", json={"accept": True})
    assert r.status_code == 200 and [x["skill"]["slug"] for x in r.json()["in_use"]] == [a.slug]
    r = await auth_client.post(f"/api/projects/{project.id}/skills/library/{b.slug}/answer", json={"accept": False})
    assert r.status_code == 200
    got = (await auth_client.get(f"/api/projects/{project.id}/skills")).json()
    assert got["offers"] == [] and [x["skill"]["slug"] for x in got["in_use"]] == [a.slug]
    assert (await auth_client.post(f"/api/projects/{project.id}/skills/library/{a.slug}/answer", json={"accept": True})).status_code == 404


@pytest.mark.asyncio
async def test_an_imported_skill_keeps_the_agents_chosen_for_it_all_the_way_to_the_agent_prompt(
        auth_client, org_id, tmp_path, monkeypatch):
    """Import (model proposes) -> database -> API -> the app's snapshot -> the prompt of that agent only."""
    from sqlalchemy import select

    from database import async_session
    from models.skills import OrgSkill
    from services import skill_classify, skill_import
    from services import skills as sk

    monkeypatch.setattr(skill_classify, "classify",
                        lambda *a, **k: ("frontend", ["ui_engineer", "kit_engineer"], "react work"))

    async def fake_fetch(url, slug="", category="", client=None):
        f = sk.skill_from_text(GOOD, source_url=url, source_ref="a" * 40, license_id="MIT", slug=slug)
        return await skill_import.place(f, chosen_category=category)
    monkeypatch.setattr("services.skill_import.fetch", fake_fetch)
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert body["agents"] == ["ui_engineer", "kit_engineer"] and len(body["applies_to"]) == 2
    listed = (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]
    assert next(s for s in listed if s["slug"] == body["slug"])["agents"] == ["ui_engineer", "kit_engineer"]

    async with async_session() as db:
        row = (await db.execute(select(OrgSkill).where(OrgSkill.slug == body["slug"]))).scalar_one()
        assert row.agents == ["ui_engineer", "kit_engineer"]
        (tmp_path / ".forge").mkdir(exist_ok=True)
        await sk.adopt(tmp_path, row.org_id, db)
    ref = f"org:{body['slug']}"
    sk.turn_on(tmp_path, sk.catalogue(tmp_path)[ref])
    assert "## Skill:" in sk.block_for("ui_engineer", tmp_path)
    assert "## Skill:" in sk.block_for("kit_engineer", tmp_path)
    for other in ("ui_director", "page_design", "data_model", "security", "workflow", "native_engineer"):
        assert sk.block_for(other, tmp_path) == "", other
    assert "## Skill:" in sk.block_for("smith", tmp_path)
