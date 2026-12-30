"""An app opens for the department it is for; everybody else sees it, and asks.

HR Portal is HR's: somebody in Finance sees it in the list, cannot open it on
any door, asks, and is let in when an admin says so.
"""
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from services.app_reporting import KEY_HEADER, report_key

pytestmark = pytest.mark.asyncio


class World:
    """An organisation with HR (and Recruitment under it) and Finance, three
    apps, and a member in each department."""

    def __init__(self, admin, org):
        self.admin, self.org, self.people, self.apps, self.depts, self.entries = admin, org, {}, {}, {}, {}
        self.base = f"/api/orgs/{org}"

    async def dept(self, name, parent=None):
        r = await self.admin.post(f"{self.base}/departments", json={"name": name, "parent_id": parent})
        assert r.status_code == 201, r.text
        self.depts[name] = r.json()["id"]

    async def app(self, name, by=None, **more):
        r = await (by or self.admin).post(f"{self.base}/projects", json={"name": name, **more})
        assert r.status_code == 201, r.text
        self.apps[name] = r.json()["id"]
        return r.json()["id"]

    async def person(self, who, dept=None, member=True):
        email = f"{who}@acme.com"
        r = await self.admin.post(f"{self.base}/people", json={
            "email": email, "first_name": who.title(), "last_name": "Test", "department_id": self.depts.get(dept)})
        assert r.status_code == 201, r.text
        self.entries[who] = r.json()["id"]
        if member:
            self.people[who] = await self.login(who)
        return self.people.get(who)

    async def login(self, who, role="member"):
        from main import app
        from database import async_session
        from models.auth import PlatformUser
        from models.org import InviteStatus, OrgMember, OrgMemberRole
        from sqlalchemy import select

        c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        r = await c.post("/api/auth/signup", json={"email": f"{who}@acme.com", "name": who.title(), "password": "Testpass123"})
        assert r.status_code == 201, r.text
        c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        async with async_session() as db:
            u = (await db.execute(select(PlatformUser).where(PlatformUser.email == f"{who}@acme.com"))).scalar_one()
            db.add(OrgMember(org_id=uuid.UUID(self.org), user_id=u.id, role=OrgMemberRole(role), invite_status=InviteStatus.accepted))
            await db.commit()
        self.people[who] = c
        return c

    async def listed(self, who, name):
        rows = (await self.people[who].get(f"{self.base}/projects")).json()
        return next(p for p in rows if p["name"] == name)

    async def opens(self, who, name):
        return (await self.people[who].get(f"/api/projects/{self.apps[name]}")).status_code

    async def ask(self, who, name, note=""):
        shown = await self.listed(who, name)
        return await self.people[who].post(f"{self.base}/app-access/requests", json={"app": shown["id"], "note": note})

    async def pending(self):
        return (await self.admin.get(f"{self.base}/app-access/requests?status=pending")).json()

    async def rule(self, name, **body):
        return await self.admin.put(f"{self.base}/app-access/apps/{self.apps[name]}", json=body)


@pytest_asyncio.fixture
async def world(auth_client, org_id):
    w = World(auth_client, org_id)
    await w.dept("Human Resources")
    await w.dept("Recruitment", w.depts["Human Resources"])
    await w.dept("Finance")
    await w.app("HR Portal")
    await w.app("Finance Tracker")
    await w.app("Lunch Menu")
    await w.person("hana", "Human Resources")
    await w.person("rita", "Recruitment")
    await w.person("finn", "Finance")
    yield w
    for c in w.people.values():
        await c.aclose()


async def test_an_app_opens_for_its_own_department_and_no_other(world):
    assert await world.opens("hana", "HR Portal") == 200
    assert await world.opens("rita", "HR Portal") == 200          # Recruitment is under HR
    assert await world.opens("finn", "HR Portal") == 403
    assert await world.opens("finn", "Finance Tracker") == 200
    assert await world.opens("hana", "Finance Tracker") == 403
    for who in ("hana", "rita", "finn"):
        assert await world.opens(who, "Lunch Menu") == 200        # nobody's in particular


async def test_a_closed_app_is_seen_without_anything_that_would_open_it(world):
    row = await world.listed("finn", "HR Portal")
    assert row["access"]["can_open"] is False and row["access"]["reason"] == "other_department"
    assert row["id"] != world.apps["HR Portal"]
    assert not row["short_id"] and row["preview_port"] is None and row["db_port"] is None
    assert world.apps["HR Portal"] not in (await world.people["finn"].get(f"{world.base}/projects")).text
    refused = await world.people["finn"].get(f"/api/projects/{world.apps['HR Portal']}")
    body = refused.json()
    assert "APP_ACCESS_REQUIRED" in refused.text and row["id"] in refused.text, body


