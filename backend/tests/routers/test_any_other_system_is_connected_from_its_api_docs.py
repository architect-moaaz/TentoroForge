"""Add any other system (docs/plans/2026-12-19-connections.md, phase 3): a link to a system's API documentation
becomes a connector the analyst reviews, ticks actions of, and saves for the organisation.

What is held here:
- an OpenAPI description is read as it is: address, how requests are signed (a token, or a provider sign-in with
  only the scopes the ticked actions need), each operation's inputs, request and answers, a harmless test call;
- what the analyst says they want ranks the actions and marks them suggested;
- any other page is read by the model, and what it writes must still be a valid connector;
- a saved connector is offered to its own organisation only, until a platform super admin shares it;
- only admins propose, save and remove; only a super admin shares; a connector calling a private address is refused.
"""
from __future__ import annotations

import json
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app
from services.connections import connectors as C
from services.connections import custom

SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Acme CRM", "description": "Acme keeps your customers. It has more to say."},
    "servers": [{"url": "https://api.acme-crm.example/v1"}],
    "security": [{"token": []}],
    "components": {
        "securitySchemes": {"token": {"type": "http", "scheme": "bearer"}},
        "schemas": {
            "Contact": {"type": "object", "required": ["email"], "properties": {
                "id": {"type": "string", "readOnly": True},
                "email": {"type": "string", "format": "email"},
                "firstName": {"type": "string"},
                "score": {"type": "integer"},
                "stage": {"type": "string", "enum": ["lead", "customer"]}}},
        },
    },
    "paths": {
        "/me": {"get": {"operationId": "getMe", "summary": "Who am I", "responses": {"200": {"description": "ok"}}}},
        "/contacts": {
            "get": {"operationId": "listContacts", "summary": "List contacts",
                    "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {
                        "type": "array", "items": {"$ref": "#/components/schemas/Contact"}}}}}}},
            "post": {"operationId": "createContact", "summary": "Add a contact",
                     "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Contact"}}}},
                     "responses": {"201": {"description": "made", "content": {"application/json": {"schema": {
                         "$ref": "#/components/schemas/Contact"}}}}}},
        },
        "/contacts/{contactId}": {
            "delete": {"operationId": "deleteContact", "summary": "Remove a contact",
                       "parameters": [{"name": "contactId", "in": "path", "required": True, "schema": {"type": "string"}}],
                       "responses": {"204": {"description": "gone"}}},
        },
        "/invoices": {"post": {"operationId": "sendInvoice", "summary": "Send an invoice", "responses": {"200": {"description": "ok"}}}},
    },
}

OAUTH_SPEC = {**SPEC, "security": [{"oauth": ["contacts.read"]}],
              "components": {**SPEC["components"], "securitySchemes": {"oauth": {"type": "oauth2", "flows": {
                  "authorizationCode": {"authorizationUrl": "https://acme-crm.example/oauth/authorize",
                                        "tokenUrl": "https://acme-crm.example/oauth/token",
                                        "scopes": {"contacts.read": "read", "contacts.write": "write", "billing": "money"}}}}}},
              "paths": {**SPEC["paths"], "/contacts": {**SPEC["paths"]["/contacts"], "post": {
                  **SPEC["paths"]["/contacts"]["post"], "security": [{"oauth": ["contacts.write"]}]}}}}


@pytest.fixture(autouse=True)
def _public(monkeypatch):
    """No DNS in tests: the example addresses are public, the private ones are not."""
    from services.smith import web
    monkeypatch.setattr(web, "_public_host", lambda host: not (host in ("localhost",) or host.startswith(("10.", "127.", "192.168."))))
    yield
    C.set_custom([])


