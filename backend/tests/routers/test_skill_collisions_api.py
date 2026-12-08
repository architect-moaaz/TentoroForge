"""The collision rules through the API: the app's skills, "every app", bulk apply, answering an offer, Smith."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import models  # noqa: F401
from services import skill_library as lib
from services import skills as sk

L = lib.library()
A, B = L["stripe-integration"], L["stripe-best-practices"]


@pytest.fixture
def one_app(auth_client, org_id, tmp_path, monkeypatch):
    project = SimpleNamespace(id=uuid.uuid4(), org_id=uuid.UUID(org_id), output_dir=str(tmp_path), short_id="c1")
    (tmp_path / ".forge").mkdir()

    async def fake_get(project_id, user, db):
        return project
    monkeypatch.setattr("routers.skills.get_project_with_auth", fake_get)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: tmp_path)
    return SimpleNamespace(id=project.id, dir=tmp_path, url=f"/api/projects/{project.id}/skills")


def put(client, one_app, skill, **body):
    return client.put(f"{one_app.url}/{skill.source}/{skill.slug}", json={"on": True, **body})


@pytest.mark.asyncio
async def test_the_app_list_says_what_each_skill_would_clash_with(auth_client, one_app):
    assert (await put(auth_client, one_app, A)).status_code == 200
    got = (await auth_client.get(one_app.url)).json()
    row = {s["ref"]: s for s in got["catalogue"]}
    assert [c["ref"] for c in row[B.ref]["clashes"]] == [A.ref]
    assert row[B.ref]["clashes"][0]["name"] == A.name and row[B.ref]["clashes"][0]["why"]
    assert row[L["copywriting"].ref]["clashes"] == []
    assert row[A.ref]["clashes"] == []                      # the one in use does not clash with itself
    assert got["held"] == []


@pytest.mark.asyncio
async def test_adding_an_overlapping_skill_is_refused_in_words(auth_client, one_app):
    await put(auth_client, one_app, A)
    r = await put(auth_client, one_app, B)
    assert r.status_code == 409
    assert A.name in r.json()["detail"] and "remove" in r.json()["detail"]
    assert [x["skill"]["ref"] for x in (await auth_client.get(one_app.url)).json()["in_use"]] == [A.ref]


@pytest.mark.asyncio
async def test_replacing_succeeds_and_swaps(auth_client, one_app):
    await put(auth_client, one_app, A)
    r = await put(auth_client, one_app, B, replace=[A.ref])
    assert r.status_code == 200, r.text
    assert [x["skill"]["ref"] for x in r.json()["in_use"]] == [B.ref]
    assert A.name in r.json()["note"]


@pytest.mark.asyncio
async def test_a_partial_replace_is_refused(auth_client, one_app):
    await put(auth_client, one_app, A)
    assert (await put(auth_client, one_app, B, replace=[L["copywriting"].ref])).status_code == 409
    assert (await put(auth_client, one_app, B, replace=["library:" + "x" * 5])).status_code == 409


@pytest.mark.asyncio
async def test_a_later_organisation_choice_is_held_and_reported(auth_client, org_id, one_app):
    await put(auth_client, one_app, A)
    assert (await auth_client.put(f"/api/orgs/{org_id}/skills/library/{B.slug}/use", json={"on": True})).status_code == 200
    got = (await auth_client.get(one_app.url)).json()
    assert [x["skill"]["ref"] for x in got["in_use"]] == [A.ref]
    assert [(h["skill"]["ref"], h["because"]["ref"]) for h in got["held"]] == [(B.ref, A.ref)]


@pytest.mark.asyncio
async def test_every_app_refuses_an_overlap_with_what_is_already_on_for_every_app(auth_client, org_id):
    url = lambda s: f"/api/orgs/{org_id}/skills/library/{s.slug}/use"
    assert (await auth_client.put(url(A), json={"on": True})).status_code == 200
    cat = {s["ref"]: s for s in (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]}
    assert [c["ref"] for c in cat[B.ref]["clashes"]] == [A.ref]
    r = await auth_client.put(url(B), json={"on": True})
    assert r.status_code == 409 and A.name in r.json()["detail"] and "every app" in r.json()["detail"]
    r = await auth_client.put(url(B), json={"on": True, "replace": [A.ref]})
    assert r.status_code == 200 and r.json()["on_for_org"] is True
    cat = {s["ref"]: s for s in (await auth_client.get(f"/api/orgs/{org_id}/skills")).json()["skills"]}
    assert cat[A.ref]["on_for_org"] is False and cat[B.ref]["on_for_org"] is True


@pytest.mark.asyncio
async def test_bulk_apply_reports_the_apps_where_it_clashes(auth_client, org_id, tmp_path, monkeypatch):
    dirs = []
    for i in range(2):
        d = tmp_path / f"a{i}"; (d / ".forge").mkdir(parents=True); dirs.append(d)
    apps = [SimpleNamespace(id=uuid.uuid4(), name=f"App {i}", dir=d, short_id=f"s{i}") for i, d in enumerate(dirs)]

    async def fake(db, o):
        return apps
    monkeypatch.setattr("routers.skills._org_projects", fake)
    monkeypatch.setattr("routers.skills._project_dir", lambda p: p.dir)
    sk.turn_on(dirs[0], A)
    r = (await auth_client.post(f"/api/orgs/{org_id}/skills/library/{B.slug}/apply", json={"all": True, "mode": "now"})).json()
    res = {x["name"]: x for x in r["results"]}
    assert res["App 0"]["result"] == "clash" and A.name in res["App 0"]["note"]
    assert res["App 1"]["result"] == "on"
    assert [a.skill.ref for a in sk.effective(dirs[0])[0]] == [A.ref]       # untouched


@pytest.mark.asyncio
async def test_an_offer_that_clashes_is_answered_by_replacing(auth_client, one_app):
    await put(auth_client, one_app, A)
    sk.offer(one_app.dir, B)
    url = f"{one_app.url}/library/{B.slug}/answer"
    assert (await auth_client.post(url, json={"accept": True})).status_code == 409
    r = await auth_client.post(url, json={"accept": True, "replace": [A.ref]})
    assert r.status_code == 200 and [x["skill"]["ref"] for x in r.json()["in_use"]] == [B.ref]


def test_smith_puts_the_overlap_to_the_person_and_replaces_only_after_a_yes(tmp_path):
    from services.smith import skill_tools as st
    (tmp_path / ".forge").mkdir()
    sk.turn_on(tmp_path, A)
    first = st.use_skill({"name": B.slug}, output_dir=str(tmp_path), user="u", turn="t1")
    assert "OVERLAPS" in first and A.name in first and "ask_user" in first
    assert [a.skill.ref for a in sk.effective(tmp_path)[0]] == [A.ref]
    # no replace named: still refused, in words for Smith to relay
    assert "covers the same ground" in st.use_skill({"name": B.slug}, output_dir=str(tmp_path), user="u", turn="t2")
    done = st.use_skill({"name": B.slug, "replace": A.name}, output_dir=str(tmp_path), user="u", turn="t2")
    assert "now on" in done and [a.skill.ref for a in sk.effective(tmp_path)[0]] == [B.ref]


def test_smith_cannot_replace_before_the_person_was_asked(tmp_path):
    from services.smith import skill_tools as st
    (tmp_path / ".forge").mkdir()
    sk.turn_on(tmp_path, A)
    out = st.use_skill({"name": B.slug, "replace": A.name}, output_dir=str(tmp_path), user="u", turn="t1")
    assert "OVERLAPS" in out and [a.skill.ref for a in sk.effective(tmp_path)[0]] == [A.ref]


@pytest.mark.asyncio
async def test_the_editor_preview_warns_when_a_draft_covers_the_same_ground(auth_client, org_id):
    url = f"/api/orgs/{org_id}/skills/preview"
    r = await auth_client.post(url, json={"name": "Our Stripe payments", "category": "integrations",
                                          "description": "How we integrate Stripe payment webhooks and checkout.", "body": ""})
    assert r.status_code == 200, r.text
    assert any("tripe" in c["name"] for c in r.json()["similar"])
    r = await auth_client.post(url, json={"name": "Brand voice", "category": "content",
                                          "description": "Whenever words are written for our customers.", "body": ""})
    assert r.json()["similar"] == []
    # asking before anything is typed is fine
    r = await auth_client.post(url, json={"name": "", "description": "", "body": ""})
    assert r.status_code in (200, 422)
