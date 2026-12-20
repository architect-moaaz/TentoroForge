"""Sending a connector's requests from Forge: the Test call, a "try this action", the provider sign-in's token
exchange. The app's own runtime sends the same templates the same way (`templates/runtime/connectors/index.ts`),
so what is proven here is what the app will do.

Templates: `{{key.x}}` a connection field, `{{in.x}}` an action input, `{{uuid}}` a fresh id; filters
`|or:default` (empty → default), `|soql` (quotes escaped for a Salesforce query), `|url` (percent-encoded).
A body value that is exactly one `{{in.x}}` keeps the input's own type (a number stays a number); a value that
ends up empty is dropped from a JSON body, so an optional input left empty is not sent as "".

Errors are read with the connector's own dictionary (`explain`): what happened, and the fix, in plain words.
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any
from urllib.parse import quote

import httpx

from services.connections.connectors import Connector, Request

_TOKEN = re.compile(r"\{\{\s*([a-z_]+)(?:\.([A-Za-z0-9_]+))?((?:\|[a-z]+(?::[^}|]*)?)*)\s*\}\}")
_ONLY = re.compile(r"^\{\{\s*in\.([A-Za-z0-9_]+)\s*\}\}$")
TIMEOUT = httpx.Timeout(20.0, connect=8.0)
#: A token this close to its end is refreshed before use.
REFRESH_MARGIN_S = 120


def _value(scope: str, name: str | None, keys: dict[str, Any], inputs: dict[str, Any]) -> Any:
    if scope == "uuid":
        return str(uuid.uuid4())
    if scope == "key":
        return keys.get(name or "", "")
    if scope == "in":
        return inputs.get(name or "", "")
    return ""


def _filtered(value: Any, filters: str) -> str:
    text = "" if value is None else str(value)
    for f in [x for x in filters.split("|") if x]:
        name, _, arg = f.partition(":")
        if name == "or" and not text:
            text = arg
        elif name == "soql":
            text = text.replace("\\", "\\\\").replace("'", "\\'")
        elif name == "url":
            text = quote(text, safe="")
    return text


def fill(template: Any, keys: dict[str, Any], inputs: dict[str, Any] | None = None) -> Any:
    """A template with its values put in. Strings are filled; dicts and lists filled throughout."""
    inputs = inputs or {}
    if isinstance(template, str):
        only = _ONLY.match(template)
        if only:
            v = inputs.get(only.group(1))
            return "" if v is None else v
        return _TOKEN.sub(lambda m: _filtered(_value(m.group(1), m.group(2), keys, inputs), m.group(3) or ""), template)
    if isinstance(template, dict):
        out = {k: fill(v, keys, inputs) for k, v in template.items()}
        return {k: v for k, v in out.items() if not _empty(v)}
    if isinstance(template, list):
        out = [fill(v, keys, inputs) for v in template]
        return [v for v in out if not _empty(v)]
    return template


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == {} or (isinstance(v, list) and len(v) == 0)


def pick(answer: Any, path: str) -> Any:
    """`records.0.Id` out of an answer."""
    node = answer
    for part in [p for p in str(path or "").split(".") if p]:
        if isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    return node


def explain(connector: Connector, status: int | None, text: str) -> dict[str, str]:
    """What an answer means, from the connector's own dictionary. {said, fix} — the provider's words when no rule
    matches, so nothing is hidden."""
    probe = f"{status or ''} {text or ''}".strip()
    for rule in connector.errors:
        try:
            if re.search(rule.match, probe, re.IGNORECASE):
                return {"said": rule.said, "fix": rule.fix}
        except re.error:
            continue
    first = " ".join(str(text or "").split())[:240]
    return {"said": f"{connector.name} answered {status}" + (f": {first}" if first else "") if status
            else (first or f"{connector.name} could not be reached."), "fix": ""}


# --------------------------------------------------------------------------- #
# Provider sign-in tokens
# --------------------------------------------------------------------------- #

def token_due(keys: dict[str, Any]) -> bool:
    """A provider sign-in's access token is missing or about to end, and there is a refresh token to renew it."""
    if not keys.get("refresh_token"):
        return False
    if not keys.get("access_token"):
        return True
    try:
        return float(keys.get("expires_at") or 0) - REFRESH_MARGIN_S < time.time()
    except (TypeError, ValueError):
        return True


def _token_values(connector: Connector, body: dict[str, Any], keys: dict[str, Any]) -> dict[str, str]:
    """The token answer as connection fields: only fields the connector has, under the names it keeps them."""
    o = connector.oauth
    got: dict[str, str] = {"access_token": str(body.get("access_token") or ""), "issued_at": str(int(time.time()))}
    if body.get("refresh_token"):
        got["refresh_token"] = str(body["refresh_token"])
    if body.get("expires_in"):
        try:
            got["expires_at"] = str(int(time.time() + float(body["expires_in"])))
        except (TypeError, ValueError):
            pass
    for name in (o.keep if o else ()):
        if body.get(name):
            got[name] = str(body[name])
    names = {f.name for f in connector.fields}
    out = {(o.field_for(k) if o else k): v for k, v in got.items()}
    return {k: v for k, v in out.items() if k in names}


