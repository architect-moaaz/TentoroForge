"""How an organisation is connected to GitHub, and the token a call is made with.

A personal access token is sealed with the platform's key (`services.platform_integrations_crypto`) under a subkey
of the organisation's own, so one organisation's sealed value opens nothing of another's; it is opened only to make
a call, and only the last four characters are ever shown. An App installation keeps no secret of the
organisation's: an installation token is minted when a call needs one and held in memory until a few minutes before
it expires.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.git_repository import KIND_APP, KIND_TOKEN, GitConnection
from services.git_repos import github as gh

logger = logging.getLogger(__name__)


class GitNotConnected(RuntimeError):
    status = 409


def _subkey(org_id: uuid.UUID | str) -> str:
    return f"git:github:{org_id}"


def make_client(token: str) -> gh.GitHubClient:
    """The one place a client is made, so the tests can answer for GitHub."""
    return gh.GitHubClient(token)


async def get(db: AsyncSession, org_id: uuid.UUID) -> GitConnection | None:
    return (await db.execute(select(GitConnection).where(GitConnection.org_id == org_id))).scalars().first()


def view(conn: GitConnection | None) -> dict[str, Any]:
    """What the screens show: never the token."""
    base = {"appAvailable": gh.app_configured(),
            "appCanVerify": bool(gh.app_settings()["client_id"] and gh.app_settings()["client_secret"])}
    if conn is None:
        return {"connected": False, **base}
    return {"connected": True, "kind": conn.kind, "account": conn.account, "accountType": conn.account_type,
            "installationId": conn.installation_id if conn.kind == KIND_APP else None,
            "tokenHint": conn.token_hint if conn.kind == KIND_TOKEN else None,
            "updatedAt": conn.updated_at.isoformat() if conn.updated_at else None, **base}


async def _upsert(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID | None, **values: Any) -> GitConnection:
    conn = await get(db, org_id)
    if conn is None:
        conn = GitConnection(id=uuid.uuid4(), org_id=org_id, provider="github", created_by=user_id, **values)
        db.add(conn)
    else:
        for k, v in values.items():
            setattr(conn, k, v)
    await db.commit()
    await db.refresh(conn)
    return conn


def _check_token(token: str, account: str) -> dict[str, str]:
    """Who the token is, and where its repositories go: the account named (an organisation the person is in),
    else the person's own."""
    me = make_client(token).me()
    login = str(me.get("login") or "")
    if not login:
        raise gh.GitHubError("GitHub did not say whose token this is.")
    account = (account or "").strip() or login
    return {"account": account, "account_type": "User" if account.lower() == login.lower() else "Organization"}


async def connect_token(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID | None, token: str,
                        account: str = "") -> GitConnection:
    import asyncio

    from services.platform_integrations_crypto import encrypt

    token = (token or "").strip()
    if len(token) < 20 or any(c.isspace() for c in token):
        raise gh.GitHubError("That does not look like a GitHub token.", 400)
    who = await asyncio.to_thread(_check_token, token, account)
    ct, iv = encrypt(_subkey(org_id), token)
    return await _upsert(db, org_id, user_id, kind=KIND_TOKEN, account=who["account"],
                         account_type=who["account_type"], installation_id=None, token_ct=ct, token_iv=iv,
                         token_hint=token[-4:])


def installation_account(installation_id: str) -> dict[str, str]:
    """The account an installation of the platform's App is on, as GitHub says (with the App's own JWT)."""
    body = make_client("").installation(installation_id, jwt_token=gh.app_jwt())
    account = body.get("account") or {}
    login = str(account.get("login") or "")
    if not login:
        raise gh.GitHubError("GitHub does not know that installation of the App.", 404)
    return {"account": login, "account_type": str(account.get("type") or "Organization")}


async def connect_installation(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID | None,
                               installation_id: str) -> GitConnection:
    import asyncio

    installation_id = str(installation_id or "").strip()
    if not installation_id.isdigit():
        raise gh.GitHubError("An installation id is a number.", 400)
    who = await asyncio.to_thread(installation_account, installation_id)
    _TOKENS.pop(installation_id, None)
    return await _upsert(db, org_id, user_id, kind=KIND_APP, account=who["account"], account_type=who["account_type"],
                         installation_id=installation_id, token_ct=None, token_iv=None, token_hint=None)


async def disconnect(db: AsyncSession, org_id: uuid.UUID) -> bool:
    conn = await get(db, org_id)
    if conn is None:
        return False
    if conn.installation_id:
        _TOKENS.pop(conn.installation_id, None)
    await db.delete(conn)
    await db.commit()
    return True


# An installation token lasts an hour; one is minted per installation and reused until five minutes before then.
_TOKENS: dict[str, tuple[str, float]] = {}
_TOKENS_LOCK = threading.Lock()


def token_for(conn: GitConnection) -> str:
    """The token a call for this organisation is made with. Blocking (it may ask GitHub): call it off the loop."""
    if conn.kind == KIND_TOKEN:
        from services.platform_integrations_crypto import CryptoError, decrypt
        if not (conn.token_ct and conn.token_iv):
            raise GitNotConnected("The organisation's GitHub token is not set.")
        try:
            return decrypt(_subkey(conn.org_id), conn.token_ct, conn.token_iv)
        except CryptoError as exc:
            raise GitNotConnected("The organisation's GitHub token could not be opened; connect GitHub again.") from exc
    if conn.kind == KIND_APP and conn.installation_id:
        with _TOKENS_LOCK:
            held = _TOKENS.get(conn.installation_id)
            if held and held[1] > time.time():
                return held[0]
        token = make_client("").installation_token(conn.installation_id, jwt_token=gh.app_jwt())
        with _TOKENS_LOCK:
            _TOKENS[conn.installation_id] = (token, time.time() + 55 * 60)
        return token
    raise GitNotConnected("The organisation is not connected to GitHub.")


def client_for(conn: GitConnection) -> gh.GitHubClient:
    return make_client(token_for(conn))


__all__ = ["GitNotConnected", "client_for", "connect_installation", "connect_token", "disconnect", "get",
           "installation_account", "make_client", "token_for", "view"]
