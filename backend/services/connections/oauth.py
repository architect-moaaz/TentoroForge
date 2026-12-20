"""Sign in at the provider, for connectors that connect that way (`Connector.oauth`): Microsoft 365, Google
Calendar, Salesforce, DocuSign, Microsoft 365 mail, and documentation-made connectors with an OAuth sign-in.

The organisation's admin presses "Sign in" on one side of a connection. `start` sends the browser to the
provider with the client ID saved on that side and a signed, short-lived state naming the connection, the side,
the person and the browser; the provider sends the browser back to `CALLBACK_PATH` with a code; `finish` trades it
(with the client secret) for tokens, reads the account where the connector says to (DocuSign's account and its
address), keeps them in the connection as fields nobody types, and tests the connection.

The return address is Forge's own and fixed, shown under Provider setup to register at the provider.
Nothing here logs or returns a token.
"""
from __future__ import annotations

import os
import secrets
import time
import uuid
from typing import Any
from urllib.parse import urlencode

from services.connections import connectors as C
from services.connections import runner

CALLBACK_PATH = "/api/connections/oauth/callback"
_STATE_TYPE = "connection_signin"
_STATE_TTL_S = 600


class SignInError(RuntimeError):
    pass


def redirect_uri() -> str:
    configured = (os.environ.get("FORGE_CONNECTIONS_REDIRECT_URI") or "").strip()
    if configured:
        return configured
    from config import FORGE_PUBLIC_URL
    return f"{FORGE_PUBLIC_URL.rstrip('/')}{CALLBACK_PATH}"


def make_state(*, connection_id: Any, side: str, org_id: Any, user_id: Any, browser: str, return_to: str = "") -> str:
    import jwt

    from config import JWT_ALGORITHM, SECRET_KEY
    now = int(time.time())
    return jwt.encode({"type": _STATE_TYPE, "c": str(connection_id), "s": side, "org": str(org_id), "sub": str(user_id),
                       "b": browser, "ret": return_to, "n": secrets.token_urlsafe(10), "iat": now, "exp": now + _STATE_TTL_S},
                      SECRET_KEY, algorithm=JWT_ALGORITHM)


def read_state(state: str) -> dict[str, str]:
    import jwt

    from config import JWT_ALGORITHM, SECRET_KEY
    try:
        p = jwt.decode(state or "", SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise SignInError("The sign-in took too long. Press “Sign in” again.") from exc
    except jwt.PyJWTError as exc:
        raise SignInError("The sign-in came back with a state Forge did not issue.") from exc
    if p.get("type") != _STATE_TYPE or not p.get("c") or not p.get("sub"):
        raise SignInError("The sign-in came back with a state Forge did not issue.")
    return {"connection_id": str(p["c"]), "side": str(p.get("s") or "live"), "org_id": str(p.get("org") or ""),
            "user_id": str(p["sub"]), "browser": str(p.get("b") or ""), "return_to": str(p.get("ret") or "")}


def authorize_url(connector: C.Connector, keys: dict[str, str], state: str) -> str:
    o = connector.oauth
    if o is None:
        raise SignInError(f"{connector.name} is connected with keys, not a sign-in.")
    cid = keys.get(o.client_id_field, "")
    if not cid or not keys.get(o.client_secret_field):
        raise SignInError(f"Save the {connector.field(o.client_id_field).label if connector.field(o.client_id_field) else 'client ID'} "
                          "and the secret on this side first: the sign-in goes through the app you registered.")
    params = {"client_id": cid, "redirect_uri": redirect_uri(), "response_type": "code", "state": state,
              **({"scope": " ".join(o.scopes)} if o.scopes else {}), **dict(o.params)}
    base = runner.fill(o.authorize_url, keys)
    return base + ("&" if "?" in base else "?") + urlencode(params)


async def finish(connector: C.Connector, keys: dict[str, str], code: str, http: Any = None) -> dict[str, str]:
    """The fields to keep from a sign-in. Raises SignInError in plain words."""
    got, err = await runner.token_request(connector, keys, {"grant_type": "authorization_code", "code": code,
                                                            "redirect_uri": redirect_uri()}, http)
    if err:
        raise SignInError(err["said"] + (f" {err['fix']}" if err.get("fix") else ""))
    values = dict(got or {})
    o = connector.oauth
    if o and o.account_url:
        import httpx
        async with runner._own(http) as c:
            try:
                r = await c.get(runner.fill(o.account_url, {**keys, **values}),
                                headers={"Authorization": f"Bearer {values.get('access_token', '')}", "Accept": "application/json"})
                body = r.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise SignInError(f"Signed in, but {connector.name} did not say which account ({type(exc).__name__}).") from exc
        names = {f.name for f in connector.fields}
        for field, path in o.account:
            v = runner.pick(body, path)
            if v not in (None, "") and field in names:
                values[field] = str(v)
    return values


def signed_in(connector: C.Connector, fields: set[str]) -> bool:
    """Whether a side holds what a sign-in leaves (names only)."""
    if connector.oauth is None:
        return True
    return connector.oauth.field_for("refresh_token") in fields or connector.oauth.field_for("access_token") in fields


__all__ = ["CALLBACK_PATH", "SignInError", "authorize_url", "finish", "make_state", "read_state", "redirect_uri", "signed_in"]