async def test_no_door_of_a_closed_app_opens(world):
    pid, finn = world.apps["HR Portal"], world.people["finn"]
    for method, path in (("GET", ""), ("PUT", ""), ("DELETE", ""), ("POST", "/copy"), ("GET", "/files"),
                         ("GET", "/access-policies"), ("GET", "/monitoring/costs"), ("GET", "/versions")):
        r = await finn.request(method, f"/api/projects/{pid}{path}", json={"name": "x"} if method == "PUT" else None)
        assert r.status_code == 403, (method, path, r.status_code, r.text[:200])


async def test_the_portal_lists_it_shut_and_counts_only_what_opens(world):
    finn = world.people["finn"]
    apps = {a["name"]: a for a in (await finn.get(f"{world.base}/portal/apps")).json()["apps"]}
    assert apps["HR Portal"]["can_open"] is False and apps["HR Portal"]["id"] != world.apps["HR Portal"]
    assert apps["Finance Tracker"]["can_open"] is True
    for page in ("dashboard", "tasks", "activity", "stats"):
        r = await finn.get(f"{world.base}/portal/{page}")
        assert r.status_code == 200 and world.apps["HR Portal"] not in r.text, page


async def test_asking_reaches_the_admin_once_and_approving_opens_it(world):
    asked = await world.ask("finn", "HR Portal", "for the audit")
    assert asked.status_code == 201 and asked.json()["status"] == "pending"
    assert asked.json()["project_id"] is None                       # still not told the id
    assert (await world.ask("finn", "HR Portal")).status_code == 201
    waiting = await world.pending()
    assert len(waiting) == 1
    assert (waiting[0]["email"], waiting[0]["department"], waiting[0]["note"]) == ("finn@acme.com", "Finance", "for the audit")
    assert (await world.admin.get(f"{world.base}/my-place")).json() == {"role": "owner", "is_admin": True, "waiting": 1}
    bells = (await world.admin.get("/api/notifications")).json()
    bells = bells if isinstance(bells, list) else bells["notifications"]
    assert sum("asks to open HR Portal" in b["title"] for b in bells) == 1

    r = await world.admin.post(f"{world.base}/app-access/requests/{waiting[0]['id']}/approve", json={})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert await world.opens("finn", "HR Portal") == 200
    assert (await world.listed("finn", "HR Portal"))["id"] == world.apps["HR Portal"]
    # Two admins at once: the second is told.
    assert (await world.admin.post(f"{world.base}/app-access/requests/{waiting[0]['id']}/reject", json={})).status_code == 409

    assert (await world.admin.post(f"{world.base}/app-access/requests/{waiting[0]['id']}/revoke", json={})).status_code == 200
    assert await world.opens("finn", "HR Portal") == 403


async def test_a_request_turned_down_waits_before_it_is_asked_again(world):
    await world.ask("finn", "HR Portal")
    rid = (await world.pending())[0]["id"]
    assert (await world.admin.post(f"{world.base}/app-access/requests/{rid}/reject", json={"note": "not yours"})).status_code == 200
    assert (await world.listed("finn", "HR Portal"))["access"]["request"] == "rejected"
    assert (await world.ask("finn", "HR Portal")).status_code == 429
    assert await world.pending() == []
    mine = (await world.people["finn"].get(f"{world.base}/app-access/requests/mine")).json()
    assert mine[0]["decision_note"] == "not yours"


async def test_a_member_decides_nothing(world):
    finn = world.people["finn"]
    await world.ask("finn", "HR Portal")
    rid = (await world.pending())[0]["id"]
    pid = world.apps["Finance Tracker"]
    for method, path, body in (
        ("GET", "/app-access/apps", None), ("GET", "/app-access/requests", None),
        ("POST", f"/app-access/requests/{rid}/approve", {}), ("POST", f"/app-access/requests/{rid}/reject", {}),
        ("PUT", f"/app-access/apps/{world.apps['HR Portal']}", {"mode": "everyone"}),
        ("POST", "/app-access/grants", {"project_id": world.apps["HR Portal"], "email": "finn@acme.com"}),
    ):
        assert (await finn.request(method, world.base + path, json=body)).status_code == 403, path
    r = await finn.post(f"/api/projects/{pid}/access-policies", json={
        "target_type": "person", "target_id": world.entries["finn"], "access_level": "user"})
    assert r.status_code == 403
    assert (await finn.get(f"{world.base}/my-place")).json() == {"role": "member", "is_admin": False, "waiting": 0}


