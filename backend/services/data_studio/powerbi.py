"""Power BI, managed from Data Studio (plan 2026-12-22-data-studio-bi.md §6.2, phase 6).

The organisation connects one Power BI workspace (Connections → Power BI: a Microsoft Entra app's tenant, client ID and
secret, and the workspace's id). With it, Studio:

- lists the workspace's reports and semantic models, with who set each model up and how its last refresh went;
- refreshes the models the organisation chose after each Studio copy, so a Power BI report fed by Studio's OData feed
  (phase 4) shows the new numbers without anyone pressing Refresh;
- notices a refresh that failed and tells whoever chose it (Health shows it too);
- shows a report as a board tile. Power BI decides who sees what in it: the viewer signs in to Power BI in the tile
  ("secure embed"), so the report's own permissions and row-level security apply, and nothing goes through Studio.

UNTRIED AGAINST A REAL TENANT. Written to Microsoft's documented REST API (api.powerbi.com/v1.0/myorg) and token
endpoint and tested against stand-ins of them; the first real workspace may answer in ways the stand-ins do not. The
connection's Test is the first thing to run against one.

What it needs on Microsoft's side, said in Connections: the app registration (no API permissions need granting for a
service principal); the tenant setting that lets service principals use Power BI APIs, for a security group holding
the app; and the app added to the workspace as a Member (Contributor is enough to refresh).
"""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

import httpx

API = "https://api.powerbi.com/v1.0/myorg"
LOGIN = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SCOPE = "https://analysis.windows.net/powerbi/api/.default"
CONNECTOR = "powerbi"

#: A stand-in's transport, for tests; None in use.
_transport: httpx.AsyncBaseTransport | None = None
_TOKENS: dict[tuple[str, str], tuple[float, str]] = {}


class PowerBIProblem(Exception):
    """What went wrong, in words someone can act on."""


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30.0, transport=_transport)


def _words(status: int, body: Any, what: str) -> str:
    code = ""
    if isinstance(body, dict):
        err = body.get("error")
        code = (err.get("code") if isinstance(err, dict) else err) or ""
    if status == 401:
        return (f"Power BI did not accept the app for {what}. If the secret is right, the tenant may not let service "
                "principals use Power BI APIs: Power BI Admin portal → Tenant settings → Developer settings.")
    if status == 403:
        return (f"The app may not {what}. Add it to the workspace as a Member or Contributor (Workspace → Manage access).")
    if status == 404:
        return f"Power BI has no such thing to {what} — check the workspace id (it is in the workspace's address)."
    if status == 429:
        return f"Power BI is limiting calls right now; {what} will be tried again later."
    return f"Power BI answered {status}{f' ({code})' if code else ''} when asked to {what}."


def forget_tokens() -> None:
    _TOKENS.clear()


async def token(keys: dict[str, str]) -> str:
    tenant, client = str(keys.get("tenant_id") or "").strip(), str(keys.get("client_id") or "").strip()
    if not (tenant and client and keys.get("client_secret")):
        raise PowerBIProblem("The Power BI connection needs the tenant, the app's client ID and its secret.")
    hit = _TOKENS.get((tenant, client))
    if hit and hit[0] > time.time() + 60:
        return hit[1]
    async with _client() as c:
        try:
            r = await c.post(LOGIN.format(tenant=quote(tenant, safe="")),
                             data={"grant_type": "client_credentials", "client_id": client,
                                   "client_secret": keys["client_secret"], "scope": SCOPE})
            body = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PowerBIProblem(f"Microsoft's sign-in could not be reached ({type(exc).__name__}).") from exc
    if r.status_code != 200 or not body.get("access_token"):
        said = str(body.get("error_description") or body.get("error") or r.status_code).split("\r\n")[0][:200]
        raise PowerBIProblem(f"Microsoft did not accept the app's client ID and secret: {said}")
    _TOKENS[(tenant, client)] = (time.time() + float(body.get("expires_in") or 3600), body["access_token"])
    return body["access_token"]


async def _call(keys: dict[str, str], method: str, path: str, what: str, body: Any = None) -> tuple[int, Any]:
    t = await token(keys)
    async with _client() as c:
        try:
            r = await c.request(method, API + path, json=body, headers={"Authorization": f"Bearer {t}"})
        except httpx.HTTPError as exc:
            raise PowerBIProblem(f"Power BI could not be reached to {what} ({type(exc).__name__}).") from exc
    try:
        out = r.json() if r.content else None
    except ValueError:
        out = None
    if r.status_code >= 400:
        raise PowerBIProblem(_words(r.status_code, out, what))
    return r.status_code, out


