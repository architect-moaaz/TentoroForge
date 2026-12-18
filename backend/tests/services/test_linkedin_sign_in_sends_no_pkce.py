"""Continue with LinkedIn sends no PKCE (DITANS, 2026-12-18).

LinkedIn documents PKCE for the native apps it has enabled it for. A web app
that sent a code_verifier with its client secret had the code refused at the
token endpoint: "invalid_client (Client authentication failed)", so every
LinkedIn sign-in ended on "You could not be signed in". LinkedIn now keeps the
state check only; every other provider keeps PKCE and state.
"""
from __future__ import annotations

from pathlib import Path

AUTH = Path(__file__).resolve().parents[2] / "templates/app-foundation/src/auth.ts"


def _provider_entry() -> str:
    src = AUTH.read_text()
    return src[src.index("function ssoProvider"):src.index("function providers()")]


def test_linkedin_keeps_the_state_check_only():
    entry = _provider_entry()
    assert 'checks: secretInBody ? ["state"] : ["pkce", "state"],' in entry
    # LinkedIn is told apart by its issuer's host, the same test that sends its secret in the body.
    assert "const secretInBody = /(^|\\.)linkedin\\.com$/.test(host);" in entry
    assert '...(secretInBody ? { client: { token_endpoint_auth_method: "client_secret_post" } } : {}),' in entry


def test_no_other_provider_loses_pkce():
    entry = _provider_entry()
    assert entry.count("checks:") == 1
    assert 'checks: ["state"]' not in entry
