"""Sign in with Microsoft for the Microsoft 365 (Outlook API) card (`services.msgraph_sign_in`).

  GET  /api/orgs/{org_id}/integrations/msgraph/sign-in   the callback address to register, and whether
                                                         a mailbox is signed in
  POST /api/orgs/{org_id}/integrations/msgraph/sign-in   the Microsoft address to sign in at
  GET  /api/integrations/msgraph/oauth/callback          where Microsoft sends the browser back

Only an organisation's administrators: a mailbox signed in here sends every
app's email. The callback is Microsoft's redirect and is not signed in; the
signed ``state`` says which organisation and person, the cookie set when the
sign-in began says it is the same browser, and the person is checked to be an
administrator still. No route returns a token.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import uuid
from typing import Any
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from services import msgraph_sign_in as signin
from services.features import feature_gate

logger = logging.getLogger(__name__)

router = APIRouter(tags=["integrations"])
_gated = [Depends(feature_gate("integrations"))]

#: The browser that began a sign-in; its value is in the signed state too.
BROWSER_COOKIE = "forge_msgraph_signin"


class SignInRequest(BaseModel):
    return_to: str = ""
    popup: bool = False


async def _admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> None:
    from services.org_access import require_org_member
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)


def _origin(url: str) -> str:
    parts = urlparse(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme in ("http", "https") and parts.netloc else ""


def _return_to(asked: str) -> str:
    """Back to the page asked for, only when it is one of Forge's own."""
    import config

    allowed = {o.strip().rstrip("/") for o in config.ALLOWED_ORIGINS}
    return asked if _origin(asked) in allowed else ""