def test_an_openapi_description_becomes_a_connector():
    data, scopes, problems = custom.from_openapi(SPEC, "https://docs.acme-crm.example/openapi.json")
    assert problems == []
    assert data["base_url"] == "https://api.acme-crm.example/v1"
    assert data["auth"]["kind"] == "bearer" and data["auth"]["token"] == "api_token"
    assert [f["name"] for f in data["fields"]] == ["api_token"] and data["fields"][0]["secret"]
    assert data["does"] == "Acme keeps your customers."
    by = {a["id"]: a for a in data["actions"]}
    make = by["createcontact"]
    assert make["writes"] and make["request"]["method"] == "POST"
    # Read-only fields are not asked for; the required one first; a property keeps its own name in the body.
    assert [i["name"] for i in make["inputs"]] == ["email", "firstname", "score", "stage"]
    assert make["inputs"][0]["type"] == "email" and make["inputs"][0]["required"]
    assert make["inputs"][2]["type"] == "number" and make["inputs"][3]["options"] == ["lead", "customer"]
    assert make["request"]["body"] == {"email": "{{in.email}}", "firstName": "{{in.firstname}}",
                                       "score": "{{in.score}}", "stage": "{{in.stage}}"}
    assert ["id", "id"] in make["outputs"]
    gone = by["deletecontact"]
    assert gone["request"]["path"] == "/contacts/{{in.contactid|url}}"
    listing = by["listcontacts"]
    assert not listing["writes"] and listing["request"]["query"] == [["limit", "{{in.limit}}"]]
    assert ["email", "0.email"] in listing["outputs"]
    # The harmless test call: a GET needing nothing, the shortest address.
    assert data["test"]["path"] == "/me"
    connector = C.from_dict({**data, "id": "custom-acme-000001"})
    assert connector.action("createcontact").request.body["firstName"] == "{{in.firstname}}"
    assert scopes == {}


def test_a_provider_sign_in_asks_only_for_the_ticked_actions_scopes():
    data, scopes, _ = custom.from_openapi(OAUTH_SPEC, "https://docs.acme-crm.example/openapi.json")
    assert data["auth"]["kind"] == "oauth2"
    assert data["oauth"]["authorize_url"] == "https://acme-crm.example/oauth/authorize"
    assert set(data["oauth"]["scopes"]) == {"contacts.read", "contacts.write", "billing"}
    assert {f["name"] for f in data["fields"] if not f["obtained"]} == {"client_id", "client_secret"}
    assert {f["name"] for f in data["fields"] if f["obtained"]} >= {"access_token", "refresh_token"}
    assert scopes["createcontact"] == ("contacts.write",) and scopes["getme"] == ("contacts.read",)
    assert data["setup"][0]["id"] == "forge_redirect"


def test_what_the_analyst_wants_comes_first():
    data, _, _ = custom.from_openapi(SPEC, "https://docs.acme-crm.example/openapi.json")
    ranked = custom.rank(data["actions"], "add contacts when someone signs up")
    assert ranked[0]["id"] == "createcontact" and ranked[0]["suggested"]
    assert not next(a for a in ranked if a["id"] == "sendinvoice")["suggested"]
    assert all(not a["suggested"] for a in custom.rank(data["actions"], ""))


def test_a_page_that_links_its_openapi_file_on_the_same_site():
    html = """<html><body><div id="redoc"></div>
      <redoc spec-url="/specs/openapi.json"></redoc>
      <a href="https://elsewhere.example/openapi.json">mirror</a></body></html>"""
    links = custom._spec_links(html, "https://docs.acme-crm.example/reference")
    assert links == ["https://docs.acme-crm.example/specs/openapi.json"]
    assert custom._as_spec(json.dumps(SPEC).encode(), "application/json")["info"]["title"] == "Acme CRM"
    assert custom._as_spec(b"openapi: 3.0.0\ninfo: {title: Y}\npaths: {}\n", "text/yaml")["info"]["title"] == "Y"
    assert custom._as_spec(b"<html>nope</html>", "text/html") is None


