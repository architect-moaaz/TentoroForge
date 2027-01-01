"""Platform roles through the API: an organisation defines its own roles over
the fixed catalogue, gives them to its members, and the real doors — publish
to Production, delete, App settings — refuse with a sentence naming the
missing permission. Owners, admins and members keep exactly what they had.
Every change of a role or of who holds one, and every refused attempt to put
an app live or remove it, is in the audit trail.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from models.org import OrgMemberRole
from services import platform_permissions as P

pytestmark = pytest.mark.asyncio


async def _fresh() -> AsyncClient:
    from main import app
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _person(owner: AsyncClient, org_id: str, email: str, role: str = "member") -> AsyncClient:
    """Somebody with an account, invited into the organisation as `role`."""
    c = await _fresh()
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0], "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    r = await owner.post(f"/api/orgs/{org_id}/invite", json={"email": email, "role": role})
    assert r.status_code == 201 and r.json()["joined"], r.text
    return c


async def _member_id(owner: AsyncClient, org_id: str, email: str) -> str:
    rows = (await owner.get(f"/api/orgs/{org_id}/members")).json()
    return next(m["id"] for m in rows if m["email"] == email)


async def _app(org_id: str, owner_id: str, root, short: str) -> str:
    from database import async_session
    from models.project import Project
    from services.blueprint.service import BlueprintService

    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=f"App {short}", domain="retail")
    svc.doc["roles"] = [{"id": "ROLE-001", "name": "Shopper", "status": "APPROVED"}]
    svc.save()
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=f"App {short}", output_dir=str(root / short)))
        await db.commit()
    return str(pid)


async def _audit(action: str) -> list:
    from database import async_session
    from models.audit import AuditLog
    async with async_session() as db:
        return list((await db.execute(select(AuditLog).where(AuditLog.action == action))).scalars().all())


@pytest_asyncio.fixture
async def shop(auth_client, org_id, tmp_path, monkeypatch):
    """Corner Shop's organisation: the owner (auth_client), an admin, a member,
    and two apps. Publishing is open to the organisation and stops at the host
    choice, deleting stops at the teardown, so a test sees whether the
    permission door let it through."""
    from services.deploy import azure_config
    from services import teardown

    async def _no_host(project, db):
        raise azure_config.AzureMissing()

    removed: list[str] = []

    async def _remove(db, project, report=None):
        removed.append(str(project.id))
        return {"removed": [], "failed": []}

    monkeypatch.setattr(azure_config, "choose", _no_host)
    # Publishing is a feature the super admin opens per organisation; it is open here.
    from services import features

    async def _on(db, org_id, key):
        return None

    monkeypatch.setattr(features, "require_enabled", _on)
    monkeypatch.setattr(teardown, "remove_project", _remove)
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    admin = await _person(auth_client, org_id, "ada@example.com", "admin")
    member = await _person(auth_client, org_id, "max@example.com", "member")
    apps = {"one": await _app(org_id, me, tmp_path, "shopone1"), "two": await _app(org_id, me, tmp_path, "shoptwo2")}
    try:
        yield {"owner": auth_client, "admin": admin, "member": member, "org": org_id, "apps": apps, "removed": removed}
    finally:
        await admin.aclose()
        await member.aclose()


async def _can(c: AsyncClient, org_id: str, project_id: str | None = None) -> set[str]:
    q = f"?project_id={project_id}" if project_id else ""
    r = await c.get(f"/api/orgs/{org_id}/me/permissions{q}")
    assert r.status_code == 200, r.text
    return set(r.json()["actions"])


async def _publish(c: AsyncClient, pid: str, side: str):
    return await c.post(f"/api/projects/{pid}/publish", json={"environment": side})


# --------------------------------------------------------------------------- #

async def test_owner_admin_and_member_keep_exactly_what_they_had(shop):
    org, one = shop["org"], shop["apps"]["one"]
    assert await _can(shop["owner"], org) == set(P.ALL)
    assert await _can(shop["admin"], org) == set(P.ALL)
    assert await _can(shop["member"], org) == set(P.BUILTIN[OrgMemberRole.member])

    # App settings were the admins' and still are.
    assert (await shop["admin"].get(f"/api/projects/{one}/sign-in")).status_code == 200
    r = await shop["member"].get(f"/api/projects/{one}/sign-in")
    assert r.status_code == 403 and "App settings" in r.json()["detail"] and "app.settings" in r.json()["detail"]

    # A member could always publish to either side: the door lets them through to the host choice.
    for side in ("test", "production"):
        r = await _publish(shop["member"], one, side)
        assert r.status_code == 400 and "Azure" in r.json()["detail"], r.text

    # And invite nobody: people were the admins'.
    r = await shop["member"].post(f"/api/orgs/{org}/invite", json={"email": "new@example.com"})
    assert r.status_code == 403 and "org.members" in r.json()["detail"]


async def test_custom_roles_are_created_changed_and_deleted_with_an_audit_line_each(shop):
    owner, org = shop["owner"], shop["org"]
    r = await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "Builder", "description": "Builds and tries apps on Test",
        "actions": ["app.publish_test", "app.view", "app.edit", "app.build"]})
    assert r.status_code == 201, r.text
    role = r.json()
    assert role["actions"] == ["app.view", "app.edit", "app.build", "app.publish_test"] and role["projects"] == []

    listing = (await shop["member"].get(f"/api/orgs/{org}/platform-roles")).json()
    assert [c["name"] for c in listing["custom"]] == ["Builder"]
    assert {b["id"] for b in listing["builtin"]} == {"owner", "admin", "member"}
    assert {c["id"] for c in listing["catalogue"]} >= {"app.publish_production", "org.roles"}
    assert listing["can_manage_roles"] is False

    # Names are the organisation's own: not a built-in one, not twice; ids from the catalogue only.
    assert (await owner.post(f"/api/orgs/{org}/platform-roles", json={"name": "Admin"})).status_code == 400
    assert (await owner.post(f"/api/orgs/{org}/platform-roles", json={"name": "builder"})).status_code == 409
    assert (await owner.post(f"/api/orgs/{org}/platform-roles", json={"name": "X", "actions": ["app.fly"]})).status_code == 400
    # The member manages no roles.
    r = await shop["member"].post(f"/api/orgs/{org}/platform-roles", json={"name": "Mine"})
    assert r.status_code == 403 and "org.roles" in r.json()["detail"]

    r = await owner.put(f"/api/orgs/{org}/platform-roles/{role['id']}",
                        json={"name": "Test builder", "actions": ["app.view", "app.build"]})
    assert r.status_code == 200 and r.json()["name"] == "Test builder" and r.json()["actions"] == ["app.view", "app.build"]

    max_id = await _member_id(owner, org, "max@example.com")
    r = await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": role["id"]})
    assert r.status_code == 200 and r.json()["actions"] == ["app.view", "app.build"], r.text
    assert (await _can(shop["member"], org)) == {"app.view", "app.build"}
    rows = (await owner.get(f"/api/orgs/{org}/members")).json()
    assert next(m for m in rows if m["id"] == max_id)["custom_role_id"] == role["id"]

    # Deleting the role sends its holders back to their built-in role.
    assert (await owner.delete(f"/api/orgs/{org}/platform-roles/{role['id']}")).status_code == 204
    assert (await _can(shop["member"], org)) == set(P.BUILTIN[OrgMemberRole.member])

    created, = await _audit("platform_role.create")
    assert created.changes["name"] == "Builder" and str(created.org_id) == org
    updated, = await _audit("platform_role.update")
    assert updated.changes["before"]["name"] == "Builder" and updated.changes["after"]["actions"] == ["app.build", "app.view"]
    deleted, = await _audit("platform_role.delete")
    assert deleted.changes["members_back_to_builtin"] == [max_id]
    changed, = await _audit("member.role_change")
    assert changed.resource_id == max_id and changed.changes["after"]["custom_role"] == "Test builder"


async def test_publish_to_production_and_delete_are_refused_and_the_refusal_is_audited(shop):
    owner, org, one = shop["owner"], shop["org"], shop["apps"]["one"]
    role = (await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "Builder", "actions": ["app.view", "app.edit", "app.build", "app.publish_test"]})).json()
    max_id = await _member_id(owner, org, "max@example.com")
    assert (await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": role["id"]})).status_code == 200

    r = await _publish(shop["member"], one, "production")
    assert r.status_code == 403 and "Publish to Production" in r.json()["detail"], r.text
    r = await shop["member"].post(f"/api/projects/{one}/publish", json={"promote": True})
    assert r.status_code in (400, 403)  # nothing on Test to promote yet, or refused — never through
    r = await _publish(shop["member"], one, "test")
    assert r.status_code == 400 and "Azure" in r.json()["detail"]

    r = await shop["member"].delete(f"/api/projects/{one}")
    assert r.status_code == 403 and "app.delete" in r.json()["detail"]
    assert shop["removed"] == []

    refused = await _audit("permission.refused")
    assert {(a.resource_id, a.changes["permission"]) for a in refused} >= {
        (one, "app.publish_production"), (one, "app.delete")}
    assert all(str(a.org_id) == org for a in refused)

    # Back to the built-in role: the member may delete, as members always could.
    assert (await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": None})).status_code == 200
    assert (await shop["member"].delete(f"/api/projects/{one}")).status_code == 204
    assert shop["removed"] == [one]


async def test_app_settings_follow_the_role_both_ways(shop):
    owner, org, one = shop["owner"], shop["org"], shop["apps"]["one"]
    settings_role = (await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "App configurer", "actions": ["app.view", "app.settings"]})).json()
    max_id = await _member_id(owner, org, "max@example.com")
    assert (await shop["member"].get(f"/api/projects/{one}/sign-in")).status_code == 403
    await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": settings_role["id"]})
    assert (await shop["member"].get(f"/api/projects/{one}/sign-in")).status_code == 200

    # An admin given a role without App settings loses them.
    no_settings = (await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "Reviewer", "actions": ["app.view"]})).json()
    ada_id = await _member_id(owner, org, "ada@example.com")
    await owner.put(f"/api/orgs/{org}/members/{ada_id}/role", json={"custom_role_id": no_settings["id"]})
    r = await shop["admin"].get(f"/api/projects/{one}/sign-in")
    assert r.status_code == 403 and "app.settings" in r.json()["detail"]


async def test_a_role_limited_to_one_app_holds_nothing_on_another(shop):
    owner, org, apps = shop["owner"], shop["org"], shop["apps"]
    role = (await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "Shop one team", "actions": ["app.view", "app.publish_test", "data.studio"],
        "projects": [apps["one"]]})).json()
    assert role["projects"] == [apps["one"]]
    bad = await owner.post(f"/api/orgs/{org}/platform-roles", json={"name": "Elsewhere", "projects": [str(uuid.uuid4())]})
    assert bad.status_code == 400
    max_id = await _member_id(owner, org, "max@example.com")
    await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": role["id"]})

    assert await _can(shop["member"], org, apps["one"]) == {"app.view", "app.publish_test", "data.studio"}
    assert await _can(shop["member"], org, apps["two"]) == {"data.studio"}
    assert (await _publish(shop["member"], apps["one"], "test")).status_code == 400
    r = await _publish(shop["member"], apps["two"], "test")
    assert r.status_code == 403 and "Publish to Test" in r.json()["detail"]


async def test_nobody_gives_more_than_they_hold_and_an_organisation_keeps_an_owner(shop):
    owner, org = shop["owner"], shop["org"]
    people = (await owner.post(f"/api/orgs/{org}/platform-roles", json={
        "name": "People lead", "actions": ["app.view", "org.members", "org.roles"]})).json()
    ada_id = await _member_id(owner, org, "ada@example.com")
    max_id = await _member_id(owner, org, "max@example.com")
    await owner.put(f"/api/orgs/{org}/members/{ada_id}/role", json={"custom_role_id": people["id"]})
    ada = shop["admin"]

    # A role with more than Ada holds, and making somebody an admin, are refused.
    r = await ada.post(f"/api/orgs/{org}/platform-roles", json={"name": "Deleter", "actions": ["app.delete"]})
    assert r.status_code == 403 and "Delete apps" in r.json()["detail"]
    r = await ada.put(f"/api/orgs/{org}/members/{max_id}/role", json={"role": "admin"})
    assert r.status_code == 403
    r = await ada.post(f"/api/orgs/{org}/invite", json={"email": "new@example.com", "role": "admin"})
    assert r.status_code == 403
    # Max holds more than Ada (a member's built-in set), so Ada cannot change him either.
    r = await ada.put(f"/api/orgs/{org}/members/{max_id}/role", json={"custom_role_id": people["id"]})
    assert r.status_code == 403
    # Within what she holds she may: a role of her own size.
    assert (await ada.post(f"/api/orgs/{org}/platform-roles", json={"name": "Viewer", "actions": ["app.view"]})).status_code == 201

    # Only an owner changes an owner, and the last owner stays one.
    me_id = await _member_id(owner, org, "test@example.com")
    r = await ada.put(f"/api/orgs/{org}/members/{me_id}/role", json={"role": "member"})
    assert r.status_code == 403 and "owner" in r.json()["detail"]
    r = await owner.put(f"/api/orgs/{org}/members/{me_id}/role", json={"role": "admin"})
    assert r.status_code == 400 and "at least one owner" in r.json()["detail"]
    r = await owner.put(f"/api/orgs/{org}/members/{me_id}/role", json={"custom_role_id": people["id"]})
    assert r.status_code == 400  # an owner always holds everything
    # The owner may make an admin of Max, and it is written down.
    r = await owner.put(f"/api/orgs/{org}/members/{max_id}/role", json={"role": "admin"})
    assert r.status_code == 200 and (await _can(shop["member"], org)) == set(P.ALL)
    assert any(a.resource_id == max_id and a.changes["after"]["role"] == "admin" for a in await _audit("member.role_change"))


async def test_the_super_admin_is_never_refused_by_a_role(shop, super_admin_client, monkeypatch):
    owner, org = shop["owner"], shop["org"]
    r = await owner.post(f"/api/orgs/{org}/invite", json={"email": "admin@tentoro.ai", "role": "member"})
    assert r.status_code == 201 and r.json()["joined"], r.text
    viewer = (await owner.post(f"/api/orgs/{org}/platform-roles", json={"name": "Viewer", "actions": ["app.view"]})).json()
    sid = await _member_id(owner, org, "admin@tentoro.ai")
    await owner.put(f"/api/orgs/{org}/members/{sid}/role", json={"custom_role_id": viewer["id"]})
    got = (await super_admin_client.get(f"/api/orgs/{org}/me/permissions")).json()
    assert set(got["actions"]) == set(P.ALL) and got["super_admin"] is True


async def test_an_outsider_learns_nothing(shop):
    async with await _fresh() as stranger:
        r = await stranger.post("/api/auth/signup", json={"email": "eve@example.com", "name": "Eve", "password": "Testpass123"})
        stranger.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        org = shop["org"]
        assert (await stranger.get(f"/api/orgs/{org}/me/permissions")).status_code == 403
        assert (await stranger.get(f"/api/orgs/{org}/me/permissions?project_id={uuid.uuid4()}")).status_code == 403
        assert (await stranger.get(f"/api/orgs/{org}/platform-roles")).status_code == 403
