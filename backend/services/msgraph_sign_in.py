"""Sign in with Microsoft: one mailbox an organisation's apps send email as.

WHY A SIGNED-IN MAILBOX. The first way the apps send through Microsoft 365 is
the application's own sign-in with the application permission Mail.Send, which
only a Global Administrator can consent to. A Microsoft 365 resold by GoDaddy
(and by other resellers) keeps Global Administrator for the reseller's own
service principals ("Partner Center Web App", "Support"): the customer's own
administrator is refused with "consent for application permissions can only be
performed by an administrator", whatever roles they hold. The delegated
permission Mail.Send ("Send mail as a user") needs no administrator: the
mailbox's owner consents for themselves, and the app sends as that mailbox.

THE FLOW. An organisation administrator presses "Sign in with Microsoft" on
the Microsoft 365 (Outlook API) card. `authorize_url` sends the browser to the
organisation's own tenant with its own Entra application (tenant and client id
from Settings → Integrations) and a signed ``state`` naming the organisation
and the person; Microsoft calls `CALLBACK_PATH` with a code; `exchange` trades
it, with the organisation's client secret, for a refresh token; `save` seals it
into `platform_integrations` as `MSGRAPH_REFRESH_TOKEN`, with the time it was
issued (`MSGRAPH_REFRESH_TOKEN_ISSUED_AT`), exactly as a key typed on the card
would be. The apps receive it like every other key: `.env.local` at once, a
published app at its next publish.

THE CALLBACK ADDRESS must be registered on the Entra application as a Web
redirect URI, so it is fixed and shown on the card: `MSGRAPH_OAUTH_REDIRECT_URI`
when set, else Forge's public address (`FORGE_PUBLIC_URL`) plus the path.

NOTHING HERE LOGS OR RETURNS A TOKEN. Errors carry Microsoft's error code and
the first line of its description; the page says which mailbox signed in.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

PROVIDER = "msgraph"
#: Exactly what the apps refresh with (`workflows/msgraph-mail.ts`): a refresh
#: token, and sending as the signed-in mailbox. Nothing that reads mail.
SCOPE = "offline_access https://graph.microsoft.com/Mail.Send"
CALLBACK_PATH = "/api/integrations/msgraph/oauth/callback"
REDIRECT_URI_ENV = "MSGRAPH_OAUTH_REDIRECT_URI"
REFRESH_KEY = "MSGRAPH_REFRESH_TOKEN"
ISSUED_KEY = "MSGRAPH_REFRESH_TOKEN_ISSUED_AT"
#: What the sign-in needs set on the card before it can start.
NEEDED = ("MSGRAPH_TENANT_ID", "MSGRAPH_CLIENT_ID", "MSGRAPH_CLIENT_SECRET")
_STATE_TYPE = "msgraph_signin"
_STATE_TTL_S = 600


class MsGraphSignInError(RuntimeError):
    """The sign-in could not finish. The message is safe to show; it holds no token."""


@dataclass(frozen=True)
class SignedIn:
    refresh_token: str
    mailbox: str
    issued_at: datetime

    def __repr__(self) -> str:  # never the token
        return f"SignedIn(mailbox={self.mailbox!r}, issued_at={self.issued_at!r})"


def address_of(sender: str) -> str:
    """`Name <a@b.com>` or `a@b.com` → `a@b.com`, as the app reads FORGE_EMAIL_FROM."""
    import re

    s = str(sender or "").strip()
    m = re.match(r"^(.*?)<\s*([^<>\s]+@[^<>\s]+)\s*>\s*$", s)
    return m.group(2) if m else s


def _login_base() -> str:
    return (os.environ.get("MSGRAPH_LOGIN_BASE") or "https://login.microsoftonline.com").rstrip("/")


def redirect_uri() -> str:
    """The address Microsoft sends the browser back to — the one the
    administrator registers on their Entra application."""
    configured = (os.environ.get(REDIRECT_URI_ENV) or "").strip()
    if configured:
        return configured
    from config import FORGE_PUBLIC_URL

    return f"{FORGE_PUBLIC_URL.rstrip('/')}{CALLBACK_PATH}"


# --------------------------------------------------------------------------- #
# The state: which organisation, who asked, and the browser that asked
# --------------------------------------------------------------------------- #

def make_state(org_id: uuid.UUID | str, user_id: uuid.UUID | str, *, return_to: str = "",
               popup: bool = False, browser: str = "") -> str:
    """Signed and short-lived. The callback is Microsoft's redirect and is not
    signed in, so the state is what says whose organisation the token is for;
    ``browser`` is the nonce the asking browser holds as a cookie, so a sign-in
    address sent to someone else cannot put their mailbox on this organisation."""
    import jwt

    from config import JWT_ALGORITHM, SECRET_KEY

    now = int(time.time())
    return jwt.encode({"type": _STATE_TYPE, "org": str(org_id), "sub": str(user_id), "ret": return_to,
                       "pop": bool(popup), "b": browser, "n": secrets.token_urlsafe(12),
                       "iat": now, "exp": now + _STATE_TTL_S},
                      SECRET_KEY, algorithm=JWT_ALGORITHM)


def read_state(state: str) -> dict[str, Any]:
    import jwt

    from config import JWT_ALGORITHM, SECRET_KEY

    try:
        payload = jwt.decode(state or "", SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise MsGraphSignInError("The Microsoft sign-in took too long. Press Sign in with Microsoft again.") from exc
    except jwt.PyJWTError as exc:
        raise MsGraphSignInError("The Microsoft sign-in came back with a state Forge did not issue.") from exc
    if payload.get("type") != _STATE_TYPE or not payload.get("org") or not payload.get("sub"):
        raise MsGraphSignInError("The Microsoft sign-in came back with a state Forge did not issue.")
    return {"org_id": str(payload["org"]), "user_id": str(payload["sub"]),
            "return_to": str(payload.get("ret") or ""), "popup": bool(payload.get("pop")),
            "browser": str(payload.get("b") or "")}


def authorize_url(tenant: str, client_id: str, state: str) -> str:
    from urllib.parse import quote, urlencode

    return f"{_login_base()}/{quote(tenant, safe='')}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri(),
        "response_mode": "query", "scope": SCOPE, "state": state,
        # The administrator may be signed in to Microsoft as themselves; the
        # mailbox that sends is the one they choose here.
        "prompt": "select_account",
    })


# --------------------------------------------------------------------------- #
# Microsoft's token endpoint
# --------------------------------------------------------------------------- #

def _claims(token: str) -> dict[str, Any]:
    """A work account's Graph access token is a JWT; who it was issued to is in
    it. Read without verifying: it came straight from Microsoft over TLS, and
    only names the mailbox for the person to see."""
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:  # noqa: BLE001 — an opaque token names nobody
        return {}


def _why(response: Any) -> str:
    try:
        body = response.json() or {}
    except ValueError:
        return ""
    first = str(body.get("error_description") or "").splitlines()[0:1]
    return ": ".join(x for x in [str(body.get("error") or ""), *(f.strip() for f in first)] if x)[:300]


def exchange(tenant: str, client_id: str, client_secret: str, code: str) -> SignedIn:
    """The code Microsoft handed the callback, for a refresh token."""
    import httpx
    from urllib.parse import quote

    try:
        r = httpx.post(f"{_login_base()}/{quote(tenant, safe='')}/oauth2/v2.0/token", timeout=30.0, data={
            "grant_type": "authorization_code", "client_id": client_id, "client_secret": client_secret,
            "code": code, "redirect_uri": redirect_uri(), "scope": SCOPE,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"})
    except httpx.HTTPError as exc:
        raise MsGraphSignInError(f"Microsoft could not be reached ({type(exc).__name__}).") from exc
    if r.status_code != 200:
        why = _why(r)
        raise MsGraphSignInError(f"Microsoft refused the sign-in ({r.status_code}{': ' + why if why else ''}).")
    body = r.json() or {}
    refresh = str(body.get("refresh_token") or "")
    if not refresh:
        raise MsGraphSignInError("Microsoft's answer held no refresh token: the sign-in must ask for offline_access.")
    claims = _claims(str(body.get("access_token") or ""))
    mailbox = str(claims.get("upn") or claims.get("preferred_username") or claims.get("unique_name")
                  or claims.get("email") or "")
    return SignedIn(refresh_token=refresh, mailbox=mailbox, issued_at=datetime.now(timezone.utc))


# --------------------------------------------------------------------------- #
# The organisation's store
# --------------------------------------------------------------------------- #

async def org_values(db: Any, org_id: uuid.UUID, keys: tuple[str, ...]) -> dict[str, str]:
    """The organisation's values for `keys`, decrypted, for the exchange only.
    Each key under the provider the registry files it under."""
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.node_config_specs import NODE_CONFIG_SPECS
    from services.platform_integrations_crypto import decrypt

    provider_of = {e.key: e.provider for entries in NODE_CONFIG_SPECS.values() for e in entries}
    rows = (await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == org_id, PlatformIntegration.key.in_(list(keys))))).scalars().all()
    out: dict[str, str] = {}
    for row in rows:
        if row.value_ct and row.value_iv and row.provider == provider_of.get(row.key, row.provider):
            out[row.key] = decrypt(row.provider, row.value_ct, row.value_iv)
    return out


async def save(db: Any, org_id: uuid.UUID, user_id: uuid.UUID, signed: SignedIn) -> None:
    """Keep the refresh token and when it was issued, sealed, as the card would."""
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.platform_integrations_crypto import encrypt

    values = {REFRESH_KEY: signed.refresh_token, ISSUED_KEY: signed.issued_at.isoformat()}
    for key, value in values.items():
        ct, iv = encrypt(PROVIDER, value)
        row = (await db.execute(select(PlatformIntegration).where(
            PlatformIntegration.org_id == org_id, PlatformIntegration.provider == PROVIDER,
            PlatformIntegration.key == key))).scalar_one_or_none()
        if row is None:
            db.add(PlatformIntegration(org_id=org_id, provider=PROVIDER, key=key, value_ct=ct, value_iv=iv,
                                       updated_by=user_id))
        else:
            row.value_ct, row.value_iv, row.updated_by = ct, iv, user_id
    await db.commit()


__all__ = ["address_of", "CALLBACK_PATH", "ISSUED_KEY", "MsGraphSignInError", "NEEDED", "PROVIDER", "REFRESH_KEY", "SCOPE",
           "SignedIn", "authorize_url", "exchange", "make_state", "org_values", "read_state", "redirect_uri", "save"]
