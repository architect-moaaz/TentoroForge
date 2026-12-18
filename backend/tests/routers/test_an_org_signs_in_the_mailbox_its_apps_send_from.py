"""Sign in with Microsoft: the mailbox an organisation's apps send email as.

A Microsoft 365 resold by GoDaddy keeps Global Administrator for GoDaddy's own
service principals, so its customer can never consent to the application
permission Mail.Send. The delegated one needs no administrator: the mailbox's
owner signs in, and Forge keeps the refresh token sealed in the organisation's
integrations, from where every app receives it like any other key. Only an
organisation's administrators may do it, through their own Entra application,
and the callback believes only a state Forge signed, from the browser that
began it.
"""
from __future__ import annotations

import base64
import json
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

REFRESH = "0.AXoA" + "refresh-token-value-1234567890"
SECRET = "entra-" + "client-secret-value"


def _jwt(claims: dict) -> str:
    return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".s"


@pytest.fixture()
def microsoft(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "a" * 64)
    monkeypatch.setenv("MSGRAPH_OAUTH_REDIRECT_URI", "http://localhost:6500/api/integrations/msgraph/oauth/callback")
    asked: list[tuple[str, dict]] = []

    def post(url, data=None, headers=None, **_):
        asked.append((url, dict(data or {})))
        if data.get("code") != "the-code":
            return httpx.Response(400, json={"error": "invalid_grant",
                                             "error_description": "AADSTS70008: The code has expired.\r\nTrace ID: t"})
        return httpx.Response(200, json={"access_token": _jwt({"upn": "welcome@ward.test"}), "expires_in": 3599,
                                         "refresh_token": REFRESH, "scope": "https://graph.microsoft.com/Mail.Send"})

    monkeypatch.setattr(httpx, "post", post)
    return asked


async def _set(client, org_id: str, values: dict[str, tuple[str, str]]) -> None:
    for key, (provider, value) in values.items():
        r = await client.put(f"/api/orgs/{org_id}/integrations", json={"provider": provider, "key": key, "value": value})
        assert r.status_code == 200, r.text


async def _card(client, org_id: str) -> None:
    await _set(client, org_id, {"MSGRAPH_TENANT_ID": ("msgraph", "tenant-1"), "MSGRAPH_CLIENT_ID": ("msgraph", "client-1"),
                                "MSGRAPH_CLIENT_SECRET": ("msgraph", SECRET)})


async def _start(client, org_id: str) -> dict[str, list[str]]:
    r = await client.post(f"/api/orgs/{org_id}/integrations/msgraph/sign-in",
                          json={"return_to": "http://localhost:6501/org/o/settings/integrations", "popup": True})
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://login.microsoftonline.com/tenant-1/oauth2/v2.0/authorize"
    return parse_qs(url.query)


