"""Test: a harmless call that proves one side of a connection, with the answer in plain words and the fix.

Each kind of system is proven the way it can be without sending anything to anyone:
- a mail server: sign in to it (no mail is sent); Microsoft 365 mail: the app's own sign-in at the directory,
  then the mailbox's sign-in renewed; Resend: its domains listed;
- sign-in: the provider answers as a sign-in service and knows the client (`sign_in_settings.check_oidc`);
- Google Maps: one address looked up; Mews: the property's configuration read;
- a business system: the connector's own test call (`Connector.test`), signing in again when its token ended.

`ok` is True when proven, False when refused (the answer says why and what to do), None when the system answered
in a way that proves nothing either way. A result is kept on the connection per side and never holds a key.
"""
from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import ssl
from datetime import datetime, timezone
from typing import Any

import httpx

from services.connections import connectors as C
from services.connections import runner

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def result(ok: bool | None, said: str, fix: str = "", steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"ok": ok, "said": said, "fix": fix, "steps": steps or [], "at": _now()}


def _refused(connector: C.Connector, status: int | None, text: str, steps: list | None = None) -> dict[str, Any]:
    e = runner.explain(connector, status, text)
    return result(False, e["said"], e["fix"], steps)


# --------------------------------------------------------------------------- #
# Mail
# --------------------------------------------------------------------------- #

def _smtp_sign_in(host: str, port: int, user: str, password: str) -> None:
    """Connect, encrypt, sign in, leave. Raises what the server said."""
    context = ssl.create_default_context()
    if port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
    try:
        server.ehlo()
        if port != 465 and server.has_extn("starttls"):
            server.starttls(context=context)
            server.ehlo()
        if user:
            server.login(user, password)
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001 — leaving politely is not the test
            server.close()


async def _smtp(connector: C.Connector, keys: dict[str, str]) -> dict[str, Any]:
    host = keys.get("SMTP_HOST", "")
    try:
        port = int(keys.get("SMTP_PORT") or 587)
    except ValueError:
        return result(False, "The port is not a number.", "Use 587, or 465 for SSL.")
    try:
        await asyncio.to_thread(_smtp_sign_in, host, port, keys.get("SMTP_USER", ""), keys.get("SMTP_PASSWORD", ""))
    except smtplib.SMTPAuthenticationError as exc:
        return _refused(connector, exc.smtp_code, (exc.smtp_error or b"").decode("utf-8", "replace"))
    except smtplib.SMTPException as exc:
        return _refused(connector, None, str(exc))
    except OSError as exc:
        return _refused(connector, None, f"{type(exc).__name__} {exc}")
    who = keys.get("SMTP_USER")
    return result(True, f"{host} accepted the sign-in{f' as {who}' if who else ''}. No mail was sent.")


