"""Each tab of an organisation: an admin can make, change and remove what it
lists; a wrong entry is said in words; another organisation's rows are not here."""
import uuid

import pytest

pytestmark = pytest.mark.asyncio


async def _post(c, url, body, code=201):
    r = await c.post(url, json=body)
    assert r.status_code == code, (url, r.status_code, r.text)
    return r.json()


async def _person(c, base, n, **more):
    return await _post(c, f"{base}/people", {"email": f"p{n}@acme.com", "first_name": f"P{n}", "last_name": "Test", **more})


async def test_a_person_with_their_id_and_roles(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    roles = {r["name"]: r["id"] for r in (await auth_client.get(f"{base}/roles")).json()}
    p = await _person(auth_client, base, 1, employee_id=" EMP-1 ", role_ids=[roles["Manager"]])
    assert p["employee_id"] == "EMP-1" and p["role_ids"] == [roles["Manager"]]
    listed = (await auth_client.get(f"{base}/people?search=emp-1")).json()
    assert [x["id"] for x in listed] == [p["id"]] and listed[0]["role_ids"] == [roles["Manager"]]
    r = await auth_client.put(f"{base}/people/{p['id']}", json={"role_ids": [], "employee_id": "", "is_active": False})
    assert (r.json()["role_ids"], r.json()["employee_id"], r.json()["is_active"]) == ([], None, False)
    # Two people without an ID are fine.
    await _person(auth_client, base, 2)


async def test_an_email_or_id_already_there_is_said(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    a = await _person(auth_client, base, 1, employee_id="E1")
    b = await _person(auth_client, base, 2, employee_id="E2")
    r = await auth_client.post(f"{base}/people", json={"email": "P1@ACME.com", "first_name": "X", "last_name": "Y"})
    assert r.status_code == 409 and "p1@acme.com" in r.text
    r = await auth_client.put(f"{base}/people/{b['id']}", json={"employee_id": "e1"})
    assert r.status_code == 409
    # Saving your own unchanged is not a clash.
    assert (await auth_client.put(f"{base}/people/{a['id']}", json={"email": "p1@acme.com", "employee_id": "E1"})).status_code == 200


async def test_blank_names_are_refused(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    for tab in ("departments", "teams", "roles", "groups"):
        assert (await auth_client.post(f"{base}/{tab}", json={"name": "   "})).status_code == 422, tab
    assert (await auth_client.post(f"{base}/people", json={"email": "a@b.com", "first_name": " ", "last_name": "x"})).status_code == 422


@pytest.mark.parametrize("tab", ["departments", "teams", "roles", "groups"])
async def test_make_rename_and_remove(auth_client, org_id, tab):
    base = f"/api/orgs/{org_id}/{tab}"
    a = await _post(auth_client, base, {"name": " Alpha "})
    assert a["name"] == "Alpha"
    b = await _post(auth_client, base, {"name": "Beta"})
    assert (await auth_client.post(base, json={"name": "ALPHA"})).status_code == 409
    assert (await auth_client.put(f"{base}/{b['id']}", json={"name": "alpha"})).status_code == 409
    r = await auth_client.put(f"{base}/{b['id']}", json={"name": "Gamma", "description": "third"})
    assert r.status_code == 200 and (r.json()["name"], r.json()["description"]) == ("Gamma", "third")
    assert (await auth_client.delete(f"{base}/{b['id']}")).status_code == 204
    assert "Gamma" not in {x["name"] for x in (await auth_client.get(base)).json()}


async def test_nobody_is_under_themselves(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    top = await _post(auth_client, f"{base}/departments", {"name": "Top"})
    low = await _post(auth_client, f"{base}/departments", {"name": "Low", "parent_id": top["id"]})
    for up in (top["id"], low["id"]):
        assert (await auth_client.put(f"{base}/departments/{top['id']}", json={"parent_id": up})).status_code == 422
    a = await _person(auth_client, base, 1)
    b = await _person(auth_client, base, 2, manager_id=a["id"])
    for up in (a["id"], b["id"]):
        assert (await auth_client.put(f"{base}/people/{a['id']}", json={"manager_id": up})).status_code == 422


async def test_group_members(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    g = await _post(auth_client, f"{base}/groups", {"name": "Safety"})
    p = await _person(auth_client, base, 1)
    for _ in range(2):
        await _post(auth_client, f"{base}/groups/{g['id']}/members", {"person_id": p["id"]})
    rows = (await auth_client.get(f"{base}/groups/{g['id']}/members")).json()
    assert [(r["person_id"], r["email"]) for r in rows] == [(p["id"], "p1@acme.com")]
    assert (await auth_client.delete(f"{base}/groups/{g['id']}/members/{rows[0]['id']}")).status_code == 204
    assert (await auth_client.get(f"{base}/groups/{g['id']}/members")).json() == []


async def test_nothing_of_another_organisation_can_be_named(auth_client, org_id):
    other = (await _post(auth_client, "/api/orgs", {"name": "Other", "slug": "other"}))["id"]
    theirs = f"/api/orgs/{other}"
    d = (await _post(auth_client, f"{theirs}/departments", {"name": "D"}))["id"]
    p = (await _person(auth_client, theirs, 9))["id"]
    t = (await _post(auth_client, f"{theirs}/teams", {"name": "T"}))["id"]
    role = (await _post(auth_client, f"{theirs}/roles", {"name": "R"}))["id"]
    g = (await _post(auth_client, f"{theirs}/groups", {"name": "G"}))["id"]
    base = f"/api/orgs/{org_id}"
    mine = (await _person(auth_client, base, 1))["id"]
    group = (await _post(auth_client, f"{base}/groups", {"name": "Mine"}))["id"]
    for body in ({"department_id": d}, {"manager_id": p}, {"team_id": t}, {"team_ids": [t]}, {"role_ids": [role]}):
        assert (await auth_client.put(f"{base}/people/{mine}", json=body)).status_code in (404, 422), body
    for url, body in ((f"{base}/departments", {"name": "x", "parent_id": d}), (f"{base}/departments", {"name": "x", "head_person_id": p}),
                      (f"{base}/teams", {"name": "x", "department_id": d}), (f"{base}/teams", {"name": "x", "lead_person_id": p}),
                      (f"{base}/groups/{group}/members", {"person_id": p})):
        assert (await auth_client.post(url, json=body)).status_code == 404, (url, body)
    assert (await auth_client.delete(f"{base}/groups/{g}")).status_code == 404
    assert (await auth_client.get(f"{base}/groups/{g}/members")).status_code == 404
    assert (await auth_client.get(f"{base}/groups/{uuid.uuid4()}/members")).status_code == 404
