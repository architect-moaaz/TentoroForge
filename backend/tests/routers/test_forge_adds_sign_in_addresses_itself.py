"""Sign-in return addresses Forge adds itself (docs/plans/2026-12-19-connections.md):

- an organisation's own SAML identity provider is a connection like any other: its metadata typed once, the
  platform's SAML bridge registered with every app address that signs in with it (the client ID and secret it
  gives kept as fields nobody types), and the app reads its sign-in keys from the connection;
- Microsoft sign-in adds the apps' return addresses to the client's own app registration through Microsoft
  Graph, when the client has given the permission, and says which permission when not;
- an app's main address changes without waiting when Forge could add the new address itself.

No provider and no bridge is called: requests go to stand-ins.
"""
from __future__ import annotations

import json
import uuid

import httpx
import pytest

from tests.routers.test_a_connection_is_tested_signed_in_and_kept_working import _crypto, provider  # noqa: F401
from tests.routers.test_connections_keep_test_and_live_apart import me  # noqa: F401

pytestmark = pytest.mark.asyncio

METADATA = ('<EntityDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata" entityID="http://www.okta.com/exk1">'
            '<IDPSSODescriptor><SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
            'Location="https://corp.okta.test/app/sso/saml"/></IDPSSODescriptor></EntityDescriptor>')


async def _app(org_id: str, owner_id: str, root, short: str, entry: dict) -> str:
    from database import async_session
    from models.project import Project
    from services.blueprint.service import BlueprintService
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=f"App {short}", domain="care")
    svc.doc.setdefault("security", {}).setdefault("signIn", {})["sso"] = [entry]
    svc.save()
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=f"App {short}", output_dir=str(root / short)))
        await db.commit()
    return str(pid)


@pytest.fixture
def bridge(monkeypatch):
    """The platform's SAML bridge: what it was told, and a client ID per tenant and identity provider."""
    from services.sso import jackson_client
    monkeypatch.setenv("JACKSON_URL", "https://sso.forge.test")
    monkeypatch.setenv("JACKSON_API_KEY", "bridge-key")
    told: list[dict] = []

    def call(method, path, body, env=None):
        told.append(body)
        return {"clientID": f"jx-{body['tenant']}", "clientSecret": "bridge-secret"}
    monkeypatch.setattr(jackson_client, "_call", call)
    return told


async def test_a_saml_identity_provider_is_connected_once_and_the_bridge_allows_every_app(
        auth_client, org_id, me, tmp_path, provider, bridge):
    from database import async_session
    from models.project import Project
    from services.connections import store
    pid = await _app(org_id, me, tmp_path, "saml1", {"id": "corp", "name": "Corp", "provider": "saml", "kind": "saml"})
    base = f"/api/orgs/{org_id}/connections"
    r = await auth_client.get(base)
    assert any(c["id"] == "saml" for c in r.json()["connectors"]), "SAML is offered in Connect a system"
    cid = (await auth_client.post(base, json={"connector": "saml"})).json()["id"]
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"client_id": "typed"}})).status_code == 400, \
        "the bridge's client ID is obtained, never typed"
    assert (await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {
        "metadata_url": "https://corp.okta.test/app/exk1/sso/saml/metadata"}})).status_code == 200
    r = await auth_client.get(f"/api/projects/{pid}/connections")
    assert any(n["need"] == "sign_in:corp" for n in r.json()["needs"]), "a SAML entry is something the app connects for"
    assert (await auth_client.put(f"/api/projects/{pid}/connections/sign_in:corp", json={"live": cid})).status_code == 200

    provider.answer = lambda req: httpx.Response(200, text=METADATA)
    r = await auth_client.post(f"{base}/{cid}/test/live")
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["ok"] is True and "http://www.okta.com/exk1" in result["said"]
    told = bridge[-1]
    assert told["tenant"] == f"connection-{cid}-live" and told["metadataUrl"].endswith("/metadata")
    assert told["redirectUrl"] and all(u.endswith("/api/auth/callback/corp") for u in told["redirectUrl"])
    assert "bridge-secret" not in r.text

    async with async_session() as db:
        project = await db.get(Project, uuid.UUID(pid))
        env, _ = await store.env_for_app(db, project, "production")
    assert env["SSO_CORP_ISSUER"] == "https://sso.forge.test"
    assert env["SSO_CORP_CLIENT_ID"] == f"jx-connection-{cid}-live" and env["SSO_CORP_CLIENT_SECRET"] == "bridge-secret"

    items = (await auth_client.get(f"{base}/{cid}/setup")).json()["items"]
    sp = next(i for i in items if i["id"] == "saml_sp")
    assert len(sp["values"]) == 1, "one thing to do at the identity provider"
    assert {c["name"]: c["value"] for c in sp["values"][0]["copies"]}["ACS URL"] == "https://sso.forge.test/api/oauth/saml"
    redirects = next(i for i in items if i["id"] == "redirects")
    assert redirects["done"] is True, "the bridge allowing an address is its proof"

    # A second app pointed at it is allowed on the next Test, under the same registration.
    pid2 = await _app(org_id, me, tmp_path, "saml2", {"id": "corp", "name": "Corp", "provider": "saml", "kind": "saml"})
    await auth_client.put(f"/api/projects/{pid2}/connections/sign_in:corp", json={"live": cid})
    await auth_client.post(f"{base}/{cid}/test/live")
    assert bridge[-1]["tenant"] == f"connection-{cid}-live"
    assert any("saml2" in u for u in bridge[-1]["redirectUrl"]) and any("saml1" in u for u in bridge[-1]["redirectUrl"])


