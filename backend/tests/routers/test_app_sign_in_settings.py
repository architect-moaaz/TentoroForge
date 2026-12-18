"""App settings → Sign-in, through the API: an organisation's admin turns a
provider on for ONE app with no code — the Blueprint changes through Smith's
own seams, the keys are kept as that app's alone and never answered back,
every redirect address is listed, and the check proves the keys by how the
provider refuses a code that cannot be right (2026-12-18).
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient

from main import app
from services.blueprint.service import BlueprintService

pytestmark = pytest.mark.asyncio

SECRET = "GOCSPX-" "app-one-secret-value"


@pytest.fixture(autouse=True)
def _crypto(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-secret-for-sign-in-settings-0123456789")
    monkeypatch.delenv("JACKSON_URL", raising=False)


async def _project(org_id: str, owner_id: str, root, short: str) -> str:
    from database import async_session
    from models.project import Project
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=f"App {short}", domain="care")
    svc.doc["roles"] = [{"id": "ROLE-001", "name": "Patient", "status": "APPROVED"},
                        {"id": "ROLE-002", "name": "Nurse", "status": "APPROVED"}]
    svc.save()
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=f"App {short}", output_dir=str(root / short)))
        await db.commit()
    return str(pid)


@pytest_asyncio.fixture
async def apps(auth_client, org_id, tmp_path):
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    return {"one": await _project(org_id, me, tmp_path, "appone11"), "two": await _project(org_id, me, tmp_path, "apptwo22"),
            "root": tmp_path}


async def test_an_admin_adds_google_pastes_keys_and_no_secret_comes_back(auth_client, apps):
    base = f"/api/projects/{apps['one']}/sign-in"
    r = await auth_client.get(base)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["password"] is True and view["providers"] == []
    assert [c["provider"] for c in view["cards"]] == ["google", "microsoft", "linkedin", "okta", "oidc", "saml"]
    assert [a["label"] for a in view["addresses"]] == ["Test", "Live"]

    r = await auth_client.post(f"{base}/providers", json={"provider": "google"})
    assert r.status_code == 200, r.text
    google = r.json()["view"]["providers"][0]
    assert google["id"] == "google" and google["status"] == "needs_keys" and google["issuerFixed"] is True
    assert [c["url"] for c in google["callbacks"]] == ["https://appone11-test.vercel.app/api/auth/callback/google",
                                                      "https://appone11.vercel.app/api/auth/callback/google"]
    # The same seam Smith uses: the entry, its auth row, a new version.
    doc = BlueprintService.load(output_dir=apps["root"] / "appone11").doc
    assert doc["security"]["signIn"]["sso"][0]["provider"] == "google" and doc["version"] >= 2
    assert any(i.get("serves") == "sign_in" and i.get("provider") == "google" for i in doc["integrations"])

    r = await auth_client.patch(f"{base}/providers/google", json={
        "keys": {"clientId": "123.apps.googleusercontent.com", "clientSecret": SECRET},
        "provisioning": "just_in_time", "signUpRole": "ROLE-001", "domains": ["clinic.test"]})
    assert r.status_code == 200, r.text
    assert SECRET not in r.text
    google = r.json()["view"]["providers"][0]
    assert google["keys"]["clientId"] == {"set": True, "from": "app"} and google["keys"]["clientSecret"]["set"]
    assert google["status"] == "not_checked" and google["signUpRole"] == "ROLE-001" and google["domains"] == ["clinic.test"]
    assert SECRET not in (await auth_client.get(base)).text

    # Kept as the app's own row, sealed.
    from sqlalchemy import select

    from database import async_session
    from models.platform_integration import PlatformIntegration
    async with async_session() as db:
        rows = (await db.execute(select(PlatformIntegration))).scalars().all()
    assert {(r.provider, r.key) for r in rows} == {("signin:appone11", "SSO_GOOGLE_CLIENT_ID"),
                                                  ("signin:appone11", "SSO_GOOGLE_CLIENT_SECRET")}
    assert all(SECRET not in (r.value_ct or "") for r in rows)
    # The preview's environment has them; the other app's does not.
    env = (apps["root"] / "appone11" / ".env.local").read_text()
    assert f"SSO_GOOGLE_CLIENT_SECRET={SECRET}" in env

    # THE OTHER APP of the same organisation adds Google too: it sees no keys.
    two = f"/api/projects/{apps['two']}/sign-in"
    r = await auth_client.post(f"{two}/providers", json={"provider": "google"})
    other = r.json()["view"]["providers"][0]
    assert other["status"] == "needs_keys" and other["keys"]["clientId"] == {"set": False, "from": None}
    env_two = apps["root"] / "apptwo22" / ".env.local"
    assert not env_two.exists() or SECRET not in env_two.read_text()


async def test_the_check_proves_the_keys_and_removing_takes_them_away(auth_client, apps):
    base = f"/api/projects/{apps['one']}/sign-in"
    await auth_client.post(f"{base}/providers", json={"provider": "okta"})
    r = await auth_client.patch(f"{base}/providers/okta", json={"keys": {"issuer": "acme.okta.test", "clientId": "0oa1",
                                                                         "clientSecret": SECRET}})
    okta = r.json()["view"]["providers"][0]
    assert okta["issuer"] == "https://acme.okta.test" and okta["issuerFixed"] is False, "the issuer is shown, unmasked"

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://acme.okta.test/.well-known/openid-configuration").respond(
            200, json={"issuer": "https://acme.okta.test", "token_endpoint": "https://acme.okta.test/oauth2/v1/token"})
        token = mock.post("https://acme.okta.test/oauth2/v1/token").respond(400, json={"error": "invalid_client"})
        r = await auth_client.post(f"{base}/providers/okta/check")
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is False and "refused the client ID or the secret" in r.json()["said"]
        assert r.json()["view"]["providers"][0]["status"] == "check_failed" and SECRET not in r.text
        token.respond(400, json={"error": "invalid_grant"})
        r = await auth_client.post(f"{base}/providers/okta/check")
        assert r.json()["ok"] is True and r.json()["view"]["providers"][0]["status"] == "connected"
    # New keys are not the ones proven.
    r = await auth_client.patch(f"{base}/providers/okta", json={"keys": {"clientSecret": "another"}})
    assert r.json()["view"]["providers"][0]["status"] == "not_checked"

    r = await auth_client.delete(f"{base}/providers/okta")
    assert r.status_code == 200 and r.json()["view"]["providers"] == []
    from sqlalchemy import select

    from database import async_session
    from models.platform_integration import PlatformIntegration
    async with async_session() as db:
        assert (await db.execute(select(PlatformIntegration))).scalars().all() == []


async def test_nobody_is_left_without_a_way_in_and_saml_says_what_is_missing(auth_client, apps):
    base = f"/api/projects/{apps['one']}/sign-in"
    r = await auth_client.put(base, json={"password": False})
    assert r.status_code == 400 and "nobody could sign in" in r.json()["detail"]
    r = await auth_client.put(base, json={"magicLink": True})
    assert r.status_code == 200 and r.json()["view"]["magicLink"] is True
    await auth_client.post(f"{base}/providers", json={"provider": "saml"})
    xml = ('<EntityDescriptor entityID="https://idp.acme.test"><IDPSSODescriptor>'
           '<SingleSignOnService Location="https://idp.acme.test/sso"/></IDPSSODescriptor></EntityDescriptor>')
    r = await auth_client.post(f"{base}/providers/saml/check", json={"metadataXml": xml})
    assert r.status_code == 200 and r.json()["ok"] is None and "JACKSON_URL" in r.json()["said"]
    r = await auth_client.patch(f"{base}/providers/saml", json={"signUpRole": "Wizard"})
    assert r.status_code == 400 and "not a role" in r.json()["detail"]


async def test_only_an_admin_of_the_apps_organisation(auth_client, apps):
    stranger = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await stranger.post("/api/auth/signup", json={"email": "x@example.com", "name": "x", "password": "Testpass123"})
    stranger.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    try:
        assert (await stranger.get(f"/api/projects/{apps['one']}/sign-in")).status_code in (403, 404)
    finally:
        await stranger.aclose()
