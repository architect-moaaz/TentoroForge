"""The Learning view is the super admin's alone; an organisation's admins choose
whether their apps help Forge learn beyond the organisation."""
import pytest

from services.learning import events


@pytest.mark.asyncio
async def test_a_person_is_refused_and_the_admin_reads_the_overview(auth_client, super_admin_client):
    assert (await auth_client.get("/api/admin/learning/overview")).status_code == 403
    events.record("build.repair", app="nope", component="pages", node="page_code", outcome="repaired")
    events.record("build.node", app="nope", component="pages", node="page_code", outcome="ok")
    r = await super_admin_client.get("/api/admin/learning/overview?days=30")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stream"]["events"] == 2 and body["stream"]["waiting"] == 0
    [pages] = body["components"]
    assert pages["component"] == "pages" and pages["repairs"] == 1 and pages["repairs_per_step"] == 1.0
    assert [m["key"] for m in body["measures"]["measures"]][0] == "iterations_to_yes"
    feed = (await super_admin_client.get("/api/admin/learning/events?kind=build.repair")).json()["events"]
    assert len(feed) == 1 and feed[0]["node"] == "page_code"


@pytest.mark.asyncio
async def test_an_org_contributes_until_its_admin_turns_it_off(auth_client, org_id):
    r = await auth_client.get(f"/api/orgs/{org_id}/learning")
    assert r.status_code == 200 and r.json()["contributes"] is True
    r = await auth_client.put(f"/api/orgs/{org_id}/learning", json={"contributes": False})
    assert r.status_code == 200 and r.json()["contributes"] is False
    assert (await auth_client.get(f"/api/orgs/{org_id}/learning")).json()["contributes"] is False


@pytest.mark.asyncio
async def test_the_admin_counts_patterns_and_marks_one_not_a_fault(super_admin_client):
    from services.learning import signatures

    for app in ("a1", "a2", "a3"):
        events.record("build.repair", app=app, component="pages", node="page_code", outcome="repaired",
                      signature=signatures.for_build("page_code", "repair", "reads a field the model lacks"),
                      payload={"reason": "reads a field the model lacks"})
    counted = (await super_admin_client.post("/api/admin/learning/patterns/rebuild", json={})).json()
    assert counted == {"patterns": 1, "candidates": 1}
    listed = (await super_admin_client.get("/api/admin/learning/patterns?component=pages")).json()
    [p] = listed["patterns"]
    assert p["apps"] == 3 and p["status"] == "candidate"
    detail = (await super_admin_client.get(f"/api/admin/learning/patterns/{p['id']}")).json()
    assert len(detail["events"]) == 3
    marked = (await super_admin_client.post(f"/api/admin/learning/patterns/{p['id']}/status",
                                            json={"status": "not_a_fault"})).json()
    assert marked["status"] == "not_a_fault"
    overview = (await super_admin_client.get("/api/admin/learning/overview")).json()
    assert overview["patterns"]["by_status"] == {"not_a_fault": 1}
    assert overview["components"][0]["recurring"] == 0