@pytest.mark.asyncio
async def test_any_other_page_is_read_by_the_model_and_must_still_be_a_connector():
    said = json.dumps({
        "name": "Pager Thing", "does": "Pages people.", "base_url": "https://api.pager.example",
        "auth": {"kind": "header", "name": "X-Key", "token": "key"},
        "fields": [{"name": "key", "label": "API key", "secret": True, "required": True}],
        "test": {"method": "GET", "path": "/ping"},
        "actions": [{"id": "page", "name": "Page someone", "does": "Sends a page.",
                     "inputs": [{"name": "who", "label": "Who", "required": True}],
                     "request": {"method": "POST", "path": "/pages", "body": {"to": "{{in.who}}"}},
                     "outputs": [["page_id", "id"]]}],
        "errors": [{"match": "E_QUOTA", "said": "Out of pages this month.", "fix": "Buy more pages."}]})
    asked = {}

    async def ask(system, user):
        asked["user"] = user
        return "Here it is:\n" + said

    data, problems = await custom.from_page("Pager docs ...", "https://pager.example/docs", "page people", ask)
    assert "page people" in asked["user"] and "Pager docs" in asked["user"]
    assert data["serves"] == C.SYSTEM and data["origin"] == "custom"
    assert data["actions"][0]["writes"] is True
    assert any("model" in p for p in problems)
    assert C.from_dict({**data, "id": "custom-pager-000001"}).auth.name == "X-Key"

    async def nonsense(system, user):
        return "I cannot help with that."

    with pytest.raises(custom.CustomError):
        await custom.from_page("x", "https://pager.example/docs", "", nonsense)


# --------------------------------------------------------------------------- #
# Through the API
# --------------------------------------------------------------------------- #

async def _signup(email: str) -> tuple[AsyncClient, str]:
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await c.post("/api/auth/signup", json={"email": email, "name": email.split("@")[0], "password": "Testpass123"})
    assert r.status_code == 201, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c, (await c.get("/api/auth/me")).json()["id"]


async def _join(org_id: str, uid: str, role: str) -> None:
    from database import async_session
    from models.org import InviteStatus, OrgMember, OrgMemberRole
    async with async_session() as db:
        db.add(OrgMember(org_id=uuid.UUID(org_id), user_id=uuid.UUID(uid), role=OrgMemberRole(role),
                         invite_status=InviteStatus.accepted))
        await db.commit()


async def _new_org(name: str) -> str:
    from database import async_session
    from models.org import Organization
    async with async_session() as db:
        org = Organization(id=uuid.uuid4(), name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:6]}")
        db.add(org)
        await db.commit()
        return str(org.id)


@pytest_asyncio.fixture
async def member(org_id):
    c, uid = await _signup("custom-connector-member@example.com")
    await _join(org_id, uid, "member")
    try:
        yield c
    finally:
        await c.aclose()


@pytest.fixture
def docs(monkeypatch):
    def read(url):
        return url, SPEC, "", []
    monkeypatch.setattr(custom, "read", read)


async def _propose_and_save(client, org_id, actions=("createcontact",)):
    r = await client.post(f"/api/orgs/{org_id}/connectors/propose",
                          json={"docsUrl": "https://docs.acme-crm.example/openapi.json", "wanted": "add contacts"})
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["from"] == "openapi" and draft["card"]["name"] == "Acme CRM"
    assert draft["data"]["actions"]
    r = await client.post(f"/api/orgs/{org_id}/connectors",
                          json={"draftId": draft["id"], "data": draft["data"], "actions": list(actions)})
    assert r.status_code == 200, r.text
    return draft, r.json()