async def test_an_admin_chooses_who_an_app_is_for(world):
    r = await world.rule("HR Portal", mode="restricted", department_ids=[world.depts["Finance"]])
    assert r.status_code == 200 and [d["name"] for d in r.json()["departments"]] == ["Finance"]
    assert await world.opens("finn", "HR Portal") == 200 and await world.opens("hana", "HR Portal") == 403
    assert (await world.rule("HR Portal", mode="everyone")).status_code == 200
    assert await world.opens("hana", "HR Portal") == 200
    assert (await world.rule("HR Portal", mode="auto")).status_code == 200
    assert await world.opens("finn", "HR Portal") == 403 and await world.opens("hana", "HR Portal") == 200
    assert (await world.rule("HR Portal", mode="restricted", department_ids=[str(uuid.uuid4())])).status_code == 404
    assert (await world.rule("HR Portal", mode="nonsense")).status_code == 422
    # Nobody chosen: nobody but the admins.
    assert (await world.rule("Lunch Menu", mode="restricted")).status_code == 200
    assert await world.opens("finn", "Lunch Menu") == 403


async def test_groups_and_roles_open_an_app(world):
    g = (await world.admin.post(f"{world.base}/groups", json={"name": "Auditors"})).json()["id"]
    await world.rule("HR Portal", mode="restricted", group_ids=[g])
    assert await world.opens("finn", "HR Portal") == 403
    await world.admin.post(f"{world.base}/groups/{g}/members", json={"person_id": world.entries["finn"]})
    assert await world.opens("finn", "HR Portal") == 200
    role = (await world.admin.post(f"{world.base}/roles", json={"name": "Payroll"})).json()["id"]
    await world.rule("HR Portal", mode="restricted", role_ids=[role])
    assert await world.opens("finn", "HR Portal") == 403
    await world.admin.put(f"{world.base}/people/{world.entries['finn']}", json={"role_ids": [role]})
    assert await world.opens("finn", "HR Portal") == 200


async def test_the_rules_say_how_each_app_was_decided(world):
    apps = {a["name"]: a for a in (await world.admin.get(f"{world.base}/app-access/apps")).json()["apps"]}
    assert apps["HR Portal"]["mode"] == "auto" and [d["name"] for d in apps["HR Portal"]["departments"]] == ["Human Resources"]
    assert apps["HR Portal"]["because"] and not apps["HR Portal"]["open_to_all"]
    assert apps["Lunch Menu"]["open_to_all"] and not apps["Lunch Menu"]["no_match"]


async def test_a_new_name_or_a_copy_does_not_open_the_door(world):
    hana, pid = world.people["hana"], world.apps["HR Portal"]
    assert (await hana.put(f"/api/projects/{pid}", json={"name": "Portal"})).status_code == 200
    assert await world.opens("hana", "HR Portal") == 200 and await world.opens("finn", "HR Portal") == 403
    copy = (await world.admin.post(f"/api/projects/{pid}/copy")).json()["id"]
    assert (await world.people["finn"].get(f"/api/projects/{copy}")).status_code == 403


async def test_somebody_inactive_opens_nothing_and_an_admin_everything(world):
    await world.admin.put(f"{world.base}/people/{world.entries['hana']}", json={"is_active": False})
    assert await world.opens("hana", "HR Portal") == 403 and await world.opens("hana", "Lunch Menu") == 403
    assert (await world.ask("hana", "HR Portal")).status_code == 403
    boss = await world.login("boss", role="admin")
    assert (await boss.get(f"/api/projects/{world.apps['HR Portal']}")).status_code == 200


async def test_whoever_made_an_app_opens_it_and_everybody_does_with_no_departments(world):
    mine = await world.app("Payroll", by=world.people["finn"])
    assert (await world.people["finn"].get(f"/api/projects/{mine}")).status_code == 200
    made = await world.app("HR Onboarding", by=world.people["finn"])
    assert (await world.people["finn"].get(f"/api/projects/{made}")).status_code == 200
    for d in ("Recruitment", "Human Resources", "Finance"):
        assert (await world.admin.delete(f"{world.base}/departments/{world.depts[d]}")).status_code == 204
    assert await world.opens("finn", "HR Portal") == 200