@pytest.mark.asyncio
async def test_an_admin_signs_in_and_the_token_is_kept_sealed_for_the_apps(auth_client, org_id, microsoft):
    status = (await auth_client.get(f"/api/orgs/{org_id}/integrations/msgraph/sign-in")).json()
    assert status["redirect_uri"] == "http://localhost:6500/api/integrations/msgraph/oauth/callback"
    assert status["missing"] == ["MSGRAPH_TENANT_ID", "MSGRAPH_CLIENT_ID", "MSGRAPH_CLIENT_SECRET"]
    assert status["signed_in"] is False

    await _card(auth_client, org_id)
    q = await _start(auth_client, org_id)
    assert q["client_id"] == ["client-1"] and q["response_type"] == ["code"]
    assert q["scope"] == ["offline_access https://graph.microsoft.com/Mail.Send"], "send as the mailbox, nothing that reads"
    assert q["redirect_uri"] == ["http://localhost:6500/api/integrations/msgraph/oauth/callback"]

    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": q["state"][0]})
    assert r.status_code == 200 and "Signed in as welcome@ward.test" in r.text
    assert "publish it again" in r.text
    assert REFRESH not in r.text and SECRET not in r.text

    url, form = microsoft[0]
    assert url == "https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token"
    assert form == {"grant_type": "authorization_code", "client_id": "client-1", "client_secret": SECRET,
                    "code": "the-code", "redirect_uri": "http://localhost:6500/api/integrations/msgraph/oauth/callback",
                    "scope": "offline_access https://graph.microsoft.com/Mail.Send"}

    from sqlalchemy import select

    from database import async_session
    from models.platform_integration import PlatformIntegration
    from services.platform_integrations_crypto import decrypt

    async with async_session() as db:
        rows = {r.key: r for r in (await db.execute(select(PlatformIntegration).where(
            PlatformIntegration.key.in_(["MSGRAPH_REFRESH_TOKEN", "MSGRAPH_REFRESH_TOKEN_ISSUED_AT"])))).scalars()}
    token = rows["MSGRAPH_REFRESH_TOKEN"]
    assert token.provider == "msgraph" and REFRESH not in token.value_ct
    assert decrypt("msgraph", token.value_ct, token.value_iv) == REFRESH
    issued = decrypt("msgraph", rows["MSGRAPH_REFRESH_TOKEN_ISSUED_AT"].value_ct, rows["MSGRAPH_REFRESH_TOKEN_ISSUED_AT"].value_iv)
    from datetime import datetime
    assert datetime.fromisoformat(issued).tzinfo is not None

    status = (await auth_client.get(f"/api/orgs/{org_id}/integrations/msgraph/sign-in")).json()
    assert status["signed_in"] is True and status["missing"] == [] and status["signed_in_at"] == issued
    assert REFRESH not in json.dumps(status)

    # The card lists it as set, like any key, and never shows it.
    listed = (await auth_client.get(f"/api/orgs/{org_id}/integrations")).json()
    entry = next(e for e in listed if e["key"] == "MSGRAPH_REFRESH_TOKEN")
    assert entry["is_set"] is True and entry["kind"] == "password" and REFRESH not in json.dumps(listed)


@pytest.mark.asyncio
async def test_a_from_address_that_is_not_the_mailbox_is_said_at_sign_in(auth_client, org_id, microsoft):
    await _card(auth_client, org_id)
    await _set(auth_client, org_id, {"FORGE_EMAIL_FROM": ("resend", "Desk <desk@ward.test>")})
    q = await _start(auth_client, org_id)
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": q["state"][0]})
    assert r.status_code == 200 and "FORGE_EMAIL_FROM) is desk@ward.test: set it to welcome@ward.test" in r.text


@pytest.mark.asyncio
async def test_the_sign_in_needs_the_card_filled_first(auth_client, org_id, microsoft):
    r = await auth_client.post(f"/api/orgs/{org_id}/integrations/msgraph/sign-in", json={})
    assert r.status_code == 409 and "MSGRAPH_TENANT_ID" in r.json()["detail"]


@pytest.mark.asyncio
async def test_a_state_forge_did_not_issue_is_refused(auth_client, org_id, microsoft):
    await _card(auth_client, org_id)
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": "forged"})
    assert r.status_code == 400 and "did not issue" in r.text
    # A state signed for something else (Connect Figma) is not this one either.
    from services.figma.oauth import make_state
    other = make_state(uuid.uuid4(), return_to="", redirect="")
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": other})
    assert r.status_code == 400 and "did not issue" in r.text
    assert microsoft == [], "no code was exchanged"


@pytest.mark.asyncio
async def test_an_expired_state_is_refused(auth_client, org_id, microsoft, monkeypatch):
    await _card(auth_client, org_id)
    import jwt

    from config import JWT_ALGORITHM, SECRET_KEY
    stale = jwt.encode({"type": "msgraph_signin", "org": org_id, "sub": str(uuid.uuid4()), "b": "x",
                        "iat": 1, "exp": 2}, SECRET_KEY, algorithm=JWT_ALGORITHM)
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": stale})
    assert r.status_code == 400 and "took too long" in r.text and microsoft == []


@pytest.mark.asyncio
async def test_a_sign_in_address_opened_in_another_browser_signs_in_nobody(auth_client, org_id, microsoft):
    await _card(auth_client, org_id)
    q = await _start(auth_client, org_id)
    auth_client.cookies.clear()
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": q["state"][0]})
    assert r.status_code == 400 and "started in another browser" in r.text
    assert microsoft == []
    assert (await auth_client.get(f"/api/orgs/{org_id}/integrations/msgraph/sign-in")).json()["signed_in"] is False


