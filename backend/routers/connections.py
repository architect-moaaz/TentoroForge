"""Connections: an organisation's links to other systems, and which one each application uses.

    GET    /api/orgs/{org_id}/connections                      the systems Forge connects to, and the org's connections
    POST   /api/orgs/{org_id}/connections                      make one {connector, label?, shared?}
    PATCH  /api/orgs/{org_id}/connections/{id}                 {label?, shared?}
    PUT    /api/orgs/{org_id}/connections/{id}/keys/{side}     save Test or Live keys {values: {field: value}}
    DELETE /api/orgs/{org_id}/connections/{id}/keys/{side}     forget one side's keys
    DELETE /api/orgs/{org_id}/connections/{id}                 remove (kept for the apps that chose it)
    POST   /api/orgs/{org_id}/connections/bring-over           make connections from the keys already set
    POST   /api/orgs/{org_id}/connections/{id}/test/{side}     Test one side: a harmless call, the answer in words
    POST   /api/orgs/{org_id}/connections/{id}/sign-in/{side}  start a provider sign-in {returnTo} → {url}
    GET    /api/connections/oauth/callback                     where the provider sends the browser back
    GET    /api/orgs/{org_id}/connections/{id}/setup           what to set at the provider, with values to copy
    POST   /api/orgs/{org_id}/connections/{id}/setup/check     check what can be checked {key?}
    PUT    /api/orgs/{org_id}/connections/{id}/setup           tick one {key, done}
    POST   /api/orgs/{org_id}/connections/{id}/setup/register  Forge adds the apps' addresses at the provider, where it can
    POST   /api/orgs/{org_id}/connections/{id}/actions/{action}/try   {side, inputs}: perform one action once
    GET    /api/projects/{project_id}/connections              what the app connects for, and what each side uses
    PUT    /api/projects/{project_id}/connections/{need}       {test?, live?}: a connection id, or null

The organisation's admins make connections and set their keys; a member sees which exist (never a key, nor a
mask). Keys come in here and nowhere else: never back out, never in a chat.
Plan: docs/plans/2026-12-19-connections.md.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from services.connections import connectors as C
from services.connections import store as S
from services.features import feature_gate

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(feature_gate("integrations"))])
#: The provider sends the browser back here signed in to nothing Forge knows: the signed state and the browser's
#: cookie say whose sign-in it is, so it is outside the gate (which needs a signed-in person).
callback_router = APIRouter()


class CreateBody(BaseModel):
    connector: str = Field(..., min_length=1, max_length=64)
    label: str = Field("", max_length=200)
    shared: bool = False


class ChangeBody(BaseModel):
    label: str | None = Field(None, max_length=200)
    shared: bool | None = None


class KeysBody(BaseModel):
    values: dict[str, str | None]


class SignInBody(BaseModel):
    returnTo: str = ""


class TickBody(BaseModel):
    key: str = Field(..., min_length=1, max_length=2000)
    done: bool = True


class CheckBody(BaseModel):
    key: str | None = None


class TryBody(BaseModel):
    side: str = "test"
    inputs: dict[str, Any] = {}


class ChooseBody(BaseModel):
    test: str | None = "__keep__"
    live: str | None = "__keep__"


def _refused(exc: S.ConnectionError_) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


async def _member(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession, *, admin: bool) -> Any:
    # What only an admin could do is the "Integrations" permission now; an
    # admin holds it unless their organisation gave them a role without it.
    if admin:
        from services.platform_permissions import require_permission
        return await require_permission(user, org_id, "org.integrations", db)
    from services.org_access import require_org_member
    return await require_org_member(org_id, user, db)


async def _is_admin(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> bool:
    try:
        await _member(org_id, user, db, admin=True)
        return True
    except HTTPException:
        return False


def _for_member(view: dict[str, Any]) -> dict[str, Any]:
    """A connection as a member sees it: which sides are set, no field values or masks."""
    return {**view, "sides": {side: {k: v for k, v in entry.items() if k != "fields"}
                              for side, entry in view["sides"].items()}}


async def _sync_previews(org_id: uuid.UUID, db: AsyncSession) -> None:
    """The org's previews read their `.env.local`: rewritten now, as the Integrations page does."""
    from routers.platform_integrations import _sync_org_projects_env
    await _sync_org_projects_env(org_id, db)