async def test_deleting_the_one_chosen_department_leaves_it_closed(world):
    await world.rule("Lunch Menu", mode="restricted", department_ids=[world.depts["Finance"]])
    assert (await world.admin.delete(f"{world.base}/departments/{world.depts['Finance']}")).status_code == 204
    assert await world.opens("hana", "Lunch Menu") == 403


async def test_another_organisation_cannot_ask_or_answer(world):
    other = (await world.admin.post("/api/orgs", json={"name": "Other", "slug": "other"})).json()["id"]
    await world.ask("finn", "HR Portal")
    rid = (await world.pending())[0]["id"]
    assert (await world.admin.post(f"/api/orgs/{other}/app-access/requests/{rid}/approve", json={})).status_code == 404
    assert (await world.admin.put(f"/api/orgs/{other}/app-access/apps/{world.apps['HR Portal']}", json={"mode": "everyone"})).status_code == 404
    assert (await world.people["finn"].post(f"/api/orgs/{other}/app-access/requests", json={"app": world.apps["HR Portal"]})).status_code in (403, 404)


# ── The published app ──────────────────────────────────────────────────────

async def _check(world, app_name, email, proved=True, key=None, path="check", **more):
    pid = world.apps[app_name]
    return await world.admin.post(f"/api/projects/{pid}/app-access/{path}", json={"email": email, "proved": proved, **more},
                                  headers={KEY_HEADER: key if key is not None else report_key(pid)})


async def test_the_live_app_lets_in_its_department_and_sends_the_rest_to_ask(world):
    assert (await _check(world, "HR Portal", "Hana@Acme.com")).json() == {"allowed": True, "state": "ok", "restricted": True}
    assert (await _check(world, "HR Portal", "finn@acme.com")).json() == {"allowed": False, "state": "ask", "restricted": True}
    assert (await _check(world, "HR Portal", "nobody@else.com")).json()["allowed"] is False
    # Signing up as hana@ does not make somebody Hana.
    assert (await _check(world, "HR Portal", "hana@acme.com", proved=False)).json()["state"] == "prove_email"
    assert (await _check(world, "Lunch Menu", "nobody@else.com", proved=False)).json()["allowed"] is True


async def test_a_request_made_in_the_live_app_is_answered_in_forge(world):
    r = await _check(world, "HR Portal", "finn@acme.com", path="requests", name="Finn", note="audit")
    assert r.status_code == 202 and r.json() == {"state": "pending"}
    assert (await _check(world, "HR Portal", "finn@acme.com")).json()["state"] == "pending"
    row = (await world.pending())[0]
    assert row["source"] == "app" and row["email_proved"] is True and row["known"] is True
    await world.admin.post(f"{world.base}/app-access/requests/{row['id']}/approve", json={})
    assert (await _check(world, "HR Portal", "finn@acme.com")).json()["allowed"] is True
    await world.admin.post(f"{world.base}/app-access/requests/{row['id']}/revoke", json={})
    assert (await _check(world, "HR Portal", "finn@acme.com")).json()["allowed"] is False


async def test_an_approval_given_in_forge_is_not_undone_by_a_stranger_in_the_app(world):
    await world.admin.post(f"{world.base}/app-access/grants", json={"project_id": world.apps["HR Portal"], "email": "Finn@acme.com"})
    assert (await _check(world, "HR Portal", "finn@acme.com", proved=False)).json()["state"] == "prove_email"
    assert (await _check(world, "HR Portal", "finn@acme.com", proved=False, path="requests")).json() == {"state": "prove_email"}
    assert (await _check(world, "HR Portal", "finn@acme.com")).json()["allowed"] is True


async def test_only_the_app_itself_may_ask(world):
    for key in ("", "wrong", report_key(world.apps["Lunch Menu"])):
        for path in ("check", "requests"):
            assert (await _check(world, "HR Portal", "finn@acme.com", key=key, path=path)).status_code == 403


async def test_a_published_app_is_told_how_it_stands(world, monkeypatch):
    from database import async_session
    from services import app_access as aa

    async def env(name):
        async with async_session() as db:
            return await aa.publish_env(db, uuid.UUID(world.apps[name]))
    monkeypatch.delenv("FORGE_PUBLIC_URL", raising=False)
    assert await env("HR Portal") == {}
    monkeypatch.setenv("FORGE_PUBLIC_URL", "https://forge.example.com")
    assert await env("HR Portal") == {"FORGE_APP_ACCESS": "restricted"}
    assert await env("Lunch Menu") == {"FORGE_APP_ACCESS": "open"}