async def test_without_a_hosted_bridge_saml_says_so_and_nothing_is_kept(auth_client, org_id, me, tmp_path, provider, monkeypatch):
    monkeypatch.delenv("JACKSON_URL", raising=False)
    monkeypatch.delenv("JACKSON_API_KEY", raising=False)
    pid = await _app(org_id, me, tmp_path, "saml3", {"id": "corp", "name": "Corp", "provider": "saml", "kind": "saml"})
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "saml"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"metadata_xml": METADATA}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:corp", json={"live": cid})
    result = (await auth_client.post(f"{base}/{cid}/test/live")).json()["result"]
    assert result["ok"] is None and "does not host its SAML bridge" in result["said"]
    assert "JACKSON_URL" in result["fix"]


def _microsoft(app: dict, patched: list):
    """Microsoft: the app's own token, its registration, and the change Forge asks for."""
    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "graph-token"})
        if req.method == "GET" and "applications(appId=" in str(req.url):
            return app.get("get") or httpx.Response(200, json={"id": "obj-1", "web": {"redirectUris": ["https://old.clinic.test/cb"]}})
        if req.method == "PATCH":
            patched.append(json.loads(req.content))
            return httpx.Response(204)
        return httpx.Response(404)
    return answer


async def test_microsoft_sign_in_adds_the_apps_return_addresses_when_allowed(auth_client, org_id, me, tmp_path, provider):
    pid = await _app(org_id, me, tmp_path, "ms1", {"id": "microsoft", "name": "Microsoft", "provider": "microsoft", "kind": "oidc"})
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "microsoft"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {
        "issuer": "https://login.microsoftonline.com/clinic.test/v2.0", "client_id": "app-1", "client_secret": "ms-secret"}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:microsoft", json={"live": cid})
    items = (await auth_client.get(f"{base}/{cid}/setup")).json()["items"]
    redirects = next(i for i in items if i["id"] == "redirects")
    assert redirects["registerLabel"] == "Add them for me at Microsoft" and not redirects["done"]
    wanted = [v["value"] for v in redirects["values"] if v["side"] == "live"]

    patched: list = []
    provider.answer = _microsoft({}, patched)
    r = await auth_client.post(f"{base}/{cid}/setup/register")
    assert r.status_code == 200, r.text
    answer = r.json()["answers"][0]
    assert answer["ok"] is True and answer["side"] == "live"
    assert patched == [{"web": {"redirectUris": ["https://old.clinic.test/cb", *wanted]}}], "added, nothing removed"
    token_call = next(q for q in provider.sent if q.url.host == "login.microsoftonline.com")
    assert "/clinic.test/" in token_call.url.path and b"client_credentials" in token_call.content
    assert next(i for i in r.json()["items"] if i["id"] == "redirects")["done"] is True

    # Without the permission, Microsoft says 403 and the answer names what to grant.
    patched.clear()
    provider.answer = _microsoft({"get": httpx.Response(403, json={"error": {"message": "Insufficient privileges"}})}, patched)
    r = await auth_client.post(f"{base}/{cid}/setup/register")
    answer = r.json()["answers"][0]
    assert answer["ok"] is False and "Application.ReadWrite" in answer["fix"] and patched == []


async def test_microsoft_for_any_account_asks_for_the_directory_first(auth_client, org_id, me, tmp_path, provider):
    pid = await _app(org_id, me, tmp_path, "ms2", {"id": "microsoft", "name": "Microsoft", "provider": "microsoft", "kind": "oidc"})
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "microsoft"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {"client_id": "app-1", "client_secret": "s"}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:microsoft", json={"live": cid})
    answer = (await auth_client.post(f"{base}/{cid}/setup/register")).json()["answers"][0]
    assert answer["ok"] is False and "directory" in answer["said"] and provider.sent == []


async def test_the_main_address_moves_without_waiting_when_forge_adds_the_new_address(
        auth_client, org_id, me, tmp_path, provider, bridge):
    from database import async_session
    from services.connections import address
    new = "https://app.clinic.test"

    # Microsoft, with the permission granted.
    pid = await _app(org_id, me, tmp_path, "ms3", {"id": "microsoft", "name": "Microsoft", "provider": "microsoft", "kind": "oidc"})
    base = f"/api/orgs/{org_id}/connections"
    cid = (await auth_client.post(base, json={"connector": "microsoft"})).json()["id"]
    await auth_client.put(f"{base}/{cid}/keys/live", json={"values": {
        "issuer": "https://login.microsoftonline.com/clinic.test/v2.0", "client_id": "app-1", "client_secret": "s"}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:microsoft", json={"live": cid})
    patched: list = []
    provider.answer = _microsoft({}, patched)
    out = await address.before_switch(tmp_path / "ms3", new, session_factory=async_session)
    assert out["waiting"] == []
    assert f"{new}/api/auth/callback/microsoft" in patched[-1]["web"]["redirectUris"]

    # Its own SAML bridge: always.
    pid = await _app(org_id, me, tmp_path, "saml4", {"id": "corp", "name": "Corp", "provider": "saml", "kind": "saml"})
    sid = (await auth_client.post(base, json={"connector": "saml"})).json()["id"]
    await auth_client.put(f"{base}/{sid}/keys/live", json={"values": {"metadata_xml": METADATA}})
    await auth_client.put(f"/api/projects/{pid}/connections/sign_in:corp", json={"live": sid})
    out = await address.before_switch(tmp_path / "saml4", new, session_factory=async_session)
    assert out["waiting"] == []
    assert f"{new}/api/auth/callback/corp" in bridge[-1]["redirectUrl"] and bridge[-1]["rawMetadata"] == METADATA