@router.get("/api/orgs/{org_id}/integrations/msgraph/sign-in", dependencies=_gated)
async def sign_in_status(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _admin(org_id, user, db)
    have = await signin.org_values(db, org_id, (*signin.NEEDED, signin.REFRESH_KEY, signin.ISSUED_KEY))
    return {
        "redirect_uri": signin.redirect_uri(),
        "missing": [k for k in signin.NEEDED if not have.get(k)],
        "signed_in": bool(have.get(signin.REFRESH_KEY)),
        "signed_in_at": have.get(signin.ISSUED_KEY) or None,
    }


@router.post("/api/orgs/{org_id}/integrations/msgraph/sign-in", dependencies=_gated)
async def sign_in_start(org_id: uuid.UUID, body: SignInRequest, request: Request, response: Response,
                        user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    await _admin(org_id, user, db)
    if getattr(request.state, "impersonated_by", None):
        raise HTTPException(status_code=403, detail="Sign in with Microsoft as yourself, not while viewing as someone else.")
    have = await signin.org_values(db, org_id, signin.NEEDED)
    missing = [k for k in signin.NEEDED if not have.get(k)]
    if missing:
        raise HTTPException(status_code=409, detail=(
            f"Set {', '.join(missing)} on this card first: the sign-in goes through your own Entra application."))
    browser = secrets.token_urlsafe(18)
    state = signin.make_state(org_id, user.id, return_to=_return_to(body.return_to), popup=body.popup,
                              browser=browser)
    redirect = signin.redirect_uri()
    response.set_cookie(BROWSER_COOKIE, browser, max_age=600, httponly=True, samesite="lax",
                        secure=redirect.startswith("https://"), path=signin.CALLBACK_PATH)
    return {"url": signin.authorize_url(have["MSGRAPH_TENANT_ID"], have["MSGRAPH_CLIENT_ID"], state)}


def _finish(return_to: str, outcome: dict[str, str], *, popup: bool = False) -> HTMLResponse:
    """The page the sign-in window lands on: tells the card that opened it and
    closes, or, in the person's own tab, goes back to the card."""
    from html import escape

    target = ""
    if return_to:
        sep = "&" if "?" in return_to else "?"
        target = f"{return_to}{sep}{urlencode({'msgraph': outcome['msgraph']})}"
    data = json.dumps({"source": "forge-msgraph", **outcome}).replace("</", "<\\/")
    origin = json.dumps(_origin(return_to)).replace("</", "<\\/")
    back = json.dumps(target).replace("</", "<\\/")
    if outcome["msgraph"] == "connected":
        said = (f"Signed in as {outcome.get('mailbox') or 'the mailbox you chose'}. Your apps send email from it: "
                "a local app at once, a published app after you publish it again. You can close this window.")
        if outcome.get("note"):
            said += " " + outcome["note"]
    else:
        said = f"Microsoft 365 was not signed in: {outcome.get('reason') or 'the sign-in did not finish'}"
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Sign in with Microsoft</title></head>
<body style="font-family:system-ui,sans-serif;padding:2rem">
<p>{escape(said)}</p>
<script>
(function () {{
  var data = {data}, origin = {origin}, back = {back}, popup = {json.dumps(bool(popup))};
  if (origin && window.opener && !window.opener.closed) {{
    try {{ window.opener.postMessage(data, origin); }} catch (e) {{}}
  }}
  if (popup) {{ window.close(); }} else if (back) {{ window.location.replace(back); }}
}})();
</script></body></html>"""
    answer = HTMLResponse(page, status_code=200 if outcome["msgraph"] == "connected" else 400)
    answer.delete_cookie(BROWSER_COOKIE, path=signin.CALLBACK_PATH)
    return answer


@router.get(signin.CALLBACK_PATH)
async def sign_in_callback(request: Request, code: str = "", state: str = "", error: str = "",
                           error_description: str = "", db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    try:
        claimed = signin.read_state(state)
    except signin.MsGraphSignInError as exc:
        return _finish("", {"msgraph": "error", "reason": str(exc)})
    return_to, popup = claimed["return_to"], claimed["popup"]
    began = request.cookies.get(BROWSER_COOKIE, "")
    if not claimed["browser"] or not hmac.compare_digest(began.encode(), claimed["browser"].encode()):
        logger.warning("[msgraph-signin] callback for org %s came back to another browser", claimed["org_id"])
        return _finish(return_to, {"msgraph": "error", "reason": (
            "This sign-in was started in another browser. Press Sign in with Microsoft here.")}, popup=popup)
    if error or not code:
        first = (error_description or "").splitlines()[0:1]
        why = ": ".join(x for x in [error, *first] if x)[:300] or "Microsoft did not grant access"
        return _finish(return_to, {"msgraph": "error", "reason": why}, popup=popup)
    try:
        org_id, user_id = uuid.UUID(claimed["org_id"]), uuid.UUID(claimed["user_id"])
        # STILL AN ADMINISTRATOR: the state is ten minutes old at most, and a
        # role taken away in between takes this away too.
        person = await db.get(PlatformUser, user_id)
        if person is None:
            raise signin.MsGraphSignInError("The person who began this sign-in is not on Forge.")
        try:
            await _admin(org_id, person, db)
        except HTTPException as exc:
            raise signin.MsGraphSignInError("Only an administrator of the organisation can sign in its mailbox.") from exc
        have = await signin.org_values(db, org_id, (*signin.NEEDED, "FORGE_EMAIL_FROM"))
        missing = [k for k in signin.NEEDED if not have.get(k)]
        if missing:
            raise signin.MsGraphSignInError(f"{', '.join(missing)} is no longer set on the card.")
        signed = await asyncio.to_thread(signin.exchange, have["MSGRAPH_TENANT_ID"], have["MSGRAPH_CLIENT_ID"],
                                         have["MSGRAPH_CLIENT_SECRET"], code)
        await signin.save(db, org_id, user_id, signed)
    except signin.MsGraphSignInError as exc:
        logger.warning("[msgraph-signin] callback for org %s failed: %s", claimed.get("org_id"), exc)
        return _finish(return_to, {"msgraph": "error", "reason": str(exc)}, popup=popup)
    except Exception as exc:  # noqa: BLE001 — said to the person, never the token
        logger.warning("[msgraph-signin] callback failed: %s", type(exc).__name__)
        return _finish(return_to, {"msgraph": "error", "reason": "Forge could not keep the sign-in."}, popup=popup)
    # The apps take the new token: a local one's .env.local now, as a key saved on the card does.
    from routers.platform_integrations import _sync_org_projects_env
    await _sync_org_projects_env(org_id, db)
    note = ""
    sender = signin.address_of(have.get("FORGE_EMAIL_FROM") or "")
    if signed.mailbox and sender and sender.lower() != signed.mailbox.lower():
        note = (f"The From address (FORGE_EMAIL_FROM) is {sender}: set it to {signed.mailbox}, "
                "or the apps will not send — Microsoft sends only as the signed-in mailbox.")
    logger.info("[msgraph-signin] org %s signed in a mailbox for its apps' email", org_id)
    return _finish(return_to, {"msgraph": "connected", "mailbox": signed.mailbox, **({"note": note} if note else {})},
                   popup=popup)
