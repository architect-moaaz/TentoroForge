"""Connections, through the API: an organisation connects a system once, with a Test and a Live set of keys, and
each application points at it per side (docs/plans/2026-12-19-connections.md, phase 1 step 1).

What is held here:
- keys never come back: not to an admin (masks only), not to a member (not even masks);
- each side of an app gets its own connection's keys and only those: the preview and Test the Test keys, the
  live app the Live keys, and none of the names another connection of that kind would give;
- an app that points at nothing publishes exactly as before;
- what an organisation set before Connections is brought over without copying, and the app reads the same keys;
- keys that say they are the other side's are refused; a connection of the wrong kind cannot be chosen.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app
from services.blueprint.service import BlueprintService

pytestmark = pytest.mark.asyncio

# Split in two so a secret scanner does not take fixtures for real keys.
TEST_KEY = "re_test_" "AbCdEf0123456789"
LIVE_KEY = "re_live_" "ZyXwVu9876543210"
ORG_SMTP_PASSWORD = "org-smtp-" "password-0001"
GOOGLE_SECRET = "GOCSPX-" "brought-over-secret"


@pytest.fixture(autouse=True)
def _crypto(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-secret-for-connections-0123456789")


async def _project(org_id: str, owner_id: str, root, short: str, *, email: bool = True, google: bool = False) -> str:
    from database import async_session
    from models.project import Project
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=f"App {short}", domain="care")
    if email:
        svc.doc.setdefault("integrations", []).append({
            "id": "INT-090", "name": "Email", "kind": "email", "provider": "resend", "serves": "send_email",
            "secretRefs": ["RESEND_API_KEY", "FORGE_EMAIL_FROM"], "status": "APPROVED"})
    if google:
        svc.doc.setdefault("security", {}).setdefault("signIn", {})["sso"] = [
            {"id": "google", "name": "Google", "provider": "google", "kind": "oidc"}]
    svc.save()
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=f"App {short}", output_dir=str(root / short)))
        await db.commit()
    return str(pid)


async def _signup(email: str) -> tuple[AsyncClient, str]:
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0], "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, (await c.get("/api/auth/me")).json()["id"]


@pytest_asyncio.fixture
async def member(org_id):
    from database import async_session
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    c, uid = await _signup("connections-member@example.com")
    async with async_session() as db:
        db.add(OrgMember(org_id=uuid.UUID(org_id), user_id=uuid.UUID(uid), role=OrgMemberRole.member,
                         invite_status=InviteStatus.accepted))
        await db.commit()
    try:
        yield c
    finally:
        await c.aclose()


@pytest_asyncio.fixture
async def me(auth_client):
    return (await auth_client.get("/api/auth/me")).json()["id"]


async def _env(project_id: str, environment: str):
    from database import async_session
    from models.project import Project
    from routers.deployments import _with_connections
    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(project_id))
        return await _with_connections(project, environment, db, {}, ())


def _env_file(root, short: str) -> dict[str, str]:
    from services.env_writer import app_env_dir
    path = app_env_dir(root / short) / ".env.local"
    if not path.is_file():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))


async def _resend(auth_client, org_id: str) -> str:
    base = f"/api/orgs/{org_id}/connections"
    r = await auth_client.post(base, json={"connector": "resend", "label": "Transactional mail"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    r = await auth_client.put(f"{base}/{cid}/keys/test", json={"values": {"RESEND_API_KEY": TEST_KEY,
                                                                          "FORGE_EMAIL_FROM": "test@clinic.test"}})
    assert r.status_code == 200, r.text
    r = await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"RESEND_API_KEY": LIVE_KEY,
                                                                          "FORGE_EMAIL_FROM": "hello@clinic.test"}})
    assert r.status_code == 200, r.text
    return cid


async def test_an_admin_connects_once_with_test_and_live_keys_and_no_key_comes_back(auth_client, member, org_id):
    cid = await _resend(auth_client, org_id)
    r = await auth_client.get(f"/api/orgs/{org_id}/connections")
    assert r.status_code == 200, r.text
    assert TEST_KEY not in r.text and LIVE_KEY not in r.text
    conn = next(c for c in r.json()["connections"] if c["id"] == cid)
    assert conn["sides"]["test"]["set"] and conn["sides"]["live"]["set"] and not conn["shared"]
    assert conn["sides"]["live"]["fields"]["RESEND_API_KEY"].endswith(LIVE_KEY[-4:])
    assert conn["sides"]["live"]["fields"]["FORGE_EMAIL_FROM"] == "hello@clinic.test"
    assert {c["id"] for c in r.json()["connectors"]} >= {"smtp", "msgraph", "resend", "google", "microsoft",
                                                         "linkedin", "google_maps", "mews"}

    # A member sees that it exists and which sides are set: no field, no mask.
    seen = await member.get(f"/api/orgs/{org_id}/connections")
    assert seen.status_code == 200, seen.text
    assert LIVE_KEY[-4:] not in seen.text and "fields" not in seen.json()["connections"][0]["sides"]["live"]
    assert seen.json()["canChange"] is False
    assert (await member.post(f"/api/orgs/{org_id}/connections", json={"connector": "smtp"})).status_code == 403
    assert (await member.put(f"/api/orgs/{org_id}/connections/{cid}/keys/live",
                             json={"values": {"RESEND_API_KEY": "x" * 20}})).status_code == 403

    # The keys are not readable in the row.
    from database import async_session
    from models.connection import Connection
    async with async_session() as db:
        row = await db.get(Connection, uuid.UUID(cid))
        assert LIVE_KEY not in (row.live_ct or "") and TEST_KEY not in (row.test_ct or "")


async def test_each_side_of_an_app_gets_its_own_keys_and_no_other_mail_service(auth_client, org_id, me, tmp_path):
    # The organisation's mail server, set the old way on the Integrations page.
    for key, value in (("SMTP_HOST", "smtp.clinic.test"), ("SMTP_PASSWORD", ORG_SMTP_PASSWORD)):
        r = await auth_client.put(f"/api/orgs/{org_id}/integrations", json={"provider": "smtp", "key": key, "value": value})
        assert r.status_code == 200, r.text
    pointed = await _project(org_id, me, tmp_path, "pointed1")
    untouched = await _project(org_id, me, tmp_path, "untouch1")
    cid = await _resend(auth_client, org_id)

    r = await auth_client.put(f"/api/projects/{pointed}/connections/email", json={"test": cid, "live": cid})
    assert r.status_code == 200, r.text

    live, gone_live = await _env(pointed, "production")
    test, gone_test = await _env(pointed, "test")
    assert live["RESEND_API_KEY"] == LIVE_KEY and live["FORGE_EMAIL_FROM"] == "hello@clinic.test"
    assert test["RESEND_API_KEY"] == TEST_KEY and LIVE_KEY not in test.values()
    assert {"SMTP_HOST", "SMTP_PASSWORD"} <= set(gone_live) and {"SMTP_HOST", "SMTP_PASSWORD"} <= set(gone_test)
    # The preview carries the Test key, and not the organisation's mail server.
    on_disk = _env_file(tmp_path, "pointed1")
    assert on_disk.get("RESEND_API_KEY") == TEST_KEY and "SMTP_HOST" not in on_disk and LIVE_KEY not in on_disk.values()

    # An app that points at nothing publishes on the organisation's keys exactly as before.
    assert await _env(untouched, "production") == ({}, ())
    assert _env_file(tmp_path, "untouch1").get("SMTP_HOST") == "smtp.clinic.test"

    # The app's tab says what each side uses.
    tab = (await auth_client.get(f"/api/projects/{pointed}/connections")).json()
    email = next(n for n in tab["needs"] if n["need"] == "email")
    assert email["sides"]["live"]["label"] == "Transactional mail" and email["sides"]["test"]["keysSet"]
    assert [(o["id"], o["connectorName"]) for o in email["options"]] == [(cid, "Resend")]
    assert tab["orgId"] == org_id and tab["canChange"] is True

    # Live let go: the live app is given no mail service at all, rather than the organisation's.
    r = await auth_client.put(f"/api/projects/{pointed}/connections/email", json={"live": None})
    assert r.status_code == 200, r.text
    live, gone_live = await _env(pointed, "production")
    assert live == {} and {"RESEND_API_KEY", "SMTP_HOST"} <= set(gone_live)
    assert (await _env(pointed, "test"))[0]["RESEND_API_KEY"] == TEST_KEY


async def test_a_removed_connection_gives_its_apps_nothing(auth_client, org_id, me, tmp_path):
    pid = await _project(org_id, me, tmp_path, "removed1")
    cid = await _resend(auth_client, org_id)
    assert (await auth_client.put(f"/api/projects/{pid}/connections/email", json={"test": cid, "live": cid})).status_code == 200
    assert (await auth_client.delete(f"/api/orgs/{org_id}/connections/{cid}")).status_code == 204
    live, gone = await _env(pid, "production")
    assert live == {} and "RESEND_API_KEY" in gone
    tab = (await auth_client.get(f"/api/projects/{pid}/connections")).json()
    assert next(n for n in tab["needs"] if n["need"] == "email")["sides"]["live"]["gone"] is True


async def test_keys_that_say_they_are_the_other_sides_are_refused(auth_client, org_id):
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "mews"})).json()["id"]
    r = await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"MEWS_CLIENT_TOKEN": "demo-client-token-0001",
                                                                         "MEWS_ENVIRONMENT": "demo"}})
    assert r.status_code == 400 and "Test keys" in r.json()["detail"]
    r = await auth_client.put(f"{base}/{cid}/keys/test", json={"values": {"MEWS_CLIENT_TOKEN": "demo-client-token-0001",
                                                                         "MEWS_ENVIRONMENT": "demo"}})
    assert r.status_code == 200, r.text
    # A required field left empty refuses the whole set.
    smtp = (await auth_client.post(base, json={"connector": "smtp"})).json()["id"]
    r = await auth_client.put(f"{base}/{smtp}/keys/live", json={"values": {"SMTP_USER": "mailer"}})
    assert r.status_code == 400 and "SMTP host" in r.json()["detail"]
    # A field the system does not have is refused, not kept.
    r = await auth_client.put(f"{base}/{smtp}/keys/live", json={"values": {"SMTP_HOST": "x", "OTHER": "y"}})
    assert r.status_code == 400


async def test_an_app_cannot_choose_a_connection_of_another_kind_or_organisation(auth_client, org_id, me, tmp_path):
    pid = await _project(org_id, me, tmp_path, "wrongkd1")
    maps = (await auth_client.post(f"/api/orgs/{org_id}/connections", json={"connector": "google_maps"})).json()["id"]
    r = await auth_client.put(f"/api/projects/{pid}/connections/email", json={"test": maps})
    assert r.status_code == 400 and "cannot serve" in r.json()["detail"]
    r = await auth_client.put(f"/api/projects/{pid}/connections/email", json={"test": str(uuid.uuid4())})
    assert r.status_code == 404
    r = await auth_client.put(f"/api/projects/{pid}/connections/payroll", json={"test": None})
    assert r.status_code == 400


async def test_what_was_set_before_is_brought_over_and_the_app_reads_the_same_keys(auth_client, org_id, me, tmp_path):
    for key, value in (("SMTP_HOST", "smtp.clinic.test"), ("SMTP_PASSWORD", ORG_SMTP_PASSWORD),
                       ("FORGE_EMAIL_FROM", "hello@clinic.test")):
        provider = "resend" if key == "FORGE_EMAIL_FROM" else "smtp"
        assert (await auth_client.put(f"/api/orgs/{org_id}/integrations",
                                      json={"provider": provider, "key": key, "value": value})).status_code == 200
    pid = await _project(org_id, me, tmp_path, "brought1", google=True)
    # The app's own Google keys, saved from its Sign-in settings (rows under signin:<short id>).
    from database import async_session
    from models.project import Project
    from services import sign_in_settings
    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(pid))
        await sign_in_settings.save_keys(db, project, "google", {"clientId": "123.apps.googleusercontent.com",
                                                                  "clientSecret": GOOGLE_SECRET})
        await db.commit()

    r = await auth_client.post(f"/api/orgs/{org_id}/connections/bring-over")
    assert r.status_code == 200, r.text
    made = r.json()["made"]
    assert sorted(c["connector"] for c in made) == ["google", "smtp"] and r.json()["pointed"] == 2
    assert GOOGLE_SECRET not in r.text and ORG_SMTP_PASSWORD not in r.text
    assert all(c["broughtOver"] and c["shared"] for c in made)

    live, gone = await _env(pid, "production")
    assert live["SMTP_HOST"] == "smtp.clinic.test" and live["SMTP_PASSWORD"] == ORG_SMTP_PASSWORD
    assert live["FORGE_EMAIL_FROM"] == "hello@clinic.test"
    assert live["SSO_GOOGLE_CLIENT_SECRET"] == GOOGLE_SECRET and live["SSO_GOOGLE_ISSUER"] == "https://accounts.google.com"
    assert "RESEND_API_KEY" in gone and "SMTP_HOST" not in gone
    assert (await _env(pid, "test"))[0] == live  # one set for both sides, as today

    # Again: nothing new.
    again = (await auth_client.post(f"/api/orgs/{org_id}/connections/bring-over")).json()
    assert again == {"made": [], "pointed": 0}

    # Keys changed on the Integrations page reach the brought-over connection (nothing was copied).
    assert (await auth_client.put(f"/api/orgs/{org_id}/integrations",
                                  json={"provider": "smtp", "key": "SMTP_HOST", "value": "mail2.clinic.test"})).status_code == 200
    assert (await _env(pid, "production"))[0]["SMTP_HOST"] == "mail2.clinic.test"


async def test_one_set_for_both_sides_and_back(auth_client, org_id, me, tmp_path):
    pid = await _project(org_id, me, tmp_path, "sharedk1")
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "resend"})).json()["id"]
    assert (await auth_client.put(f"{base}/{cid}/keys/test", json={"values": {"RESEND_API_KEY": TEST_KEY}})).status_code == 200
    assert (await auth_client.put(f"/api/projects/{pid}/connections/email", json={"test": cid, "live": cid})).status_code == 200
    assert (await _env(pid, "production"))[0] == {}, "no Live keys yet: the live app gets none"

    # The Test set becomes the one set: both sides read it, and it still opens.
    r = await auth_client.patch(f"{base}/{cid}", json={"shared": True})
    assert r.status_code == 200, r.text
    assert r.json()["sides"]["live"]["set"] and r.json()["sides"]["test"]["set"]
    assert (await _env(pid, "production"))[0]["RESEND_API_KEY"] == TEST_KEY
    assert (await _env(pid, "test"))[0]["RESEND_API_KEY"] == TEST_KEY

    # Back to two sets: the one set stays Live's, Test has none until set.
    r = await auth_client.patch(f"{base}/{cid}", json={"shared": False})
    assert r.status_code == 200, r.text
    assert r.json()["sides"]["live"]["set"] and not r.json()["sides"]["test"]["set"]
    assert (await _env(pid, "test"))[0] == {}

    # An optional field is cleared by null, and kept when left empty.
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"FORGE_EMAIL_FROM": "a@clinic.test"}})).status_code == 200
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"RESEND_API_KEY": ""}})).status_code == 200
    # A mail connection also says which sender it is, over what the Blueprint declared.
    said = {"FORGE_EMAIL_PROVIDER": "resend", "FORGE_EMAIL_PROVIDER_NAME": "Resend"}
    assert (await _env(pid, "production"))[0] == {"RESEND_API_KEY": TEST_KEY, "FORGE_EMAIL_FROM": "a@clinic.test", **said}
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"FORGE_EMAIL_FROM": None}})).status_code == 200
    assert (await _env(pid, "production"))[0] == {"RESEND_API_KEY": TEST_KEY, **said}


async def test_an_app_pointed_at_a_connection_is_connected_by_name_alone(auth_client, org_id, me, tmp_path, monkeypatch):
    from database import async_session
    from services.connections import store
    from services.platform_secrets import names_set
    assert (await auth_client.put(f"/api/orgs/{org_id}/integrations",
                                  json={"provider": "smtp", "key": "SMTP_HOST", "value": "smtp.clinic.test"})).status_code == 200
    pid = await _project(org_id, me, tmp_path, "presnce1")
    wanted = ["RESEND_API_KEY", "FORGE_EMAIL_FROM", "SMTP_HOST"]
    out_dir = str(tmp_path / "presnce1")

    async def names() -> set[str]:
        async with async_session() as db:
            return await names_set(db, uuid.UUID(org_id), out_dir, wanted)
    assert await names() == {"SMTP_HOST"}

    cid = await _resend(auth_client, org_id)
    assert (await auth_client.put(f"/api/projects/{pid}/connections/email", json={"test": cid, "live": cid})).status_code == 200
    # Nothing is opened to answer: a key read here would be a key in a Smith turn.
    def opened(*_a, **_k):
        raise AssertionError("a key was opened")
    monkeypatch.setattr(store, "_own_keys", opened)
    monkeypatch.setattr(store, "decrypt", opened)
    assert await names() == {"RESEND_API_KEY", "FORGE_EMAIL_FROM"}, \
        "the connection's names count; the mail server it replaced does not"