async def token_request(connector: Connector, keys: dict[str, Any], data: dict[str, str],
                        http: httpx.AsyncClient | None = None) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """(new token values, None) or (None, {said, fix})."""
    assert connector.oauth is not None
    url = fill(connector.oauth.token_url, keys)
    if connector.origin != "built-in" and not _public(url):
        return None, {"said": f"{connector.name}'s sign-in address is not on the public internet, so Forge will not call it.",
                      "fix": "Check the address the connection is set up with."}
    auth = None
    data = dict(data)
    cid = str(keys.get(connector.oauth.client_id_field) or "")
    secret = str(keys.get(connector.oauth.client_secret_field) or "")
    if connector.oauth.secret_in_body:
        data.update(client_id=cid, client_secret=secret)
    else:
        auth = httpx.BasicAuth(cid, secret)
    try:
        async with (_own(http)) as c:
            r = await c.post(url, data=data, auth=auth, headers={"Accept": "application/json"})
        body = r.json() if r.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        return None, explain(connector, None, type(exc).__name__)
    if r.status_code >= 300 or not isinstance(body, dict) or not body.get("access_token"):
        detail = f"{(body or {}).get('error', '')} {(body or {}).get('error_description', '')}" if isinstance(body, dict) else r.text
        return None, explain(connector, r.status_code, detail)
    return _token_values(connector, body, keys), None


async def refresh(connector: Connector, keys: dict[str, Any], http: httpx.AsyncClient | None = None):
    field = connector.oauth.field_for("refresh_token") if connector.oauth else "refresh_token"
    data = {"grant_type": "refresh_token", "refresh_token": str(keys.get(field) or "")}
    if connector.oauth and connector.oauth.scopes:
        data["scope"] = " ".join(connector.oauth.scopes)
    return await token_request(connector, keys, data, http)


class _own:
    """An httpx client: the one given, or a fresh one closed after use."""

    def __init__(self, http: httpx.AsyncClient | None):
        self.http, self.mine = http, None

    async def __aenter__(self) -> httpx.AsyncClient:
        if self.http is not None:
            return self.http
        self.mine = httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False)
        return self.mine

    async def __aexit__(self, *exc: Any) -> None:
        if self.mine is not None:
            await self.mine.aclose()


# --------------------------------------------------------------------------- #
# One request
# --------------------------------------------------------------------------- #

def build(connector: Connector, request: Request, keys: dict[str, Any], inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    """The request as it will be sent: method, url, headers, query, json/data, auth. No sending."""
    base = fill(connector.base_url, keys).rstrip("/")
    path = fill(request.path, keys, inputs)
    url = path if re.match(r"^https?://", path) else (base + (path if path.startswith(("/", ".", "?")) or not path else "/" + path))
    headers = {"Accept": "application/json", **{k: str(fill(v, keys, inputs)) for k, v in request.headers}}
    query = {k: str(v) for k, v in ((k, fill(v, keys, inputs)) for k, v in request.query) if v not in ("", None)}
    out: dict[str, Any] = {"method": request.method, "url": url, "headers": headers, "params": query, "auth": None}
    a = connector.auth
    if a.kind == "bearer":
        headers["Authorization"] = f"Bearer {keys.get(a.token, '')}"
    elif a.kind == "oauth2":
        headers["Authorization"] = f"Bearer {keys.get('access_token', '')}"
    elif a.kind == "basic":
        out["auth"] = (str(keys.get(a.user, "")), str(keys.get(a.password, "")))
    elif a.kind == "header":
        headers[a.name] = str(keys.get(a.token, ""))
    elif a.kind == "query":
        query[a.name] = str(keys.get(a.token, ""))
    if request.body is not None and request.method != "GET":
        body = fill(request.body, keys, inputs)
        if request.body_type == "form":
            # As the app's runtime sends a form: true/false in lower case, as JSON writes them.
            out["data"] = {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in (body or {}).items()}
        else:
            out["json"] = body
    return out


def _public(url: str) -> bool:
    from urllib.parse import urlparse

    from services.smith.web import _public_host
    parsed = urlparse(url)
    host = parsed.hostname or ""
    return parsed.scheme in ("http", "https") and "." in host and _public_host(host)


async def send(connector: Connector, request: Request, keys: dict[str, Any], inputs: dict[str, Any] | None = None,
               *, http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Send one request. {ok, status, answer, said, fix, refreshed}; `refreshed` holds new token values to keep."""
    refreshed: dict[str, str] | None = None
    if connector.auth.kind == "oauth2":
        if not keys.get("access_token") and not keys.get("refresh_token"):
            return {"ok": False, "status": None, "answer": None, "refreshed": None,
                    "said": f"{connector.name} is not signed in yet.", "fix": "Press “Sign in” on this connection."}
        if token_due(keys) and connector.oauth:
            refreshed, err = await refresh(connector, keys, http)
            if err:
                return {"ok": False, "status": None, "answer": None, "refreshed": None, **err}
            keys = {**keys, **refreshed}
    spec = build(connector, request, keys, inputs)
    if connector.origin != "built-in" and not _public(spec["url"]):
        # A documentation-made connector's address may be filled from a key: it is checked here, as sent.
        return {"ok": False, "status": None, "answer": None, "refreshed": refreshed,
                "said": f"{connector.name}'s address is not on the public internet, so Forge will not call it.",
                "fix": "Check the address the connection is set up with."}
    try:
        async with _own(http) as c:
            r = await c.request(spec["method"], spec["url"], headers=spec["headers"], params=spec["params"] or None,
                                json=spec.get("json"), data=spec.get("data"), auth=spec["auth"])
    except httpx.HTTPError as exc:
        return {"ok": False, "status": None, "answer": None, "refreshed": refreshed, **explain(connector, None, f"{type(exc).__name__} {exc}")}
    try:
        answer: Any = r.json() if r.content else None
    except ValueError:
        answer = r.text[:2000]
    ok = (r.status_code in request.ok) if request.ok else 200 <= r.status_code < 300
    out = {"ok": ok, "status": r.status_code, "answer": answer, "refreshed": refreshed, "said": "", "fix": ""}
    if not ok:
        out.update(explain(connector, r.status_code, r.text[:2000]))
    return out


__all__ = ["build", "explain", "fill", "pick", "refresh", "send", "token_due", "token_request"]