@pytest.mark.asyncio
async def test_the_admin_runs_the_pass_and_reads_lessons_reviews_and_releases(auth_client, super_admin_client):
    import uuid

    from services.learning import signatures

    for app in ("a1", "a2", "a3"):
        events.record("build.repair", app=app, org_id=uuid.uuid4(), component="pages", node="page_contracts:P-1",
                      outcome="repaired",
                      signature=signatures.for_finding("page_contracts", "Navigation↔Page", "page is not reachable"),
                      payload={"check": "Navigation↔Page", "shape": "is not reachable", "reason": "x"})
    for path in ("/lessons", "/reviewer", "/releases", "/recent", "/smith", "/requirements"):
        assert (await auth_client.get(f"/api/admin/learning{path}")).status_code == 403, path
    out = (await super_admin_client.post("/api/admin/learning/propose", json={"use_model": False})).json()
    [done] = out["lessons"]
    assert done["status"] == "in_force"
    lessons = (await super_admin_client.get("/api/admin/learning/lessons")).json()
    assert lessons["by_status"] == {"in_force": 1}
    detail = (await super_admin_client.get(f"/api/admin/learning/lessons/{done['lesson']}")).json()
    assert detail["reviews"][0]["decision"] == "accept" and detail["pattern"]["status"] == "in_force"
    assert len(detail["versions"]) == 1
    reviewer = (await super_admin_client.get("/api/admin/learning/reviewer")).json()
    assert reviewer["record"]["accepted"] == 1 and reviewer["criteria"]["version"] == 1
    assert reviewer["waiting"] == []
    rel = (await super_admin_client.get("/api/admin/learning/releases")).json()
    assert rel["current"] == 2 and rel["releases"][0]["note"].startswith("in force:")
    paused = await super_admin_client.post(f"/api/admin/learning/lessons/{done['lesson']}/status",
                                           json={"status": "paused", "why": "checking"})
    assert paused.status_code == 200 and paused.json()["release"] == 3
    assert (await super_admin_client.get("/api/admin/learning/releases")).json()["releases"][0]["entries"] == []
    back = await super_admin_client.post("/api/admin/learning/releases/2/rollback", json={"reason": "test"})
    assert back.status_code == 200 and events.current_release() == 2
    loose = (await super_admin_client.post("/api/admin/learning/criteria",
                                           json={"criteria": {"min_confidence": 0.5}})).json()
    assert loose["status"] == "waiting_for_owner"
    overview = (await super_admin_client.get("/api/admin/learning/overview")).json()
    assert overview["lessons"]["by_status"] == {"paused": 1}
    assert (await super_admin_client.get("/api/admin/learning/recent")).json()["changes"][0]["id"] == done["lesson"]


@pytest.mark.asyncio
async def test_an_org_admin_writes_house_rules_its_apps_follow(auth_client, org_id):
    r = await auth_client.put(f"/api/orgs/{org_id}/learning",
                              json={"house_rules": ["  Use formal wording. ", "", "Keep tables dense"]})
    assert r.status_code == 200 and r.json()["house_rules"] == ["Use formal wording.", "Keep tables dense"]
    assert r.json()["contributes"] is True  # untouched when not sent


@pytest.mark.asyncio
async def test_the_map_rollout_and_experiments_are_the_admins_and_read_back(auth_client, super_admin_client):
    for path in ("/api/admin/learning/map", "/api/admin/learning/rollout", "/api/admin/learning/experiments"):
        assert (await auth_client.get(path)).status_code == 403, path
        r = await super_admin_client.get(path)
        assert r.status_code == 200, (path, r.text)
    assert (await super_admin_client.get("/api/admin/learning/rollout")).json()["staged"] is None
    start = {"setting": "node:page_design.model", "arms": [{"name": "today", "value": "m-a"},
                                                           {"name": "trial", "value": "m-b"}], "share": 0.1}
    r = await super_admin_client.post("/api/admin/learning/experiments", json=start)
    assert r.status_code == 200 and r.json()["status"] == "running", r.text
    assert (await super_admin_client.post("/api/admin/learning/experiments", json=start)).status_code == 409
    bad = {**start, "setting": "anything goes"}
    assert (await super_admin_client.post("/api/admin/learning/experiments", json=bad)).status_code == 422
    stopped = await super_admin_client.post(f"/api/admin/learning/experiments/{r.json()['id']}/stop")
    assert stopped.json()["status"] == "stopped"


@pytest.mark.asyncio
async def test_the_person_corrects_what_kind_of_app_it_is(auth_client, org_id, tmp_path, monkeypatch):
    import json
    import uuid

    from database import async_session
    from models.project import Project

    resp = await auth_client.post(f"/api/orgs/{org_id}/projects", json={"name": "Corrected"})
    pid = uuid.UUID(resp.json()["id"])
    out = tmp_path / "corrected"
    (out / ".forge" / "blueprint").mkdir(parents=True)
    (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps({"application": {"name": "Corrected"}}))
    async with async_session() as db:
        project = await db.get(Project, pid)
        project.output_dir = str(out)
        await db.commit()
    r = await auth_client.post(f"/api/projects/{pid}/profile", json={"type": ["booking"], "domain": ["healthcare"]})
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["type"] == ["booking"] and r.json()["confirmed"] is True
    assert "lessons_used" not in r.json()
    assert (await auth_client.post(f"/api/projects/{pid}/profile", json={})).status_code == 422
