"""Continue with Microsoft, for anyone's Microsoft account, completes (DITANS, 2026-12-18).

The any-tenant issuer (`common` / `organizations` / `consumers`) publishes a
placeholder issuer, so its ID token is never checked and the person is read
from Microsoft's userinfo (`idToken: false`). But the sign-in asks for
`openid`, so Microsoft's token answer carries an ID token anyway, and the
library's plain OAuth path refuses any answer that does: "id_token detected in
the response". Every Microsoft sign-in ended on "You could not be signed in".

The code is now exchanged by the provider's own `token.request`, with the same
state and PKCE checks, and the ID token is set aside.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

AUTH = Path(__file__).resolve().parents[2] / "templates/app-foundation/src/auth.ts"


def test_the_any_tenant_provider_exchanges_its_own_code():
    src = AUTH.read_text()
    assert 'token: { request: anyTenantTokens as any }' in src
    entry = src[src.index("function ssoProvider"):src.index("function providers()")]
    # Only the any-tenant entry: one tenant's own issuer keeps the checked ID token.
    assert '...(anyTenant ? { userinfo: "https://graph.microsoft.com/oidc/userinfo", token: { request: anyTenantTokens as any } } : {})' in entry
    assert "idToken: !anyTenant" in entry


def _run(cases: list[dict]) -> list:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    src = AUTH.read_text()
    fn = src[src.index("export async function anyTenantTokens"):src.index("function ssoProvider")]
    fn = fn.replace("export async function", "async function")
    script = fn + f"""
const cases = {json.dumps(cases)};
const out = [];
for (const c of cases) {{
  const sent = [];
  const client = {{ grant: async (body) => {{ sent.push(body); return {{ access_token: "a", token_type: "Bearer", id_token: "x.y.z", scope: "openid email profile" }}; }} }};
  try {{
    const r = await anyTenantTokens({{ client, params: c.params, checks: c.checks, provider: {{ callbackUrl: "https://app.example/api/auth/callback/microsoft" }} }});
    out.push({{ ok: true, tokens: r.tokens, sent }});
  }} catch (e) {{ out.push({{ ok: false, error: String(e.message), sent }}); }}
}}
console.log(JSON.stringify(out));
"""
    r = subprocess.run([node, "--experimental-strip-types", "--input-type=module-typescript", "-e", script],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0 and "input-type" in r.stderr:
        pytest.skip("this node cannot run TypeScript")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_the_code_is_exchanged_with_its_checks_and_the_id_token_set_aside():
    good, wrong_state, refused, no_code = _run([
        {"params": {"code": "c1", "state": "s1"}, "checks": {"state": "s1", "code_verifier": "v1"}},
        {"params": {"code": "c1", "state": "other"}, "checks": {"state": "s1", "code_verifier": "v1"}},
        {"params": {"error": "access_denied", "error_description": "The user cancelled"}, "checks": {"state": "s1"}},
        {"params": {"state": "s1"}, "checks": {"state": "s1"}},
    ])
    assert good["ok"], good
    assert "id_token" not in good["tokens"] and good["tokens"]["access_token"] == "a"
    assert good["sent"] == [{"grant_type": "authorization_code", "code": "c1",
                             "redirect_uri": "https://app.example/api/auth/callback/microsoft", "code_verifier": "v1"}]
    assert not wrong_state["ok"] and wrong_state["sent"] == [], "a mismatched state never reaches Microsoft"
    assert not refused["ok"] and "The user cancelled" in refused["error"]
    assert not no_code["ok"] and no_code["sent"] == []
