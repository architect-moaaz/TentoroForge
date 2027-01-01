"""Code & Git (`services.git_repos`): an organisation's GitHub, and each app's code in its own repository.

Organisation (its admins):
  GET    /api/orgs/{org_id}/git/github           how it is connected (never the token)
  PUT    /api/orgs/{org_id}/git/github           connect with a fine-grained personal access token
  POST   /api/orgs/{org_id}/git/github/install   the address to install the platform's GitHub App at
  GET    /api/git/github/setup                   where GitHub sends the person back after installing it
  DELETE /api/orgs/{org_id}/git/github           disconnect

One app (its organisation's admins):
  GET    /api/projects/{id}/git/link     the link and its status: last push, the open pull request, the last error
  POST   /api/projects/{id}/git/link     link an existing repository, or make one in the organisation's account
  DELETE /api/projects/{id}/git/link     unlink (the repository and its history stay on GitHub)
  POST   /api/projects/{id}/git/push     push now and keep the pull request current
  POST   /api/projects/{id}/git/pull     bring in the changes made on GitHub; conflicts are reported, not overwritten
  GET    /api/projects/{id}/git/commits  the commits a publish can be made from (`POST …/publish` with `commit`)
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.app_sign_in import _project

logger = logging.getLogger(__name__)
router = APIRouter()

SETUP_PATH = "/api/git/github/setup"
BROWSER_COOKIE = "forge_github_install"
_STATE_TYPE = "github-install"
_STATE_TTL_S = 30 * 60


async def _org_admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> None:
    from models.org import OrgMemberRole
    from services.org_access import require_org_member
    await require_org_member(org_id, user, db, min_role=OrgMemberRole.admin)


def _refused(exc: Exception) -> HTTPException:
    return HTTPException(status_code=int(getattr(exc, "status", 0) or 400), detail=str(exc))


async def _trail(db: AsyncSession, user: PlatformUser, *, org_id: uuid.UUID | None, resource_type: str,
                 resource_id: str, action: str, details: dict | None = None) -> None:
    from services.audit_service import audit_log
    try:
        await audit_log(db, user_id=user.id, action=action, resource_type=resource_type, resource_id=resource_id,
                        org_id=org_id, changes=details or {})
        await db.commit()
    except Exception:  # noqa: BLE001 — the change stands without its trail line
        await db.rollback()


# --------------------------------------------------------------------------- #
# The organisation's GitHub
# --------------------------------------------------------------------------- #

class TokenAsk(BaseModel):
    token: str = Field(..., min_length=1, max_length=400)
    #: The GitHub account new repositories go in: an organisation's login; left out, the token's own account.
    account: str = Field("", max_length=100)


class InstallAsk(BaseModel):
    return_to: str = Field("", max_length=2048)
    popup: bool = False


@router.get("/api/orgs/{org_id}/git/github")
async def read_connection(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import connections
    await _org_admin(org_id, user, db)
    return connections.view(await connections.get(db, org_id))


@router.put("/api/orgs/{org_id}/git/github")
async def connect_with_token(org_id: uuid.UUID, body: TokenAsk, user: PlatformUser = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import connections
    from services.git_repos.github import GitHubError
    from services.platform_integrations_crypto import CryptoError
    await _org_admin(org_id, user, db)
    try:
        conn = await connections.connect_token(db, org_id, user.id, body.token, body.account)
    except GitHubError as exc:
        raise HTTPException(400 if exc.status in (0, 400, 401, 403) else 502, str(exc)) from exc
    except CryptoError as exc:
        raise HTTPException(500, "The platform cannot keep a secret yet (FORGE_INTEGRATIONS_SECRET).") from exc
    await _trail(db, user, org_id=org_id, resource_type="org", resource_id=str(org_id), action="git.connect",
                 details={"kind": "token", "account": conn.account})
    return connections.view(conn)


@router.delete("/api/orgs/{org_id}/git/github")
async def disconnect(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import connections
    await _org_admin(org_id, user, db)
    gone = await connections.disconnect(db, org_id)
    if gone:
        await _trail(db, user, org_id=org_id, resource_type="org", resource_id=str(org_id), action="git.disconnect")
    return connections.view(None)


def _make_state(org_id: uuid.UUID, user_id: uuid.UUID, *, return_to: str, popup: bool, browser: str) -> str:
    """Signed and short-lived: GitHub's redirect back is not signed in, so this says whose organisation the
    installation is for; `browser` is the nonce the asking browser holds as a cookie."""
    from jose import jwt

    from config import JWT_ALGORITHM, SECRET_KEY
    now = int(time.time())
    return jwt.encode({"type": _STATE_TYPE, "org": str(org_id), "sub": str(user_id), "ret": return_to,
                       "pop": bool(popup), "b": browser, "n": secrets.token_urlsafe(8), "iat": now,
                       "exp": now + _STATE_TTL_S}, SECRET_KEY, algorithm=JWT_ALGORITHM)


def _read_state(state: str) -> dict[str, Any]:
    from jose import JWTError, jwt

    from config import JWT_ALGORITHM, SECRET_KEY
    try:
        claims = jwt.decode(state or "", SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except JWTError as exc:
        raise ValueError("The GitHub installation came back with a state Forge did not issue, or too late. "
                         "Install the App again from Forge.") from exc
    if claims.get("type") != _STATE_TYPE or not claims.get("org") or not claims.get("sub"):
        raise ValueError("The GitHub installation came back with a state Forge did not issue.")
    return claims


def _return_to(asked: str) -> str:
    """Back to the page asked for, only when it is one of Forge's own."""
    import config
    from urllib.parse import urlsplit
    parts = urlsplit(asked or "")
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    allowed = {o.strip().rstrip("/") for o in config.ALLOWED_ORIGINS}
    return asked if origin and origin in allowed else ""