def _ws(keys: dict[str, str]) -> str:
    ws = str(keys.get("workspace_id") or "").strip()
    if not ws:
        raise PowerBIProblem("Say which workspace: its id is in its address, app.powerbi.com/groups/<id>/…")
    return quote(ws, safe="")


def _refresh_view(r: dict[str, Any] | None) -> dict[str, Any] | None:
    if not r:
        return None
    status = str(r.get("status") or "")
    said = None
    if status == "Failed":
        import json
        try:
            ex = json.loads(r.get("serviceExceptionJson") or "{}")
            said = ex.get("errorDescription") or ex.get("errorCode")
        except ValueError:
            said = None
    # Power BI says "Unknown" while a refresh is still going.
    return {"status": {"Unknown": "Running"}.get(status, status or "Unknown"), "started": r.get("startTime"),
            "ended": r.get("endTime"), "said": said, "id": r.get("requestId") or r.get("id")}


async def last_refresh(keys: dict[str, str], dataset_id: str) -> dict[str, Any] | None:
    _, out = await _call(keys, "GET", f"/groups/{_ws(keys)}/datasets/{quote(dataset_id, safe='')}/refreshes?$top=1",
                         "read the model's refreshes")
    rows = (out or {}).get("value") or []
    return _refresh_view(rows[0] if rows else None)


async def listing(keys: dict[str, str]) -> dict[str, Any]:
    """The workspace: its name, its reports and its semantic models (with each model's last refresh)."""
    ws = _ws(keys)
    _, group = await _call(keys, "GET", f"/groups?$filter=id eq '{ws}'", "open the workspace")
    found = ((group or {}).get("value") or [])
    if not found:
        raise PowerBIProblem("The app can't see that workspace. Add it to the workspace as a Member, and check the id.")
    _, reports = await _call(keys, "GET", f"/groups/{ws}/reports", "list the workspace's reports")
    _, models = await _call(keys, "GET", f"/groups/{ws}/datasets", "list the workspace's semantic models")
    out_models = []
    for d in (models or {}).get("value") or []:
        last = None
        if d.get("isRefreshable"):
            try:
                last = await last_refresh(keys, str(d.get("id")))
            except PowerBIProblem as exc:
                last = {"status": "Unknown", "said": str(exc)}
        out_models.append({"id": d.get("id"), "name": d.get("name"), "set_up_by": d.get("configuredBy"),
                           "refreshable": bool(d.get("isRefreshable")), "last_refresh": last, "web_url": d.get("webUrl")})
    return {"workspace": {"id": found[0].get("id"), "name": found[0].get("name")},
            "reports": [{"id": r.get("id"), "name": r.get("name"), "model": r.get("datasetId"), "web_url": r.get("webUrl"),
                         "embed_url": embed_url(keys, str(r.get("id")))}
                        for r in (reports or {}).get("value") or []],
            "models": out_models}


async def refresh(keys: dict[str, str], dataset_id: str) -> None:
    """Ask Power BI to refresh one semantic model. It answers at once (202) and refreshes in its own time."""
    await _call(keys, "POST", f"/groups/{_ws(keys)}/datasets/{quote(dataset_id, safe='')}/refreshes",
                "refresh the semantic model", {"notifyOption": "NoNotification"})


def embed_url(keys: dict[str, str], report_id: str) -> str:
    """Power BI's secure embed: the viewer signs in to Power BI in the frame, and the report's own permissions apply."""
    return (f"https://app.powerbi.com/reportEmbed?reportId={quote(report_id, safe='')}"
            f"&groupId={_ws(keys)}&autoAuth=true&ctid={quote(str(keys.get('tenant_id') or ''), safe='')}")


async def check(keys: dict[str, str]) -> dict[str, Any]:
    """The connection's Test: sign in as the app, then open the workspace. Changes nothing."""
    from services.connections.checks import result
    steps = []
    try:
        await token(keys)
        steps.append({"step": "app", "ok": True, "said": "Microsoft accepted the app's client ID and secret."})
        got = await listing(keys)
    except PowerBIProblem as exc:
        steps.append({"step": "workspace" if steps else "app", "ok": False})
        return result(False, str(exc), "", steps)
    steps.append({"step": "workspace", "ok": True, "said": f"The app can see “{got['workspace']['name']}”."})
    return result(True, f"Connected to “{got['workspace']['name']}”: {len(got['reports'])} reports, "
                        f"{len(got['models'])} semantic models. Nothing was changed.", "", steps)
