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
    slugs = sorted(s.slug for s in lib.library().values())
    for s in slugs[:12]:
        assert (await auth_client.put(f"/api/orgs/{org_id}/skills/library/{s}/use", json={"on": True})).status_code == 200
    r = await auth_client.put(f"/api/orgs/{org_id}/skills/library/{slugs[12]}/use", json={"on": True})
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_import_from_github_and_delete(auth_client, org_id, monkeypatch):
    from services import skills as sk

    async def fake_fetch(url, slug="", client=None):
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

    async def boom(url, slug="", client=None):
        raise sk.SkillError("That repository was not found, or it is private.")
    monkeypatch.setattr("services.skill_import.fetch", boom)
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://github.com/a/b"})
    assert r.status_code == 422 and "private" in r.text
    r = await auth_client.post(f"/api/orgs/{org_id}/skills/import", json={"url": "https://evil.com/a/b"})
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