async def _msgraph(connector: C.Connector, keys: dict[str, str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    from services import msgraph_sign_in as signin
    steps: list[dict[str, Any]] = []
    tenant = keys.get("MSGRAPH_TENANT_ID", "")
    base = f"https://login.microsoftonline.com/{runner.quote(tenant, safe='')}/oauth2/v2.0/token"
    async with runner._own(http) as c:
        try:
            r = await c.post(base, data={"grant_type": "client_credentials", "client_id": keys.get("MSGRAPH_CLIENT_ID", ""),
                                         "client_secret": keys.get("MSGRAPH_CLIENT_SECRET", ""),
                                         "scope": "https://graph.microsoft.com/.default"})
            body = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            return _refused(connector, None, type(exc).__name__)
        if r.status_code != 200:
            steps.append({"step": "app", "ok": False})
            return _refused(connector, r.status_code, f"{body.get('error', '')} {body.get('error_description', '')}", steps)
        steps.append({"step": "app", "ok": True, "said": "Microsoft accepted the app's client ID and secret."})
        if not keys.get("MSGRAPH_REFRESH_TOKEN"):
            return result(None, "Microsoft accepted the app, but no mailbox has signed in yet.",
                          "Press “Sign in” to sign in the mailbox the app sends from.", steps)
        # The mailbox's own sign-in, renewed as the app renews it; Microsoft answers with a new refresh token,
        # kept so the app's next renewal starts from it.
        try:
            r = await c.post(base, data={"grant_type": "refresh_token", "client_id": keys.get("MSGRAPH_CLIENT_ID", ""),
                                         "client_secret": keys.get("MSGRAPH_CLIENT_SECRET", ""),
                                         "refresh_token": keys["MSGRAPH_REFRESH_TOKEN"],
                                         "scope": "offline_access https://graph.microsoft.com/Mail.Send"})
            body = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            return _refused(connector, None, type(exc).__name__, steps)
    if r.status_code != 200 or not body.get("access_token"):
        steps.append({"step": "mailbox", "ok": False})
        e = runner.explain(connector, r.status_code, f"{body.get('error', '')} {body.get('error_description', '')}")
        return result(False, e["said"], e["fix"] or "Press “Sign in” again to sign the mailbox in.", steps)
    mailbox = ""
    try:
        claims = signin._claims(str(body["access_token"]))
        mailbox = str(claims.get("upn") or claims.get("preferred_username") or claims.get("unique_name") or "")
    except Exception:  # noqa: BLE001 — the name is a courtesy
        pass
    steps.append({"step": "mailbox", "ok": True})
    sender = signin.address_of(keys.get("FORGE_EMAIL_FROM", ""))
    if mailbox and sender and sender.lower() != mailbox.lower():
        out = result(False, f"The mailbox signed in is {mailbox}, but “Send as” is {sender}.",
                     f"Set “Send as” to {mailbox}: Microsoft sends only as the signed-in mailbox.", steps)
    else:
        out = result(True, f"Microsoft accepted the app and the mailbox{f' {mailbox}' if mailbox else ''}. No mail was sent.",
                     steps=steps)
    if body.get("refresh_token"):
        import time as _t
        out["refreshed"] = {"MSGRAPH_REFRESH_TOKEN": str(body["refresh_token"]),
                            "MSGRAPH_REFRESH_TOKEN_ISSUED_AT": str(int(_t.time()))}
    return out


# --------------------------------------------------------------------------- #
# Sign-in, Maps, Mews
# --------------------------------------------------------------------------- #

async def _sign_in(connector: C.Connector, keys: dict[str, str], redirect_uri: str, http: httpx.AsyncClient | None) -> dict[str, Any]:
    from services.sign_in_settings import check_oidc
    issuer = keys.get("issuer") or connector.fixed_issuer()
    if connector.id == "microsoft" and not keys.get("issuer"):
        issuer = "https://login.microsoftonline.com/common/v2.0"
    out = await check_oidc(name=connector.name.removesuffix(" sign-in"), issuer=issuer, client_id=keys.get("client_id", ""),
                           client_secret=keys.get("client_secret", ""), redirect_uri=redirect_uri,
                           secret_in_body=connector.id == "linkedin", http=http)
    fix = "" if out.get("ok") else runner.explain(connector, None, out.get("said", "")).get("fix", "")
    return result(out.get("ok"), out.get("said", ""), fix, out.get("steps"))


async def _saml(connector: C.Connector, keys: dict[str, str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    """The identity provider's metadata read, and the bridge's registration of it (made just before, by
    `services.connections.health.test_side`, which keeps the client ID it gives)."""
    from services.sso import jackson_client
    steps: list[dict[str, Any]] = []
    xml, url = str(keys.get("metadata_xml") or "").strip(), str(keys.get("metadata_url") or "").strip()
    if not xml and not url:
        return result(False, "Add the identity provider's SAML metadata: its address, or the file.",
                      "Your identity provider shows it on the SAML application's page (often “federation metadata”).")
    if not xml:
        try:
            async with runner._own(http) as c:
                r = await c.get(url)
            xml = r.text if r.status_code == 200 else ""
        except httpx.HTTPError:
            xml = ""
        if not xml:
            return result(False, f"{url} could not be read.", "Check the metadata address opens in a browser.", steps)
    entity = re.search(r"entityID\s*=\s*\"([^\"]+)\"", xml)
    sso_at = re.search(r"SingleSignOnService[^>]*Location\s*=\s*\"([^\"]+)\"", xml)
    if not entity or not sso_at:
        e = runner.explain(connector, None, "not SAML")
        return result(False, e["said"], e["fix"], steps)
    steps.append({"step": "metadata", "ok": True})
    if not jackson_client.configured():
        e = runner.explain(connector, None, "bridge is not hosted")
        return result(None, f"The metadata names {entity.group(1)}. {e['said']}", e["fix"], steps)
    if not keys.get("client_id"):
        return result(None, f"The metadata names {entity.group(1)}. No app signs in with this connection here yet, "
                            "so the bridge has nothing to allow.",
                      "Choose it in an app's Connections tab, then press Test again.", steps)
    steps.append({"step": "bridge", "ok": True})
    return result(True, f"The metadata names {entity.group(1)}, signing in at {sso_at.group(1)}; the bridge has it. "
                        "Give your identity provider the values under Provider setup.", steps=steps)


async def _maps(connector: C.Connector, keys: dict[str, str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    sent = await runner.send(connector, connector.test, keys, http=http)
    answer = sent.get("answer") if isinstance(sent.get("answer"), dict) else {}
    status = str(answer.get("status") or "")
    if sent["ok"] and status in ("OK", "ZERO_RESULTS"):
        return result(True, "Google accepted the key and found an address with it.")
    if sent["status"] is None:
        return result(False, sent["said"], sent["fix"])
    return _refused(connector, sent["status"], f"{status} {answer.get('error_message', '')}")


async def _mews(connector: C.Connector, keys: dict[str, str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    if not keys.get("MEWS_ACCESS_TOKEN"):
        return result(None, "The client token is saved. Mews proves it together with a property's access token.",
                      "Add the property's access token, or add properties on the app's Mews page; each is tested there.")
    live = str(keys.get("MEWS_ENVIRONMENT") or "demo").lower() == "production"
    host = "https://api.mews.com" if live else "https://api.mews-demo.com"
    async with runner._own(http) as c:
        try:
            r = await c.post(f"{host}/api/connector/v1/configuration/get",
                             json={"ClientToken": keys.get("MEWS_CLIENT_TOKEN", ""), "AccessToken": keys["MEWS_ACCESS_TOKEN"],
                                   "Client": keys.get("MEWS_CLIENT") or "Forge"})
        except httpx.HTTPError as exc:
            return _refused(connector, None, type(exc).__name__)
    if r.status_code == 200:
        try:
            name = ((r.json().get("Enterprise") or {}).get("Name")) or ""
        except ValueError:
            name = ""
        return result(True, f"Mews accepted the tokens{f' for {name}' if name else ''} ({'live' if live else 'demo'}).")
    return _refused(connector, r.status_code, r.text[:500])


# --------------------------------------------------------------------------- #
# Any connector with a test call
# --------------------------------------------------------------------------- #

async def _call(connector: C.Connector, keys: dict[str, str], http: httpx.AsyncClient | None) -> dict[str, Any]:
    if connector.test is None:
        missing = connector.missing(keys)
        if missing:
            return result(False, f"{connector.name} needs: {', '.join(missing)}.")
        return result(None, f"{connector.name} has no harmless call to test with. Its first real use will prove it.")
    sent = await runner.send(connector, connector.test, keys, http=http)
    out = (result(True, f"{connector.name} answered the test call: the connection works.") if sent["ok"]
           else result(False, sent["said"], sent["fix"]))
    if sent.get("refreshed"):
        out["refreshed"] = sent["refreshed"]
    return out


async def run(connector: C.Connector, keys: dict[str, str], *, redirect_uri: str = "",
              http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Test one side's keys. Never raises: a check that broke says so."""
    if not keys:
        return result(False, "No keys are saved on this side yet.", "Add them, then press Test.")
    missing = connector.missing(keys)
    if missing and connector.serves != C.SYSTEM:
        return result(False, f"{connector.name} needs: {', '.join(missing)}.", "Fill them in, then press Test.")
    try:
        if connector.id == "smtp":
            return await _smtp(connector, keys)
        if connector.id == "msgraph":
            return await _msgraph(connector, keys, http)
        if connector.id == "saml":
            return await _saml(connector, keys, http)
        if connector.serves == C.SIGN_IN:
            return await _sign_in(connector, keys, redirect_uri, http)
        if connector.id == "google_maps":
            return await _maps(connector, keys, http)
        if connector.id == "mews":
            return await _mews(connector, keys, http)
        if connector.id == "powerbi":
            from services.data_studio import powerbi
            return await powerbi.check(keys)
        return await _call(connector, keys, http)
    except Exception as exc:  # noqa: BLE001 — a check that broke is said, never a 500
        logger.exception("[connections] testing %s failed", connector.id)
        return result(None, f"The test could not finish ({type(exc).__name__}).", "Try again in a minute.")


__all__ = ["result", "run"]