@pytest.mark.asyncio
async def test_a_refused_code_keeps_nothing_and_says_microsofts_reason(auth_client, org_id, microsoft):
    await _card(auth_client, org_id)
    q = await _start(auth_client, org_id)
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "stale", "state": q["state"][0]})
    assert r.status_code == 400 and "invalid_grant: AADSTS70008: The code has expired." in r.text
    assert "Trace ID" not in r.text
    assert (await auth_client.get(f"/api/orgs/{org_id}/integrations/msgraph/sign-in")).json()["signed_in"] is False


@pytest.mark.asyncio
async def test_only_an_organisations_administrator_may_sign_in_its_mailbox(auth_client, client, org_id, microsoft):
    await _card(auth_client, org_id)
    q = await _start(auth_client, org_id)

    # Someone else, not of the organisation, asks.
    from httpx import ASGITransport, AsyncClient

    from main import app
    signup = await client.post("/api/auth/signup", json={"email": "other@example.com", "name": "Other",
                                                          "password": "Otherpass123"})
    assert signup.status_code == 201
    other = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    other.headers["Authorization"] = f"Bearer {signup.json()['access_token']}"
    try:
        for r in (await other.get(f"/api/orgs/{org_id}/integrations/msgraph/sign-in"),
                  await other.post(f"/api/orgs/{org_id}/integrations/msgraph/sign-in", json={})):
            assert r.status_code in (403, 404), r.text
    finally:
        await other.aclose()

    # The administrator who began a sign-in is a plain member by the time it comes back.
    from sqlalchemy import select

    from database import async_session
    from models.org import OrgMember, OrgMemberRole
    async with async_session() as db:
        for m in (await db.execute(select(OrgMember).where(OrgMember.org_id == uuid.UUID(org_id)))).scalars():
            m.role = OrgMemberRole.member
        await db.commit()
    r = await auth_client.get("/api/integrations/msgraph/oauth/callback", params={"code": "the-code", "state": q["state"][0]})
    assert r.status_code == 400 and "Only an administrator" in r.text
    assert microsoft == [], "no code was exchanged"


@pytest.mark.asyncio
async def test_on_https_the_browser_cookie_goes_only_over_https(auth_client, org_id, microsoft, monkeypatch):
    monkeypatch.setenv("MSGRAPH_OAUTH_REDIRECT_URI", "https://forge.example/api/integrations/msgraph/oauth/callback")
    await _card(auth_client, org_id)
    r = await auth_client.post(f"/api/orgs/{org_id}/integrations/msgraph/sign-in", json={})
    cookie = r.headers["set-cookie"].lower()
    assert "forge_msgraph_signin=" in cookie and "secure" in cookie and "httponly" in cookie
    assert "path=/api/integrations/msgraph/oauth/callback" in cookie


def test_every_app_declares_the_table_a_signed_in_mailbox_keeps_its_newest_sign_in_in(tmp_path):
    """Declared in the schema directory a push reads, so a push never takes the
    table — and the sign-in in it — away. A new app and a refreshed one alike."""
    from services import runtime_injector
    from services.smith.sync_app import refresh_engine

    schema_dir = tmp_path / "src" / "db" / "schema"
    schema_dir.mkdir(parents=True)
    (schema_dir / "index.ts").write_text("// barrel\n", encoding="utf-8")
    (tmp_path / "src" / "lib" / "workflows").mkdir(parents=True)
    (tmp_path / "src" / "app" / "api").mkdir(parents=True)

    written = runtime_injector._inject_file_storage(tmp_path)
    assert "src/db/schema/_forge_mail_tokens.ts" in written
    table = (schema_dir / "_forge_mail_tokens.ts").read_text(encoding="utf-8")
    assert 'pgTable("forge_mail_tokens"' in table and '"token_encrypted"' in table and '"issued_at"' in table
    runtime_injector._inject_file_storage(tmp_path)
    assert (schema_dir / "index.ts").read_text(encoding="utf-8").count("forgeMailTokens") == 1

    (schema_dir / "_forge_mail_tokens.ts").unlink()
    refresh_engine(tmp_path, complete=False)
    assert (schema_dir / "_forge_mail_tokens.ts").is_file(), "a refreshed app gets it too"
