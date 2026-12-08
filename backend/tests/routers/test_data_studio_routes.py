"""Data Studio's routes (2026-12-09, phase 1): behind the feature switch, for
owners and admins only, and each answering in the shapes the pages read.

Sign-in, the platform database and the model are stood in; the copy is real
(Parquet in a temporary store) and so is the engine."""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.test_data_studio_answers_from_the_apps_data import _cat, _reader

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000cc")


@pytest.fixture
def client(tmp_path, monkeypatch):
    from auth import get_current_user
    from database import get_db
    from main import app
    from routers import data_studio as R
    from services.data_studio import sync

    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = _cat()
    sync.copy_all(ORG, cat, {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)
    admins: list[uuid.UUID] = []

    async def admin(org_id, user, db, min_role=None):
        admins.append(org_id)
        from services.data_studio.access import DEFAULT_SETTINGS, Who
        return R.Ctx(org=SimpleNamespace(settings={}), settings=dict(DEFAULT_SETTINGS),
                     who=Who(user_id=user.id, email=user.email, member_role="owner"))

    async def catalogue_for(db, org_id):
        return cat, []

    async def no_terms(db, org_id):
        return []

    async def no_gate(*a, **k):
        return None

    monkeypatch.setattr(R, "_ctx", admin)
    monkeypatch.setattr(R, "_admin", admin)
    monkeypatch.setattr(R.O, "catalogue_for", catalogue_for)
    monkeypatch.setattr(R, "_terms", no_terms)
    monkeypatch.setattr("services.credits.gate", no_gate)
    gate = R.router.dependencies[0].dependency
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid.uuid4(), email="owner@example.com")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[gate] = lambda: None
    c = TestClient(app)
    c.admins = admins
    yield c
    for dep in (get_current_user, get_db, gate):
        app.dependency_overrides.pop(dep, None)


def test_every_route_is_behind_the_switch():
    from routers import data_studio as R
    assert getattr(R.router.dependencies[0].dependency, "__name__", "") == "feature_gate_data_studio"
    from services.features import BY_KEY
    assert BY_KEY["data_studio"].default_on is False        # off until the super admin opens it


def test_the_overview_is_the_map_with_what_was_copied(client):
    r = client.get(f"/api/orgs/{ORG}/studio")
    assert r.status_code == 200 and client.admins == [ORG]
    assert r.json()["me"]["is_admin"] is True
    body = r.json()
    app = body["apps"][0]
    assert app["name"] == "Claimsdesk" and app["source"] == "preview" and body["state"] == "ready"
    claims = next(x for x in app["records"] if x["key"] == "ab12.claims")
    assert claims["rows"] == 4 and claims["links"] == ["ab12.carriers"]
    assert next(f for f in claims["fields"] if f["name"] == "claimantBankAccount")["sensitive"] is True


def test_explore_query_and_ask(client, monkeypatch):
    ex = client.post(f"/api/orgs/{ORG}/studio/explore", json={"record": "ab12.claims"}).json()
    assert ex["total"] == 4 and ex["source"] == "preview"

    q = {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}], "dimensions": [{"field": "status"}]}
    got = client.post(f"/api/orgs/{ORG}/studio/query", json={"query": q}).json()
    assert got["chart"] == "bar" and sorted(got["rows"]) == [["Open", 1], ["Settled", 3]]

    bad = client.post(f"/api/orgs/{ORG}/studio/query", json={"query": {**q, "dimensions": [{"field": "nope"}]}})
    assert bad.status_code == 422 and "no field" in bad.json()["detail"]

    monkeypatch.setattr("services.llm_client.complete", lambda **k: json.dumps({"query": q}))
    a = client.post(f"/api/orgs/{ORG}/studio/ask", json={"question": "How many claims by status?"}).json()
    assert a["kind"] == "answer" and a["how"].startswith("I counted the records in Claim")

    monkeypatch.setattr("services.llm_client.complete", lambda **k: json.dumps(
        {"clarify": {"question": "Open or all?", "choices": ["Open", "All"]}}))
    c = client.post(f"/api/orgs/{ORG}/studio/ask", json={"question": "How many?"}).json()
    assert c["kind"] == "clarify" and c["clarify"]["choices"] == ["Open", "All"]
