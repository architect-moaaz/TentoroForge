"""Connections, past the keys (docs/plans/2026-12-19-connections.md, phase 1 steps 3–7):

- Test is a harmless call, and its answer is in plain words with the fix, from the connector's own dictionary;
- a system connected by signing in at the provider keeps what the sign-in gives, as fields nobody types;
- Provider setup lists what to set at the provider with the real values (the apps' return addresses), and a
  ticked item counts;
- an app's main address does not switch while a sign-in provider does not know its new return address;
- connections are tested daily, and a newly failing one emails the organisation's admins once;
- Smith's "connect it to X" points the app at a connection (made when there is none), never at key names;
- the app's Sign-in settings read the connection the app chose.

No provider is called: every request goes to a stand-in transport.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tests.routers.test_connections_keep_test_and_live_apart import _project, me  # noqa: F401 — the same fixtures

pytestmark = pytest.mark.asyncio

HUBSPOT_TOKEN = "pat-na1-" "0000-test-token"


@pytest.fixture(autouse=True)
def _crypto(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-secret-for-connections-0123456789")


@pytest.fixture
def provider(monkeypatch):
    """Every request Forge sends to a provider goes to `provider.answer(request)`; what was sent is kept."""
    from services.connections import runner

    class Stand:
        sent: list[httpx.Request] = []
        answer = staticmethod(lambda req: httpx.Response(200, json={}))

    stand = Stand()

    def handle(req: httpx.Request) -> httpx.Response:
        stand.sent.append(req)
        return stand.answer(req)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))

    async def enter(self):
        return self.http if self.http is not None else client

    async def leave(self, *exc):
        return None

    monkeypatch.setattr(runner._own, "__aenter__", enter)
    monkeypatch.setattr(runner._own, "__aexit__", leave)
    return stand


async def _hubspot(auth_client, org_id: str) -> str:
    base = f"/api/orgs/{org_id}/connections"
    r = await auth_client.post(base, json={"connector": "hubspot"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert (await auth_client.put(f"{base}/{cid}/keys/test", json={"values": {"access_token": HUBSPOT_TOKEN}})).status_code == 200
    return cid


async def test_test_says_in_plain_words_what_happened_and_the_fix(auth_client, org_id, provider):
    cid = await _hubspot(auth_client, org_id)
    base = f"/api/orgs/{org_id}/connections/{cid}"
    r = await auth_client.get(f"/api/orgs/{org_id}/connections")
    card = next(c for c in r.json()["connections"] if c["id"] == cid)
    assert card["status"]["state"] == "needs_action" and "Not tested on Test yet." in card["status"]["reasons"]

    provider.answer = lambda req: httpx.Response(200, json={"results": []})
    r = await auth_client.post(f"{base}/test/test")
    assert r.status_code == 200, r.text
    assert r.json()["result"]["ok"] is True
    sent = provider.sent[-1]
    assert sent.url.host == "api.hubapi.com" and sent.headers["authorization"] == f"Bearer {HUBSPOT_TOKEN}"
    assert r.json()["status"]["state"] == "connected"
    assert HUBSPOT_TOKEN not in r.text, "a key never comes back, not in a test result either"

    provider.answer = lambda req: httpx.Response(403, json={"category": "MISSING_SCOPES", "message": "missing scopes"})
    r = await auth_client.post(f"{base}/test/test")
    result = r.json()["result"]
    assert result["ok"] is False
    assert result["said"] == "The HubSpot private app was not given this permission."
    assert "scopes" in result["fix"].lower()
    assert r.json()["status"]["state"] == "failing"


async def test_trying_an_action_gives_what_a_step_would_get(auth_client, org_id, provider):
    cid = await _hubspot(auth_client, org_id)
    provider.answer = lambda req: httpx.Response(201, json={"id": "901", "properties": {}})
    r = await auth_client.post(f"/api/orgs/{org_id}/connections/{cid}/actions/create_contact/try",
                               json={"side": "test", "inputs": {"email": "ana@clinic.test", "first_name": "Ana"}})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "status": 201, "outputs": {"contact_id": "901"}, "said": "", "fix": ""}
    body = json.loads(provider.sent[-1].content)
    assert body == {"properties": {"email": "ana@clinic.test", "firstname": "Ana"}}, "an input left empty is not sent"
    r = await auth_client.post(f"/api/orgs/{org_id}/connections/{cid}/actions/create_contact/try",
                               json={"side": "test", "inputs": {}})
    assert r.status_code == 400 and "Email" in r.json()["detail"]


async def test_a_provider_sign_in_keeps_its_tokens_as_fields_nobody_types(auth_client, org_id, provider, me):
    from services.connections import oauth
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "salesforce"})).json()["id"]
    r = await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"access_token": "typed"}})
    assert r.status_code == 400, "a token is never typed"
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {
        "client_id": "3MVG-consumer", "client_secret": "sf-secret"}})).status_code == 200

    r = await auth_client.post(f"{base}/{cid}/sign-in/live", json={"returnTo": ""})
    assert r.status_code == 200, r.text
    url = httpx.URL(r.json()["url"])
    assert url.host == "login.salesforce.com" and url.params["client_id"] == "3MVG-consumer"
    assert url.params["redirect_uri"] == oauth.redirect_uri() and url.params["scope"] == "api refresh_token"
    cookie = r.cookies.get("forge_connection_signin")
    assert cookie, "the browser that began it is remembered"

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "00D-access", "refresh_token": "5Aep-refresh",
                                             "instance_url": "https://acme.my.salesforce.com", "expires_in": 3600})
        return httpx.Response(200, json={"DailyApiRequests": {}})
    provider.answer = answer
    state = url.params["state"]
    r = await auth_client.get(f"{oauth.CALLBACK_PATH}?code=abc&state={state}", cookies={"forge_connection_signin": "other"})
    assert r.status_code == 400 and "another browser" in r.text
    r = await auth_client.get(f"{oauth.CALLBACK_PATH}?code=abc&state={state}", cookies={"forge_connection_signin": cookie})
    assert r.status_code == 200, r.text
    assert "00D-access" not in r.text and "5Aep" not in r.text
    test_call = provider.sent[-1]
    assert test_call.url.host == "acme.my.salesforce.com", "the address the sign-in gave is the one used"

    card = (await auth_client.get(f"{base}")).json()
    c = next(x for x in card["connections"] if x["id"] == cid)
    assert c["sides"]["live"]["signedIn"] is True
    assert "access_token" not in c["sides"]["live"]["fields"], "what a sign-in keeps is never shown, not even masked"
    from database import async_session
    from services.connections import store
    async with async_session() as db:
        keys = await store.keys_of(db, await store.get(db, uuid.UUID(org_id), cid), "live")
    assert keys["instance_url"] == "https://acme.my.salesforce.com" and keys["refresh_token"] == "5Aep-refresh"


async def test_provider_setup_lists_each_apps_return_addresses_and_counts_a_tick(auth_client, org_id, me, tmp_path, provider):
    pid = await _project(org_id, me, tmp_path, "setup1", email=False, google=True)
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "google"})).json()["id"]
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {
        "client_id": "123.apps.googleusercontent.com", "client_secret": "GOCSPX-x"}})).status_code == 200
    assert (await auth_client.put(f"/api/projects/{pid}/connections/sign_in:google", json={"live": cid})).status_code == 200
    items = (await auth_client.get(f"{base}/{cid}/setup")).json()["items"]
    redirects = next(i for i in items if i["id"] == "redirects")
    live = [v for v in redirects["values"] if v["side"] == "live"]
    assert live and all(v["value"].endswith("/api/auth/callback/google") for v in live)
    assert live[0]["app"] == "App setup1" and not live[0]["done"]

    # Google says plainly when it does not know an address.
    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth"})
        return httpx.Response(400, text="Error 400: redirect_uri_mismatch")
    provider.answer = answer
    items = (await auth_client.post(f"{base}/{cid}/setup/check", json={})).json()["items"]
    v = next(i for i in items if i["id"] == "redirects")["values"][0]
    assert v["check"]["ok"] is False and "does not know" in v["check"]["said"]

    r = await auth_client.put(f"{base}/{cid}/setup", json={"key": v["key"], "done": True})
    assert r.status_code == 200, r.text
    assert next(i for i in r.json()["items"] if i["id"] == "redirects")["values"][0]["done"] is True
    assert (await auth_client.put(f"{base}/{cid}/setup", json={"key": "made|up|x", "done": True})).status_code == 404


async def test_the_main_address_waits_for_a_sign_in_provider_that_does_not_know_it(auth_client, org_id, me, tmp_path, provider):
    from database import async_session
    from services.connections import address, setup, store
    pid = await _project(org_id, me, tmp_path, "move1", email=False, google=True)
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "google"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"client_id": "123.apps", "client_secret": "s"}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:google", json={"live": cid})

    calls = {"n": 0}

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth"})
        calls["n"] += 1
        return httpx.Response(400, text="redirect_uri_mismatch")
    provider.answer = answer
    sent_mail: list[tuple[str, str]] = []

    async def mail(to, template, ctx=None):
        sent_mail.append((to, template))
        return True
    import services.email_service as es
    orig = es.send_email
    es.send_email = mail
    try:
        out = await address.before_switch(tmp_path / "move1", "https://app.clinic.test", session_factory=async_session)
    finally:
        es.send_email = orig
    assert [w["value"] for w in out["waiting"]] == ["https://app.clinic.test/api/auth/callback/google"]
    assert sent_mail and sent_mail[0][1] == "connection_needs_action"

    # Once ticked on the connection's list, the move no longer waits for it.
    async with async_session() as db:
        row = await store.get(db, uuid.UUID(org_id), cid)
        setup.mark(row, setup.key_of("redirects", "live", "https://app.clinic.test/api/auth/callback/google"), done=True)
        await db.commit()
    out = await address.before_switch(tmp_path / "move1", "https://app.clinic.test", session_factory=async_session)
    assert out["waiting"] == []


async def test_the_domain_service_holds_the_switch_while_a_connection_waits(tmp_path, monkeypatch):
    from services.connections import address
    from services.deploy import domains as D

    async def waits(output_dir, new):
        return {"waiting": [{"connectionId": "c1", "connection": "Google", "where": "Google sign-in",
                             "value": f"{new}/api/auth/callback/google", "said": ""}], "moved": []}
    monkeypatch.setattr(address, "before_switch", waits)

    class Client:
        def __init__(self):
            self.changed = []

        async def list_env(self, pid):
            return [{"id": "e1", "key": "NEXTAUTH_URL", "value": "https://old.example.test", "target": ["production"]}]

        async def update_env(self, *a):
            self.changed.append(a)

        async def set_env(self, *a):
            self.changed.append(a)

        async def delete_env(self, *a):
            self.changed.append(a)

        async def latest_production_deployment(self, pid):
            raise AssertionError("no redeploy while waiting")

        async def redirect_project_domain(self, *a):
            raise AssertionError("nothing redirected while waiting")

    svc = D.DomainService.__new__(D.DomainService)
    client = Client()
    said: list[str] = []
    svc.client, svc.output_dir, svc.project_name = client, str(tmp_path), "move2"
    svc._tell = said.append
    monkeypatch.setattr(D.DomainService, "project_id", lambda self: _async("prj_1"))
    monkeypatch.setattr(D.DomainService, "main_address", lambda self: "https://app.clinic.test")
    monkeypatch.setattr(D.DomainService, "organisations_domain", lambda self: "")
    kept: dict = {}
    monkeypatch.setattr(D.DomainService, "_set_updating", lambda self, v: kept.update(v or {}))
    monkeypatch.setattr(D.DomainService, "now", lambda self: datetime.now(timezone.utc))
    out = await svc.follow()
    assert out["pinned"] == "https://old.example.test" and out["redeployed"] is False and out["waiting"]
    assert client.changed == [], "the live app keeps its address"
    assert kept["state"] == "waiting" and said and "stays at https://old.example.test" in said[0]


async def _async(v):
    return v


async def test_a_connection_is_tested_daily_and_a_new_failure_emails_the_admins_once(auth_client, org_id, provider, monkeypatch):
    from database import async_session
    from models.connection import Connection
    from services.connections import health
    cid = await _hubspot(auth_client, org_id)
    provider.answer = lambda req: httpx.Response(401, json={"message": "expired"})
    mails: list[dict] = []

    async def mail(to, template, ctx=None):
        mails.append({"to": to, "template": template, **(ctx or {})})
        return True
    monkeypatch.setattr("services.email_service.send_email", mail)
    assert await health.sweep(session_factory=async_session) >= 1
    assert [m["template"] for m in mails] == ["connection_failing"]
    assert mails[0]["said"] == "HubSpot refused the access token." and HUBSPOT_TOKEN not in json.dumps(mails)
    # Not due again within a day; and a second failure does not email again.
    assert await health.sweep(session_factory=async_session) == 0
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    await health.sweep(session_factory=async_session, now=later)
    assert len(mails) == 1
    async with async_session() as db:
        row = await db.get(Connection, uuid.UUID(cid))
        assert row.checks["test"]["ok"] is False


async def test_smith_points_the_app_at_a_connection_and_never_at_key_names(auth_client, org_id, me, tmp_path):
    from database import async_session
    from models.project import Project
    from services.connections import smith_link, store
    pid = await _project(org_id, me, tmp_path, "smith1", email=False)
    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(pid))
        out = await smith_link.link_async(db, project, "connect it to HubSpot", {})
        await db.commit()
    assert out["made"] == ["HubSpot"] and out["chose"] == [{"need": "system:hubspot", "connection": "HubSpot"}]
    assert "add its keys there" in out["lines"][0]
    async with async_session() as db:
        rows = await store.app_rows(db, uuid.UUID(pid))
        assert [r.need for r in rows] == ["system:hubspot"] and rows[0].test_connection_id == rows[0].live_connection_id
        project = await db.get(Project, uuid.UUID(pid))
        again = await smith_link.link_async(db, project, "connect it to HubSpot", {})
    assert again["made"] == [] and "already uses" in again["lines"][0]
    from services.blueprint.service import BlueprintService
    doc = BlueprintService.load(output_dir=str(tmp_path / "smith1")).doc
    assert "CONN_HUBSPOT" not in json.dumps(doc) and not doc.get("integrations"), "no key names are written"


async def test_sign_in_settings_read_the_connection_the_app_chose(auth_client, org_id, me, tmp_path):
    pid = await _project(org_id, me, tmp_path, "signin1", email=False, google=True)
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "google", "label": "Clinic Google"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"client_id": "123.apps", "client_secret": "s"}})
    from database import async_session
    from models.project import Project
    from services import sign_in_settings
    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(pid))
        before = await sign_in_settings.view(db, project)
    assert before["providers"][0]["status"] == "needs_keys" and before["providers"][0]["connection"] is None
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:google", json={"live": cid})
    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(pid))
        after = await sign_in_settings.view(db, project)
    p = after["providers"][0]
    assert p["keys"]["clientId"] == {"set": True, "from": "connection"} and p["status"] == "not_checked"
    assert p["connection"]["label"] == "Clinic Google"


def test_a_documentation_made_connector_never_calls_a_private_address():
    import asyncio

    from services.connections import connectors as C
    from services.connections import runner
    c = C.from_dict({"id": "custom-x-1", "name": "X", "base_url": "{{key.base}}", "auth": {"kind": "none"},
                     "fields": [{"name": "base", "label": "Address"}], "test": {"method": "GET", "path": "/ping"}})
    out = asyncio.run(runner.send(c, c.test, {"base": "http://169.254.169.254"}))
    assert out["ok"] is False and "not on the public internet" in out["said"]


def test_templates_fill_as_the_app_fills_them():
    from services.connections import runner
    filled = runner.fill({"n": "{{in.n}}", "s": "Hi {{in.name|or:there}}", "q": "{{in.q|soql}}", "empty": "{{in.none}}",
                          "list": [{"a": "{{in.none}}"}]}, {}, {"n": 3, "q": "O'Brien"})
    assert filled == {"n": 3, "s": "Hi there", "q": "O\\'Brien"}
    assert runner.token_due({"refresh_token": "r", "expires_at": str(int(time.time()) + 10)})
    assert not runner.token_due({"refresh_token": "r", "access_token": "a", "expires_at": str(int(time.time()) + 3600)})


async def test_microsoft_365_mail_test_names_the_mailbox_and_keeps_its_renewed_sign_in(provider):
    import base64

    from services.connections import checks
    from services.connections import connectors as C
    claims = base64.urlsafe_b64encode(json.dumps({"upn": "welcome@clinic.test"}).encode()).decode().rstrip("=")
    token = f"e30.{claims}.sig"

    def answer(req: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
        if form["grant_type"] == "client_credentials":
            return httpx.Response(200, json={"access_token": "app"})
        return httpx.Response(200, json={"access_token": token, "refresh_token": "new-refresh"})
    provider.answer = answer
    keys = {"MSGRAPH_TENANT_ID": "clinic.test", "MSGRAPH_CLIENT_ID": "id", "MSGRAPH_CLIENT_SECRET": "s",
            "MSGRAPH_REFRESH_TOKEN": "old-refresh", "FORGE_EMAIL_FROM": "info@clinic.test"}
    out = await checks.run(C.get("msgraph"), keys)
    assert out["ok"] is False and "welcome@clinic.test" in out["said"] and "info@clinic.test" in out["said"]
    assert out["refreshed"]["MSGRAPH_REFRESH_TOKEN"] == "new-refresh"
    out = await checks.run(C.get("msgraph"), {**keys, "FORGE_EMAIL_FROM": "Clinic <welcome@clinic.test>"})
    assert out["ok"] is True

    provider.answer = lambda req: httpx.Response(401, json={"error": "invalid_client",
                                                            "error_description": "AADSTS7000215: Invalid client secret provided."})
    out = await checks.run(C.get("msgraph"), keys)
    assert out["ok"] is False and out["said"] == "Microsoft refused the client secret."
