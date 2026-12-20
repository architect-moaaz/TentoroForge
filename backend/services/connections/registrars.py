"""Adding the apps' sign-in return addresses at the provider, where Forge can, so nobody copies them by hand.

A setup item names its registrar (`SetupItem.registers`); each is given one side's keys and every address that
side's apps sign in at, and answers {ok, said, fix, obtained?} — `obtained` being values the connection keeps
(fields nobody types).

- "saml_bridge": the platform's own SAML bridge (`services.sso.jackson_client`). The connection's identity
  provider is registered once per side, allowing every app address; registering again keeps the client ID and
  secret, so a new app or a new address is one more call. Nothing changes at the identity provider.
- "microsoft_graph": the client's own app registration in Entra, through Microsoft Graph with the app's own
  keys (client credentials). Addresses are added, never removed. This needs a permission the client grants
  (`Application.ReadWrite.OwnedBy` with the app its own owner, or `Application.ReadWrite.All`); without it
  Microsoft answers 403 and the addresses are added by hand as before.

Google and LinkedIn have no interface for this: their addresses stay checked and ticked.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: What the button says, per registrar.
LABELS = {"saml_bridge": "Allow them at the bridge", "microsoft_graph": "Add them for me at Microsoft"}

GRAPH = "https://graph.microsoft.com/v1.0"


def _out(ok: bool | None, said: str, fix: str = "", **more: Any) -> dict[str, Any]:
    return {"ok": ok, "said": said, "fix": fix, **more}


async def register(registrar: str, *, tenant: str, label: str, keys: dict[str, str], urls: list[str],
                   http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Add `urls` at the provider for one side. Never raises."""
    try:
        if registrar == "saml_bridge":
            return await _saml_bridge(tenant=tenant, label=label, keys=keys, urls=urls)
        if registrar == "microsoft_graph":
            return await _microsoft_graph(keys=keys, urls=urls, http=http)
    except Exception as exc:  # noqa: BLE001 — said in words, never a 500
        logger.warning("[connections] %s could not add addresses: %s", registrar, type(exc).__name__, exc_info=True)
        return _out(None, f"Forge could not add the addresses ({type(exc).__name__}).", "Try again in a minute.")
    return _out(None, "Forge cannot add these addresses itself.", "Add them at the provider, then tick them.")


# --------------------------------------------------------------------------- #
# The platform's SAML bridge
# --------------------------------------------------------------------------- #

async def _saml_bridge(*, tenant: str, label: str, keys: dict[str, str], urls: list[str]) -> dict[str, Any]:
    from services.sso import jackson_client
    if not jackson_client.configured():
        return _out(False, "This platform does not host its SAML bridge yet.",
                    "The platform's operator sets JACKSON_URL and JACKSON_API_KEY (docker compose --profile sso).")
    xml, url = str(keys.get("metadata_xml") or "").strip(), str(keys.get("metadata_url") or "").strip()
    if not xml and not url:
        return _out(False, "The identity provider's metadata is not saved yet.",
                    "Paste its metadata address (or the file) in the keys, then press Test.")
    if not urls:
        return _out(None, "No app signs in with this connection on this side yet.",
                    "Choose it in an app's Connections tab; Forge allows that app's addresses on the next Test.")
    try:
        obtained = await asyncio.to_thread(jackson_client.register_connection, tenant, urls, metadata_xml=xml,
                                           metadata_url="" if xml else url, name=label)
    except (RuntimeError, ValueError) as exc:
        text = str(exc)
        if "metadata" in text.lower() or re.search(r"\b4\d\d\b", text):
            return _out(False, "The SAML bridge did not take the identity provider's metadata.",
                        "Check the metadata address opens the provider's XML, or paste the file instead.", detail=text[:200])
        return _out(False, f"The SAML bridge refused: {text[:200]}", "Try again in a minute.")
    return _out(True, f"The bridge allows {len(urls)} address{'es' if len(urls) != 1 else ''}.", obtained=obtained)


# --------------------------------------------------------------------------- #
# Microsoft Entra, through Microsoft Graph
# --------------------------------------------------------------------------- #

def _tenant_of(keys: dict[str, str]) -> str:
    """The directory from the sign-in address (https://login.microsoftonline.com/<tenant>/v2.0); "" for any account."""
    m = re.match(r"https://login\.microsoftonline\.com/([^/]+)/", str(keys.get("issuer") or "") + "/")
    tenant = m.group(1) if m else ""
    return "" if tenant.lower() in ("common", "organizations", "consumers") else tenant


async def _microsoft_graph(*, keys: dict[str, str], urls: list[str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    from services.connections.runner import _own, explain
    from services.connections import connectors as C
    tenant = _tenant_of(keys)
    if not tenant:
        return _out(False, "Forge needs your Microsoft directory to add addresses.",
                    "Put your directory in the sign-in address: https://login.microsoftonline.com/<tenant>/v2.0.")
    if not keys.get("client_id") or not keys.get("client_secret"):
        return _out(False, "Save the client ID and secret first.", "Then press “Add them for me” again.")
    if not urls:
        return _out(None, "No app signs in with this connection on this side yet.")
    ms = C.get("microsoft")
    async with _own(http) as c:
        r = await c.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                         data={"grant_type": "client_credentials", "client_id": keys["client_id"],
                               "client_secret": keys["client_secret"], "scope": "https://graph.microsoft.com/.default"})
        body = _json(r)
        if r.status_code != 200 or not body.get("access_token"):
            e = explain(ms, r.status_code, f"{body.get('error', '')} {body.get('error_description', '')}")
            return _out(False, e["said"], e["fix"])
        auth = {"Authorization": f"Bearer {body['access_token']}"}
        app_id = keys["client_id"].replace("'", "''")
        r = await c.get(f"{GRAPH}/applications(appId='{app_id}')", params={"$select": "id,web"}, headers=auth)
        if r.status_code in (401, 403):
            return _out(False, "Microsoft let Forge in, but the app may not change its own registration.",
                        "Give the app the Microsoft Graph application permission Application.ReadWrite.OwnedBy (and make "
                        "it an owner of itself) or Application.ReadWrite.All, and grant admin consent. Or add the "
                        "addresses by hand and tick them.")
        if r.status_code != 200:
            e = explain(ms, r.status_code, str(_json(r).get("error", {}).get("message", "")))
            return _out(False, e["said"], e["fix"])
        found = _json(r)
        have = [str(u) for u in ((found.get("web") or {}).get("redirectUris") or [])]
        adding = [u for u in dict.fromkeys(urls) if u not in have]
        if not adding:
            return _out(True, "Microsoft already has every address.")
        r = await c.patch(f"{GRAPH}/applications/{found['id']}", json={"web": {"redirectUris": have + adding}},
                          headers={**auth, "Content-Type": "application/json"})
        if r.status_code in (401, 403):
            return _out(False, "Microsoft let Forge read the app, but not change it.",
                        "Grant admin consent for Application.ReadWrite.OwnedBy (with the app its own owner) or "
                        "Application.ReadWrite.All. Or add the addresses by hand and tick them.")
        if r.status_code not in (200, 204):
            e = explain(ms, r.status_code, str(_json(r).get("error", {}).get("message", "")))
            return _out(False, e["said"], e["fix"])
    return _out(True, f"Added {len(adding)} address{'es' if len(adding) != 1 else ''} at Microsoft.")


def _json(r: httpx.Response) -> dict[str, Any]:
    try:
        out = r.json()
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


__all__ = ["LABELS", "register"]