@router.post("/api/orgs/{org_id}/git/github/install")
async def install_start(org_id: uuid.UUID, body: InstallAsk, request: Request, response: Response,
                        user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import github as gh
    await _org_admin(org_id, user, db)
    if getattr(request.state, "impersonated_by", None):
        raise HTTPException(403, "Install the GitHub App as yourself, not while viewing as someone else.")
    if not gh.app_configured():
        raise HTTPException(409, "This platform has no GitHub App set up: connect with a personal access token.")
    browser = secrets.token_urlsafe(18)
    state = _make_state(org_id, user.id, return_to=_return_to(body.return_to), popup=body.popup, browser=browser)
    from config import FORGE_PUBLIC_URL
    response.set_cookie(BROWSER_COOKIE, browser, max_age=_STATE_TTL_S, httponly=True, samesite="lax",
                        secure=FORGE_PUBLIC_URL.startswith("https://"), path=SETUP_PATH)
    return {"url": gh.install_url(state)}


def _finish(return_to: str, outcome: dict[str, str], *, popup: bool) -> HTMLResponse:
    """The page the install window lands on: tells the card that opened it and closes, or goes back to it."""
    from html import escape
    from urllib.parse import urlencode, urlsplit
    target = ""
    if return_to:
        target = f"{return_to}{'&' if '?' in return_to else '?'}{urlencode({'github': outcome['github']})}"
    parts = urlsplit(return_to)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    data = json.dumps({"source": "forge-github", **outcome}).replace("</", "<\\/")
    back = json.dumps(target).replace("</", "<\\/")
    where = json.dumps(origin).replace("</", "<\\/")
    close = json.dumps(bool(popup))
    said = (f"GitHub is connected ({outcome.get('account') or 'your account'}). You can close this window."
            if outcome["github"] == "connected" else f"GitHub was not connected: {outcome.get('reason') or ''}")
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Connect GitHub</title></head>
<body style="font-family:system-ui,sans-serif;padding:2rem"><p>{escape(said)}</p>
<script>
(function () {{
  var data = {data}, origin = {where}, back = {back};
  if (origin && window.opener && !window.opener.closed) {{ try {{ window.opener.postMessage(data, origin); }} catch (e) {{}} }}
  if ({close}) {{ window.close(); }} else if (back) {{ window.location.replace(back); }}
}})();
</script></body></html>"""
    answer = HTMLResponse(page, status_code=200 if outcome["github"] == "connected" else 400)
    answer.delete_cookie(BROWSER_COOKIE, path=SETUP_PATH)
    return answer


@router.get(SETUP_PATH)
async def install_setup(request: Request, installation_id: str = "", setup_action: str = "", code: str = "",
                        state: str = "", db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    """GitHub's redirect after the App is installed. The installation id in the address is only a claim: GitHub
    also hands back a code for the person who installed it, and the installation is bound to the organisation only
    when that person's own token reaches it — or anybody could bind someone else's installation of the same App."""
    import asyncio

    from services.git_repos import connections
    from services.git_repos import github as gh
    try:
        claims = _read_state(state)
    except ValueError as exc:
        return _finish("", {"github": "error", "reason": str(exc)}, popup=False)
    return_to, popup = str(claims.get("ret") or ""), bool(claims.get("pop"))
    began = request.cookies.get(BROWSER_COOKIE, "")
    if not claims.get("b") or not hmac.compare_digest(began.encode(), str(claims["b"]).encode()):
        return _finish(return_to, {"github": "error", "reason": "This installation was started in another browser. "
                                   "Press Install the GitHub App here."}, popup=popup)
    if not installation_id.isdigit():
        return _finish(return_to, {"github": "error", "reason": "GitHub did not say which installation was made."},
                       popup=popup)
    try:
        org_id, user_id = uuid.UUID(str(claims["org"])), uuid.UUID(str(claims["sub"]))
        person = await db.get(PlatformUser, user_id)
        if person is None:
            raise ValueError("The person who began this is not on Forge.")
        try:
            await _org_admin(org_id, person, db)
        except HTTPException as exc:
            raise ValueError("Only an administrator of the organisation can connect its GitHub.") from exc
        if not code:
            raise ValueError("GitHub did not confirm who installed the App: the platform's App must ask for "
                             "user authorization during installation.")

        def reachable() -> bool:
            user_token = gh.exchange_code(code)
            return any(str(i.get("id")) == installation_id for i in connections.make_client(user_token).user_installations())

        if not await asyncio.to_thread(reachable):
            raise ValueError("Your GitHub account cannot reach that installation of the App.")
        conn = await connections.connect_installation(db, org_id, user_id, installation_id)
    except (ValueError, gh.GitHubError) as exc:
        logger.warning("[git] GitHub App setup for org %s failed: %s", claims.get("org"), exc)
        return _finish(return_to, {"github": "error", "reason": str(exc)}, popup=popup)
    await _trail(db, person, org_id=org_id, resource_type="org", resource_id=str(org_id), action="git.connect",
                 details={"kind": "app", "account": conn.account, "setup_action": setup_action[:20]})
    return _finish(return_to, {"github": "connected", "account": conn.account or ""}, popup=popup)


# --------------------------------------------------------------------------- #
# One app
# --------------------------------------------------------------------------- #

class NewRepo(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    private: bool = True
    description: str = Field("", max_length=350)


class LinkAsk(BaseModel):
    #: An existing repository, "owner/name" (or its GitHub address).
    repo: str = Field("", max_length=300)
    #: Or a new one in the organisation's account.
    create: NewRepo | None = None
    forgeBranch: str = Field("", max_length=100)


class PullAsk(BaseModel):
    #: Conflicted files to take as they are on GitHub.
    takeTheirs: list[str] = Field(default_factory=list, max_length=500)
    #: Conflicted files to keep as Forge has them (the conflict is dismissed).
    keepOurs: list[str] = Field(default_factory=list, max_length=500)


@router.get("/api/projects/{project_id}/git/link")
async def read_link(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import service
    project = await _project(project_id, user, db)
    return await service.status(db, project)


@router.post("/api/projects/{project_id}/git/link")
async def make_link(project_id: uuid.UUID, body: LinkAsk, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import background, service
    project = await _project(project_id, user, db)
    if bool(body.repo.strip()) == (body.create is not None):
        raise HTTPException(400, "Name an existing repository, or ask for a new one — one of the two.")
    try:
        row = await service.link(db, project, user.id, repo=body.repo,
                                 create=body.create.model_dump() if body.create else None, forge_branch=body.forgeBranch)
    except service.GitRefused as exc:
        raise _refused(exc) from exc
    await _trail(db, user, org_id=project.org_id, resource_type="project", resource_id=str(project.id),
                 action="git.link", details={"repo": row.repo, "created": body.create is not None})
    # The first push goes in the background, as every push after a commit does.
    background.schedule(project.output_dir)
    return await service.status(db, project)


@router.delete("/api/projects/{project_id}/git/link")
async def remove_link(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import service
    project = await _project(project_id, user, db)
    row = await service.link_of(db, project.id)
    repo = row.repo if row else None
    if await service.unlink(db, project):
        await _trail(db, user, org_id=project.org_id, resource_type="project", resource_id=str(project.id),
                     action="git.unlink", details={"repo": repo})
    return await service.status(db, project)


@router.post("/api/projects/{project_id}/git/push")
async def push_now(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import service
    project = await _project(project_id, user, db)
    try:
        done = await service.push(db, project.id)
    except service.GitRefused as exc:
        raise _refused(exc) from exc
    await _trail(db, user, org_id=project.org_id, resource_type="project", resource_id=str(project.id),
                 action="git.push", details={"ok": done["ok"], "sha": (done["link"] or {}).get("lastPushedSha")})
    return {**await service.status(db, project), "ok": done["ok"], "error": done.get("error")}


@router.post("/api/projects/{project_id}/git/pull")
async def pull(project_id: uuid.UUID, body: PullAsk | None = None, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> dict:
    from services.git_repos import service
    project = await _project(project_id, user, db)
    ask = body or PullAsk()
    try:
        done = await service.bring_in(db, project, take_theirs=ask.takeTheirs, keep_ours=ask.keepOurs)
    except service.GitRefused as exc:
        raise _refused(exc) from exc
    await _trail(db, user, org_id=project.org_id, resource_type="project", resource_id=str(project.id),
                 action="git.pull", details={"files": len(done["came"]), "conflicts": len(done["conflicts"]),
                                             "commits": len(done["commits"])})
    return {**await service.status(db, project), "result": done}


@router.get("/api/projects/{project_id}/git/commits")
async def commits(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)) -> dict:
    import asyncio

    from services.git_repos import service
    project = await _project(project_id, user, db)
    row = await service.link_of(db, project.id)
    rows = await asyncio.to_thread(service.commit_choices, project.output_dir, row.default_branch if row else None)
    return {"commits": rows}
