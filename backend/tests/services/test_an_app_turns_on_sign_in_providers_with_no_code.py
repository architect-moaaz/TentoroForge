"""An owner turns on Google, Microsoft, LinkedIn, Okta, OpenID Connect or SAML
sign-in for one app with no code — from App settings → Sign-in or by asking
Smith, through the same seams (2026-12-18).

- `microsoft` and `linkedin` are provider words of their own (`entra` stays
  valid), and an entry can say the role a person it makes starts with.
- The keys are the APP's own (`signin:<short id>`): one app's never reach
  another app of the organisation, locally or published, and an app whose
  keys live on the organisation's Integrations page (DITANS) keeps them.
- The connection check proves a client with no person: `invalid_grant` is
  accepted, `invalid_client` / `unauthorized_client` refused.
- Smith knows LinkedIn and Microsoft's other words, gives the real redirect
  addresses, removes a provider and says who may sign up and as what.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
import respx

from services.blueprint.service import BlueprintService
from services.smith import sign_in_change, sign_in_connect

SECRET = "s3cr3t-" + "value-never-shown"


@pytest.fixture(autouse=True)
def _crypto(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-master-secret-that-is-long-enough-1234567890")


def _svc(tmp_path, short="abcd1234"):
    root = tmp_path / short
    root.mkdir(parents=True, exist_ok=True)
    s = BlueprintService.create(output_dir=root, app_id="a", name="Ledger", domain="finance")
    s.doc["roles"] = [{"id": "ROLE-001", "name": "Accountant", "status": "APPROVED"},
                      {"id": "ROLE-002", "name": "Viewer", "status": "APPROVED"}]
    s.save()
    return s


def _doc(svc) -> dict:
    return BlueprintService.load(output_dir=svc.output_dir).doc


# --- the contract --------------------------------------------------------------------------------------------------

def test_microsoft_and_linkedin_are_providers_and_an_entry_says_its_starting_role(tmp_path):
    svc = _svc(tmp_path)
    svc.doc.setdefault("security", {})["signIn"] = {"password": True, "magicLink": False, "sso": [
        {"id": "microsoft", "name": "Microsoft", "kind": "oidc", "provider": "microsoft", "domains": [],
         "provisioning": "just_in_time", "signUpRole": "ROLE-002"},
        {"id": "linkedin", "name": "LinkedIn", "kind": "oidc", "provider": "linkedin", "domains": [], "provisioning": "invite_only"},
        {"id": "entra", "name": "Old Microsoft", "kind": "oidc", "provider": "entra", "domains": [], "provisioning": "invite_only"}]}
    svc.validate()
    from services.blueprint.projection import sign_in_policy
    pol = sign_in_policy(svc.doc)
    assert pol["sso"][0]["signUpRole"] == "Viewer", "by role NAME, as the session carries it"
    assert "signUpRole" not in pol["sso"][1], "absent when not said: old apps project what they always did"
    svc.doc["security"]["signIn"]["sso"][1]["provider"] = "facebook"
    with pytest.raises(Exception):
        svc.validate()


def test_the_contract_check_reads_the_starting_role():
    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, InvalidSignIn, check_sign_in
    doc = {"roles": [{"id": "ROLE-001", "name": "Viewer"}], "integrations": [
        {"id": "INT-001", "kind": "auth", "serves": "sign_in", "provider": "google",
         "secretRefs": ["SSO_GOOGLE_ISSUER", "SSO_GOOGLE_CLIENT_ID", "SSO_GOOGLE_CLIENT_SECRET"]}]}

    def result(entry):
        return AgentResult(task_id="T", agent="security", proposals=[ArtifactProposal(
            section="security", natural_key="security", body={"signIn": {"sso": [entry]}})])
    base = {"id": "google", "name": "Google", "provider": "google", "integration": "INT-001", "provisioning": "just_in_time"}
    check_sign_in(result({**base, "signUpRole": "ROLE-001"}), doc)  # a starting role is a role for the people it makes
    with pytest.raises(InvalidSignIn):
        check_sign_in(result({**base, "signUpRole": "ROLE-404"}), doc)


# --- the app's own keys ----------------------------------------------------------------------------------------------

def _row(provider, key, value):
    from services.platform_integrations_crypto import encrypt
    ct, iv = encrypt(provider, value)
    return SimpleNamespace(provider=provider, key=key, value_ct=ct, value_iv=iv, org_id=None)


class _DB:
    """`execute(select(PlatformIntegration | PlatformMcpServer))` → rows."""

    def __init__(self, rows):
        self.rows = rows

    async def execute(self, query):
        entity = (query.column_descriptions or [{}])[0].get("entity")
        rows = [] if getattr(entity, "__name__", "") == "PlatformMcpServer" else self.rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def test_an_apps_own_keys_win_by_entry_and_another_apps_are_never_read():
    from services.sign_in_keys import overlay, scope_for, split_rows
    rows = [_row("app:google-sign-in", "SSO_GOOGLE_CLIENT_ID", "org-id"),
            _row("app:google-sign-in", "SSO_GOOGLE_CLIENT_SECRET", "org-secret"),
            _row(scope_for("aaaa1111"), "SSO_GOOGLE_CLIENT_ID", "a-id"),
            _row(scope_for("bbbb2222"), "SSO_GOOGLE_CLIENT_ID", "b-id")]
    org, own = split_rows(rows, scope_for("aaaa1111"))
    assert [r.key for r in org] == ["SSO_GOOGLE_CLIENT_ID", "SSO_GOOGLE_CLIENT_SECRET"] and len(own) == 1
    assert overlay({"SSO_GOOGLE_CLIENT_ID": "org-id", "SSO_GOOGLE_CLIENT_SECRET": "org-secret", "RESEND_API_KEY": "r"},
                   {"SSO_GOOGLE_CLIENT_ID": "a-id"}) == {"SSO_GOOGLE_CLIENT_ID": "a-id", "RESEND_API_KEY": "r"}, \
        "the app's own Google client is never mixed with the organisation's Google secret"
    org, own = split_rows(rows, None)
    assert own == [] and all(not r.provider.startswith("signin:") for r in org)


def _blueprint_with(tmp_path, short, entries):
    svc = _svc(tmp_path, short)
    svc.doc.setdefault("security", {})["signIn"] = {"password": True, "magicLink": False, "sso": entries}
    svc.save()
    return tmp_path / short


@pytest.mark.asyncio
async def test_the_preview_gets_its_own_keys_and_never_another_apps(tmp_path):
    from services.env_writer import write_env_local_from_platform
    from services.sign_in_keys import scope_for
    google = [{"id": "google", "name": "Google", "kind": "oidc", "provider": "google", "domains": [], "provisioning": "invite_only"}]
    a = _blueprint_with(tmp_path, "aaaa1111", google)
    b = _blueprint_with(tmp_path, "bbbb2222", google)
    rows = [_row(scope_for("aaaa1111"), "SSO_GOOGLE_CLIENT_ID", "a-client"),
            _row(scope_for("aaaa1111"), "SSO_GOOGLE_CLIENT_SECRET", "a-" + SECRET)]
    await write_env_local_from_platform(a, uuid.uuid4(), _DB(rows), scope=scope_for("aaaa1111"))
    await write_env_local_from_platform(b, uuid.uuid4(), _DB(rows), scope=scope_for("bbbb2222"))
    assert "SSO_GOOGLE_CLIENT_ID=a-client" in (a / ".env.local").read_text()
    assert "a-client" not in (b / ".env.local").read_text() if (b / ".env.local").exists() else True, "no leak"
    # Unknown which app it is: only the organisation's rows.
    c = _blueprint_with(tmp_path, "cccc3333", google)
    await write_env_local_from_platform(c, uuid.uuid4(), _DB(rows))
    assert not (c / ".env.local").exists() or "a-client" not in (c / ".env.local").read_text()


@pytest.mark.asyncio
async def test_a_publish_carries_the_apps_own_keys_and_ditans_org_keys_unchanged():
    from routers.deployments import _collect_integrations
    from services.sign_in_keys import scope_for
    ditans = [_row("app:microsoft-sign-in", "SSO_MICROSOFT_CLIENT_ID", "ms-id"),
              _row("app:microsoft-sign-in", "SSO_MICROSOFT_CLIENT_SECRET", "ms-secret"),
              _row("app:linked-in-sign-in", "SSO_LINKEDIN_ISSUER", "https://www.linkedin.com/oauth"),
              _row("app:linked-in-sign-in", "SSO_LINKEDIN_CLIENT_ID", "li-id")]
    other_app = [_row(scope_for("zzzz9999"), "SSO_MICROSOFT_CLIENT_ID", "someone-elses-id")]
    got = await _collect_integrations(uuid.uuid4(), _DB(ditans + other_app), "wzml1sa6")
    assert got == {"SSO_MICROSOFT_CLIENT_ID": "ms-id", "SSO_MICROSOFT_CLIENT_SECRET": "ms-secret",
                   "SSO_LINKEDIN_ISSUER": "https://www.linkedin.com/oauth", "SSO_LINKEDIN_CLIENT_ID": "li-id"}
    mine = [_row(scope_for("wzml1sa6"), "SSO_MICROSOFT_CLIENT_ID", "own-id")]
    got = await _collect_integrations(uuid.uuid4(), _DB(ditans + other_app + mine), "wzml1sa6")
    assert got["SSO_MICROSOFT_CLIENT_ID"] == "own-id" and "SSO_MICROSOFT_CLIENT_SECRET" not in got, "by entry"
    assert got["SSO_LINKEDIN_CLIENT_ID"] == "li-id", "an entry with none of its own reads the organisation's"
    assert (await _collect_integrations(uuid.uuid4(), _DB(other_app)))  == {}, "no app named: no app's own keys"


# --- Smith ----------------------------------------------------------------------------------------------------------

def test_smith_knows_linkedin_and_microsofts_other_words():
    for said in ("let people log in with Outlook", "sign in with Office 365", "sso through Microsoft Entra"):
        assert sign_in_connect.service_for(said).provider == "microsoft", said
    assert sign_in_connect.service_for("let people sign in with LinkedIn").provider == "linkedin"
    assert sign_in_connect.service_named("entra").fixed_issuer == sign_in_connect.MICROSOFT_ISSUER
    assert "Microsoft Entra ID" not in sign_in_connect.CHOICES, "the older word is never offered"
    from services.smith.connect_service import providers_of
    assert {"microsoft", "linkedin", "entra"} <= set(providers_of("sign_in")), "entra rows still pass the contract"


def test_smiths_reply_gives_every_redirect_address(tmp_path):
    svc = _svc(tmp_path, "ledg1234")
    svc.doc["deployment"] = {"domains": [{"name": "ledger.acme.com", "main": True, "status": "live", "kind": "subdomain"},
                                         {"name": "books.acme.com", "status": "waiting", "kind": "subdomain"}]}
    svc.save()
    out = sign_in_connect.connect(svc, service="let people sign in with LinkedIn", output_dir=str(tmp_path / "ledg1234"))
    said = sign_in_connect.summarise(out)
    assert out["entry"] == "linkedin" and out["provider"] == "linkedin"
    assert "Test: `https://ledg1234-test.vercel.app/api/auth/callback/linkedin`" in said
    assert "Live: `https://ledger.acme.com/api/auth/callback/linkedin`" in said
    assert "`https://books.acme.com/api/auth/callback/linkedin`" in said and "not live yet" in said
    assert "App settings → Sign-in" in said and "<the application's address>" not in said
    assert out["missing"] == ["SSO_LINKEDIN_CLIENT_ID", "SSO_LINKEDIN_CLIENT_SECRET"], "LinkedIn's issuer is its own"


def test_smith_removes_a_provider_and_says_who_may_sign_up(tmp_path):
    svc = _svc(tmp_path)
    sign_in_connect.connect(svc, service="sign in with Google")
    sign_in_connect.connect(svc, service="sign in with LinkedIn")
    out = sign_in_change.set_sign_up_rule(svc, "", change="new people who sign in with Google start as a Viewer")
    google = sign_in_change.entry_named(_doc(svc)["security"]["signIn"], "google")
    assert out["applied"] and google["provisioning"] == "just_in_time" and google["signUpRole"] == "ROLE-002"
    out = sign_in_change.set_sign_up_rule(svc, "", change="only invited people may sign in with Google")
    google = sign_in_change.entry_named(_doc(svc)["security"]["signIn"], "google")
    assert out["applied"] and google["provisioning"] == "invite_only"
    out = sign_in_change.set_sign_up_rule(svc, "", change="new people start as a Wizard")
    assert not out["applied"] and "Which provider" in out["reason"]
    out = sign_in_change.remove_sign_in_provider(svc, "", change="stop offering LinkedIn sign-in")
    doc = _doc(svc)
    assert out["applied"] and [e["id"] for e in doc["security"]["signIn"]["sso"]] == ["google"]
    retired = [r for r in doc["integrations"] if r["provider"] == "linkedin"]
    assert retired and retired[0]["status"] == "DEPRECATED", "kept in the history, not offered"
    # the only way in is never removed
    sign_in_change.set_sign_in_method(svc, "", change="turn passwords off")
    out = sign_in_change.remove_sign_in_provider(svc, "", change="remove the Google sign-in")
    assert not out["applied"] and "only way in" in out["reason"]


def test_the_seams_refuse_in_words(tmp_path):
    svc = _svc(tmp_path)
    sign_in_connect.connect(svc, provider="okta")
    with pytest.raises(sign_in_change.SignInRefused, match="starts as"):
        sign_in_change.edit_entry(svc, "okta", provisioning="just_in_time")
    with pytest.raises(sign_in_change.SignInRefused, match="not an email domain"):
        sign_in_change.edit_entry(svc, "okta", domains=["not a domain"])
    out = sign_in_change.edit_entry(svc, "okta", provisioning="just_in_time", sign_up_role="Accountant",
                                    domains=["@Acme.com"], role_map={"Finance": "Accountant"})
    e = _doc(svc)["security"]["signIn"]["sso"][0]
    assert e["domains"] == ["acme.com"] and e["signUpRole"] == "ROLE-001" and e["roleFrom"]["map"] == {"Finance": "ROLE-001"}
    assert "Okta" in out["said"]
    assert _doc(svc)["changeHistory"][-1]["userRequest"] == "" or _doc(svc)["version"] >= 2, "each change is a version"


# --- the check ------------------------------------------------------------------------------------------------------

ISSUER = "https://id.acme.test"


def _discovery(mock, methods=None):
    mock.get(f"{ISSUER}/.well-known/openid-configuration").respond(200, json={
        "issuer": ISSUER, "token_endpoint": f"{ISSUER}/token",
        **({"token_endpoint_auth_methods_supported": methods} if methods else {})})


@pytest.mark.asyncio
@pytest.mark.parametrize("error, ok", [("invalid_grant", True), ("invalid_client", False), ("unauthorized_client", False),
                                       ("invalid_request", None)])
async def test_the_check_reads_how_the_token_endpoint_refuses_a_code_that_cannot_be_right(error, ok):
    from services.sign_in_settings import CHECK_CODE, check_oidc
    with respx.mock(assert_all_called=False) as mock:
        _discovery(mock)
        token = mock.post(f"{ISSUER}/token").respond(400, json={"error": error, "error_description": "words\r\nTrace ID: 1"})
        async with httpx.AsyncClient() as http:
            out = await check_oidc(name="Acme ID", issuer=ISSUER, client_id="cid", client_secret=SECRET,
                                   redirect_uri="https://app.test/api/auth/callback/acme", http=http)
    assert out["ok"] is ok, out
    sent = token.calls[0].request
    assert CHECK_CODE in sent.content.decode() and sent.headers["authorization"].startswith("Basic ")
    assert SECRET not in out["said"] and "Trace ID" not in out["said"]


@pytest.mark.asyncio
async def test_linkedin_is_checked_with_the_secret_in_the_body_and_a_bad_issuer_is_said():
    from services.sign_in_settings import check_oidc
    with respx.mock(assert_all_called=False) as mock:
        _discovery(mock)
        token = mock.post(f"{ISSUER}/token").respond(400, json={"error": "invalid_grant"})
        mock.get("https://nothing.test/.well-known/openid-configuration").respond(404)
        async with httpx.AsyncClient() as http:
            out = await check_oidc(name="LinkedIn", issuer=ISSUER, client_id="cid", client_secret=SECRET,
                                   redirect_uri="https://a/cb", secret_in_body=True, http=http)
            bad = await check_oidc(name="X", issuer="https://nothing.test", client_id="c", client_secret="s",
                                   redirect_uri="https://a/cb", http=http)
    assert out["ok"] is True and "client_secret=" in token.calls[0].request.content.decode()
    assert "authorization" not in token.calls[0].request.headers
    assert bad["ok"] is False and "did not answer as a sign-in service" in bad["said"]


@pytest.mark.asyncio
async def test_a_single_tenant_microsoft_app_on_the_common_issuer_is_told_to_give_its_tenant():
    from services.sign_in_settings import check_oidc
    with respx.mock(assert_all_called=False) as mock:
        _discovery(mock)
        mock.post(f"{ISSUER}/token").respond(400, json={
            "error": "invalid_request", "error_description": "AADSTS50194: Application is not configured as a multi-tenant application."})
        async with httpx.AsyncClient() as http:
            out = await check_oidc(name="Microsoft", issuer=ISSUER, client_id="c", client_secret="s", redirect_uri="https://a/cb", http=http)
    assert out["ok"] is False and "tenant ID" in out["said"]


def test_the_saml_bridge_hears_every_redirect():
    from services.sso import jackson_client
    body = jackson_client.connection_body("p", "https://a-test.vercel.app", "corp", metadata_url="https://idp/m",
                                          more_redirects=["https://a.vercel.app/api/auth/callback/corp"])
    assert body["redirectUrl"] == ["https://a-test.vercel.app/api/auth/callback/corp", "https://a.vercel.app/api/auth/callback/corp"]


def test_the_verbs_are_smiths():
    from services.smith.capabilities import GROUPS
    from services.smith.verbs import REQUIRED_BY_VERB, VERB_EXAMPLES, VERB_HELP
    from services.smith4.verbs import PERFORM
    for v in ("remove_sign_in_provider", "set_sign_up_rule"):
        assert v in REQUIRED_BY_VERB and v in VERB_HELP and v in VERB_EXAMPLES and v in PERFORM
        assert any(v in g[2] for g in GROUPS)
    text = json.dumps([VERB_HELP["remove_sign_in_provider"], VERB_HELP["set_sign_up_rule"]]).lower()
    assert "ditans" not in text and "candidate" not in text, "neutral words, no one app's"