async def _view(db: AsyncSession, row: Any, in_use: int = 0) -> dict[str, Any]:
    from services.connections import setup
    return S.view(row, in_use=in_use, setup_items=await setup.items(db, row))


async def _done(db: AsyncSession, row: Any, sync_org: uuid.UUID | None) -> dict[str, Any]:
    """Commit, answer with the connection as it is now, then bring the org's previews up to date."""
    await db.commit()
    await db.refresh(row)
    out = await _view(db, row)
    if sync_org is not None:
        await _sync_previews(sync_org, db)
    return out


# --------------------------------------------------------------------------- #
# The organisation's connections
# --------------------------------------------------------------------------- #

@router.get("/api/orgs/{org_id}/connections")
async def list_connections(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=False)
    admin = await _is_admin(org_id, user, db)
    counts = await S.in_use_counts(db, org_id)
    views = [await _view(db, r, counts.get(str(r.id), 0)) for r in await S.list_for_org(db, org_id)]
    return {"connectors": C.catalogue(org_id), "connections": views if admin else [_for_member(v) for v in views],
            "canChange": admin}


@router.post("/api/orgs/{org_id}/connections", status_code=201)
async def create_connection(org_id: uuid.UUID, body: CreateBody, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.create(db, org_id, body.connector, label=body.label, shared=body.shared, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, None)


@router.patch("/api/orgs/{org_id}/connections/{connection_id}")
async def change_connection(org_id: uuid.UUID, connection_id: str, body: ChangeBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.change(db, await S.get(db, org_id, connection_id), label=body.label, shared=body.shared, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.put("/api/orgs/{org_id}/connections/{connection_id}/keys/{side}")
async def save_keys(org_id: uuid.UUID, connection_id: str, side: str, body: KeysBody,
                    user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.set_keys(db, await S.get(db, org_id, connection_id), side, body.values, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.delete("/api/orgs/{org_id}/connections/{connection_id}/keys/{side}")
async def forget_keys(org_id: uuid.UUID, connection_id: str, side: str, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    if side not in S.SIDES:
        raise HTTPException(status_code=400, detail="Keys are kept for Test or for Live.")
    try:
        row = await S.clear_keys(db, await S.get(db, org_id, connection_id), side, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return await _done(db, row, org_id)


@router.delete("/api/orgs/{org_id}/connections/{connection_id}", status_code=204)
async def remove_connection(org_id: uuid.UUID, connection_id: str, user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> None:
    await _member(org_id, user, db, admin=True)
    try:
        await S.remove(db, await S.get(db, org_id, connection_id), by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    await db.commit()
    await _sync_previews(org_id, db)


@router.post("/api/orgs/{org_id}/connections/bring-over")
async def bring_over(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _member(org_id, user, db, admin=True)
    out = await S.bring_over(db, org_id, by=user.id)
    await db.commit()
    return out


# --------------------------------------------------------------------------- #
# An application's connections
# --------------------------------------------------------------------------- #

async def _project(project_id: uuid.UUID, user: PlatformUser, db: AsyncSession) -> Any:
    from services.project_service import get_project_with_auth
    return await get_project_with_auth(project_id, user, db)


def _serves(connector_id: str, need: dict[str, Any]) -> bool:
    """A connection can be chosen for a need when its system serves that kind — a business system, only its own."""
    connector = C.get(connector_id)
    if connector is None or connector.serves != need["kind"]:
        return False
    return need["kind"] != C.SYSTEM or need["need"].partition(":")[2] == connector.id


@router.get("/api/projects/{project_id}/connections")
async def app_connections(project_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    project = await _project(project_id, user, db)
    doc = S._load_doc(project.output_dir)
    chosen = {r.need: r for r in await S.app_rows(db, project.id)}
    connections = await S.list_for_org(db, project.org_id)
    by_id = {str(c.id): c for c in connections}
    needs = C.needs_of(doc)
    listed = {n["need"] for n in needs}
    # A need the app pointed at once and no longer declares is still shown, so it can be let go.
    needs += [{"need": need, "kind": C.need_kind(need), "declared": False,
               "label": f"{C.NEED_WORDS[C.need_kind(need)].capitalize()} ({need.partition(':')[2] or need}), no longer in the app"}
              for need in chosen if need not in listed and C.need_kind(need)]
    out = []
    for need in needs:
        row = chosen.get(need["need"])
        sides = {}
        for side in S.SIDES:
            cid = getattr(row, f"{side}_connection_id") if row else None
            conn = by_id.get(str(cid)) if cid else None
            sides[side] = {"connectionId": str(cid) if cid else None, "label": conn.label if conn else None,
                           "gone": bool(cid) and conn is None,
                           "keysSet": bool(conn) and (S.has_keys(conn, side) or bool(conn.source))}
        options = [{"id": str(c.id), "label": c.label, "connector": c.connector,
                    "connectorName": C.get(c.connector).name}
                   for c in connections if _serves(c.connector, need)]
        out.append({**need, "declared": need.get("declared", True), "chosen": row is not None, "sides": sides,
                    "options": options})
    return {"orgId": str(project.org_id), "needs": out, "canChange": await _is_admin(project.org_id, user, db)}


@router.put("/api/projects/{project_id}/connections/{need}")
async def choose_connection(project_id: uuid.UUID, need: str, body: ChooseBody,
                            user: PlatformUser = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    project = await _project(project_id, user, db)
    await _member(project.org_id, user, db, admin=True)
    keep = "__keep__"
    try:
        row = await S.choose(db, project, need, test=... if body.test == keep else body.test,
                             live=... if body.live == keep else body.live, by=user.id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    await db.commit()
    if project.output_dir:
        try:
            from services.env_writer import write_env_local_from_platform
            await write_env_local_from_platform(project.output_dir, project.org_id, db)
        except Exception:  # noqa: BLE001 — chosen; the preview catches up at its next sync
            log.warning("[connections] preview env not rewritten for %s", project.id, exc_info=True)
    return {"need": row.need, "test": str(row.test_connection_id) if row.test_connection_id else None,
            "live": str(row.live_connection_id) if row.live_connection_id else None}


# --------------------------------------------------------------------------- #
# Test, provider sign-in, provider setup, trying an action
# --------------------------------------------------------------------------- #

def _side(side: str) -> str:
    if side not in S.SIDES:
        raise HTTPException(status_code=400, detail="A connection has a Test side and a Live side.")
    return side


@router.post("/api/orgs/{org_id}/connections/{connection_id}/test/{side}")
async def test_connection(org_id: uuid.UUID, connection_id: str, side: str, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from services.connections import health
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    result = await health.test_side(db, row, _side(side), alert=False)
    out = await _done(db, row, None)
    return {**out, "result": result}


@router.post("/api/orgs/{org_id}/connections/{connection_id}/sign-in/{side}")
async def start_sign_in(org_id: uuid.UUID, connection_id: str, side: str, body: SignInBody, request: Request,
                        response: Response, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    import secrets

    from services.connections import oauth
    await _member(org_id, user, db, admin=True)
    if getattr(request.state, "impersonated_by", None):
        raise HTTPException(status_code=403, detail="Sign in as yourself, not while viewing as someone else.")
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    connector = C.get(row.connector)
    if connector is None:
        raise HTTPException(status_code=409, detail="This connection's system is no longer offered.")
    browser = secrets.token_urlsafe(18)
    state = oauth.make_state(connection_id=row.id, side=_side(side), org_id=org_id, user_id=user.id, browser=browser,
                             return_to=_return_to(body.returnTo))
    try:
        url = oauth.authorize_url(connector, await S.keys_of(db, row, side), state)
    except oauth.SignInError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    response.set_cookie(SIGN_IN_COOKIE, browser, max_age=600, httponly=True, samesite="lax",
                        secure=oauth.redirect_uri().startswith("https://"), path=oauth.CALLBACK_PATH)
    return {"url": url}


SIGN_IN_COOKIE = "forge_connection_signin"


def _return_to(asked: str) -> str:
    """Back to the page asked for, only when it is one of Forge's own."""
    from urllib.parse import urlparse

    import config
    parts = urlparse(asked or "")
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme in ("http", "https") and parts.netloc else ""
    return asked if origin and origin in {o.strip().rstrip("/") for o in config.ALLOWED_ORIGINS} else ""


def _landing(return_to: str, ok: bool, said: str, connection_id: str = "") -> HTMLResponse:
    """The page the provider sends the browser back to: tells the page that opened it, then closes or goes back."""
    import json
    from html import escape
    from urllib.parse import urlencode, urlparse
    parts = urlparse(return_to or "")
    origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
    back = f"{return_to}{'&' if '?' in return_to else '?'}{urlencode({'signedIn': connection_id if ok else ''})}" if return_to else ""
    data = json.dumps({"source": "forge-connection", "ok": ok, "said": said, "connectionId": connection_id}).replace("</", "<\\/")
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Sign in</title></head>
<body style="font-family:system-ui,sans-serif;padding:2rem"><p>{escape(said)}</p>
<script>(function(){{var d={data},o={json.dumps(origin)},b={json.dumps(back)};
if(o&&window.opener&&!window.opener.closed){{try{{window.opener.postMessage(d,o);}}catch(e){{}}window.close();}}
else if(b){{window.location.replace(b);}}}})();</script></body></html>"""
    answer = HTMLResponse(page, status_code=200 if ok else 400)
    from services.connections.oauth import CALLBACK_PATH
    answer.delete_cookie(SIGN_IN_COOKIE, path=CALLBACK_PATH)
    return answer


@callback_router.get("/api/connections/oauth/callback")
async def sign_in_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = "",
                           db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    import hmac

    from services.connections import health, oauth, runner
    try:
        claimed = oauth.read_state(state)
    except oauth.SignInError as exc:
        return _landing("", False, str(exc))
    back = claimed["return_to"]
    began = request.cookies.get(SIGN_IN_COOKIE, "")
    if not claimed["browser"] or not hmac.compare_digest(began.encode(), claimed["browser"].encode()):
        return _landing(back, False, "This sign-in was started in another browser. Press “Sign in” here.")
    try:
        org_id, user_id = uuid.UUID(claimed["org_id"]), uuid.UUID(claimed["user_id"])
        row = await S.get(db, org_id, claimed["connection_id"])
        connector = C.get(row.connector)
        if connector is None:
            raise oauth.SignInError("This connection's system is no longer offered.")
        if error or not code:
            said = runner.explain(connector, None, f"{error} {error_description}")
            raise oauth.SignInError(f"{said['said']} {said['fix']}".strip())
        # STILL AN ADMINISTRATOR: a role taken away since the sign-in began takes this away too.
        person = await db.get(PlatformUser, user_id)
        if person is None or not await _is_admin(org_id, person, db):
            raise oauth.SignInError("Only an administrator of the organisation can sign this connection in.")
        side = claimed["side"]
        keys = await S.keys_of(db, row, side)
        values = await oauth.finish(connector, keys, code)
        await S.set_keys(db, row, side, values, by=user_id, obtained=True)
        result = await health.test_side(db, row, side, alert=False)
        await db.commit()
        await _sync_previews(org_id, db)
    except (oauth.SignInError, S.ConnectionError_) as exc:
        await db.rollback()
        return _landing(back, False, f"Not signed in: {exc}")
    except Exception as exc:  # noqa: BLE001 — said to the person, never a token
        await db.rollback()
        log.warning("[connections] sign-in callback failed: %s", type(exc).__name__)
        return _landing(back, False, "Forge could not keep the sign-in. Try again.")
    said = f"Signed in. {result.get('said') or ''}".strip()
    return _landing(back, True, said + " You can close this window.", str(row.id))


@router.get("/api/orgs/{org_id}/connections/{connection_id}/setup")
async def provider_setup(org_id: uuid.UUID, connection_id: str, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from services.connections import setup
    await _member(org_id, user, db, admin=False)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    return {"items": await setup.items(db, row)}


@router.post("/api/orgs/{org_id}/connections/{connection_id}/setup/check")
async def check_setup(org_id: uuid.UUID, connection_id: str, body: CheckBody, user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from services.connections import address, setup
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    listed = await setup.check(db, row, body.key)
    await db.commit()
    resumed = await address.resume(db, row) if not setup.outstanding(listed) else []
    return {"items": listed, "resumed": resumed}


@router.post("/api/orgs/{org_id}/connections/{connection_id}/setup/register")
async def register_setup(org_id: uuid.UUID, connection_id: str, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Add every app's sign-in return address at the provider, where Forge can (its SAML bridge; Microsoft with
    the permission granted): what each side answered, and the checklist again."""
    from services.connections import address, setup
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    answers = await setup.register(db, row)
    await db.commit()
    await db.refresh(row)
    listed = await setup.items(db, row)
    resumed = await address.resume(db, row) if any(a.get("ok") is True for a in answers) else []
    if any(a.get("ok") is True for a in answers):
        await _sync_previews(org_id, db)
    return {"items": listed, "resumed": resumed,
            "answers": [{k: a.get(k) for k in ("item", "side", "ok", "said", "fix")} for a in answers]}


@router.put("/api/orgs/{org_id}/connections/{connection_id}/setup")
async def tick_setup(org_id: uuid.UUID, connection_id: str, body: TickBody, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    from services.connections import address, setup
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    if body.key not in {v["key"] for i in await setup.items(db, row) for v in i["values"]}:
        raise HTTPException(status_code=404, detail="That is not on this connection's setup list.")
    setup.mark(row, body.key, done=body.done, by=user.id)
    await db.commit()
    await db.refresh(row)
    listed = await setup.items(db, row)
    resumed = await address.resume(db, row) if body.done else []
    return {"items": listed, "resumed": resumed}


@router.post("/api/orgs/{org_id}/connections/{connection_id}/actions/{action_id}/try")
async def try_action(org_id: uuid.UUID, connection_id: str, action_id: str, body: TryBody,
                     user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Perform one action once, as a workflow step would: what it gives later steps, or what went wrong."""
    from services.connections import runner
    await _member(org_id, user, db, admin=True)
    try:
        row = await S.get(db, org_id, connection_id)
    except S.ConnectionError_ as exc:
        raise _refused(exc) from exc
    connector = C.get(row.connector)
    act = connector.action(action_id) if connector else None
    if act is None:
        raise HTTPException(status_code=404, detail="This system has no such action.")
    side = _side(body.side)
    missing = [i.label for i in act.inputs if i.required and body.inputs.get(i.name) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"Fill in: {', '.join(missing)}.")
    sent = await runner.send(connector, act.request, await S.keys_of(db, row, side), body.inputs)
    if sent.get("refreshed"):
        await S.set_keys(db, row, side, sent["refreshed"], obtained=True)
        await db.commit()
    outputs = {name: runner.pick(sent.get("answer"), path) for name, path in act.outputs} if sent["ok"] else {}
    return {"ok": sent["ok"], "status": sent["status"], "outputs": outputs, "said": sent.get("said") or "",
            "fix": sent.get("fix") or ""}