@pytest.mark.asyncio
async def test_a_saved_connector_is_its_organisations_until_shared(auth_client, org_id, member, docs):
    draft, saved = await _propose_and_save(auth_client, org_id)
    cid = saved["connectorId"]
    assert cid.startswith("custom-acme-crm-") and cid == draft["connectorId"]
    assert [a["id"] for a in saved["connector"]["actions"]] == ["createcontact"]

    # The organisation can connect it now, like any built-in system.
    assert cid in {c.id for c in C.available_to(org_id)}
    r = await auth_client.post(f"/api/orgs/{org_id}/connections", json={"connector": cid})
    assert r.status_code in (200, 201), r.text

    # Another organisation does not see it…
    other = await _new_org("Other")
    assert cid not in {c.id for c in C.available_to(other)}
    # …a member sees it listed but cannot propose, save or remove…
    seen = (await member.get(f"/api/orgs/{org_id}/connectors/custom")).json()["connectors"]
    assert [c["connectorId"] for c in seen] == [cid]
    r = await member.post(f"/api/orgs/{org_id}/connectors/propose", json={"docsUrl": "https://docs.acme-crm.example/x"})
    assert r.status_code == 403
    assert (await member.delete(f"/api/orgs/{org_id}/connectors/{saved['id']}")).status_code == 403
    # …and only a platform super admin shares it with everyone.
    assert (await auth_client.post(f"/api/orgs/{org_id}/connectors/{saved['id']}/share", json={"shared": True})).status_code == 403
    from database import async_session
    from models.auth import PlatformUser
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    async with async_session() as db:
        (await db.get(PlatformUser, uuid.UUID(me))).platform_role = "super_admin"
        await db.commit()
    r = await auth_client.post(f"/api/orgs/{org_id}/connectors/{saved['id']}/share", json={"shared": True})
    assert r.status_code == 200, r.text
    assert cid in {c.id for c in C.available_to(other)}

    # Removed: no longer offered anywhere.
    assert (await auth_client.delete(f"/api/orgs/{org_id}/connectors/{saved['id']}")).status_code == 200
    assert C.get(cid) is None


@pytest.mark.asyncio
async def test_nothing_ticked_or_a_private_address_is_refused(auth_client, org_id, docs):
    r = await auth_client.post(f"/api/orgs/{org_id}/connectors/propose",
                               json={"docsUrl": "https://docs.acme-crm.example/openapi.json"})
    draft = r.json()
    r = await auth_client.post(f"/api/orgs/{org_id}/connectors", json={"draftId": draft["id"], "data": draft["data"], "actions": []})
    assert r.status_code == 400 and "Tick" in r.json()["detail"]
    inside = {**draft["data"], "base_url": "http://192.168.1.10/api"}
    r = await auth_client.post(f"/api/orgs/{org_id}/connectors",
                               json={"draftId": draft["id"], "data": inside, "actions": ["createcontact"]})
    assert r.status_code == 400 and "public internet" in r.json()["detail"]
    # A draft is not offered to connect.
    assert C.get(draft["connectorId"]) is None


@pytest.mark.asyncio
async def test_load_offers_ready_connectors_by_organisation(org_id, docs):
    from database import async_session
    from models.custom_connector import CustomConnector
    data, _, _ = custom.from_openapi(SPEC, "https://docs.acme-crm.example/openapi.json")
    other = await _new_org("Elsewhere")
    async with async_session() as db:
        for org, cid, status, shared in ((org_id, "custom-a-000001", "ready", False), (other, "custom-b-000001", "ready", False),
                                         (other, "custom-c-000001", "ready", True), (org_id, "custom-d-000001", "draft", False)):
            db.add(CustomConnector(id=uuid.uuid4(), org_id=uuid.UUID(org), connector_id=cid, status=status, shared=shared,
                                   data={**data, "id": cid}))
        await db.commit()
        assert await custom.load(db) == 3
    mine = {c.id for c in C.available_to(org_id) if c.origin == "custom"}
    assert mine == {"custom-a-000001", "custom-c-000001"}


@pytest.mark.asyncio
async def test_a_saved_sign_in_asks_only_for_what_the_ticked_actions_need(auth_client, org_id, monkeypatch):
    monkeypatch.setattr(custom, "read", lambda url: (url, OAUTH_SPEC, "", []))
    draft, saved = await _propose_and_save(auth_client, org_id, actions=("createcontact",))
    assert {a["id"]: a.get("scopes") for a in draft["data"]["actions"]}["createcontact"] == ["contacts.write"]
    connector = C.get(saved["connectorId"])
    assert connector.oauth.scopes == ("contacts.write",)
    assert connector.errors and connector.errors[-1].said  # the generic network and HTTP words are always there
