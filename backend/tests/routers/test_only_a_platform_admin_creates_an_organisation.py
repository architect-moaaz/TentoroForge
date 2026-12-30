"""Only the platform admin opens an organisation; everyone else is added to one."""
import pytest

pytestmark = pytest.mark.real_org_gate


@pytest.mark.asyncio
async def test_an_ordinary_person_cannot_create_an_organisation(auth_client):
    resp = await auth_client.post("/api/orgs", json={"name": "Mine", "slug": "mine"})
    assert resp.status_code == 403
    listed = await auth_client.get("/api/orgs")
    assert listed.json() == []


@pytest.mark.asyncio
async def test_the_platform_admin_creates_one_and_owns_it(super_admin_client):
    resp = await super_admin_client.post("/api/orgs", json={"name": "Acme", "slug": "acme"})
    assert resp.status_code == 201
    org_id = resp.json()["id"]
    roles = await super_admin_client.get(f"/api/orgs/{org_id}/roles")
    assert {r["name"] for r in roles.json()} >= {"Admin", "Manager", "Member"}


@pytest.mark.asyncio
async def test_an_unsigned_caller_cannot_create_one(client):
    resp = await client.post("/api/orgs", json={"name": "X", "slug": "x"})
    assert resp.status_code in (401, 403)
