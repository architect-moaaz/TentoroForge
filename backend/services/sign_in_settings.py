"""App settings → Sign-in: how people sign in to one application, with no code.

What the owner sees and changes here is the same `security.signIn` Smith
changes when asked, through the same seams (`sign_in_connect.connect`,
`sign_in_change.set_ways / edit_entry / remove_entry`), so a provider added
by hand and one added by asking are one thing, versioned and projected alike.

THE KEYS ARE THE APP'S OWN. A provider's client id, secret and issuer are
saved under this application alone (`services.sign_in_keys`): never into the
Blueprint, never into a file but the app's `.env.local`, never answered back.
What is answered is whether each is set and from where — the issuer alone is
shown in full, because it is an address, not a secret. Keys set on the
organisation's Integrations page before this existed still count.

THE CHECK PROVES THE KEYS WITHOUT A PERSON. The issuer's discovery document
says it is a sign-in service; a token request with a code that cannot be
right then says whether the client is known: `invalid_grant` means the client
id and secret were accepted (only the code was wrong), `invalid_client` or
`unauthorized_client` that they were not. The result is said in words and
kept, until the keys change, so the settings show which providers are proven.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: The code the check sends: never a real one, so the token endpoint can only
#: refuse it — and how it refuses says whether it knew the client.
CHECK_CODE = "forge-connection-check"

_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_MS_TENANT = re.compile(r"^https://login\.microsoftonline\.com/([^/]+)/v2\.0/?$", re.I)
_ANY_TENANT = ("common", "organizations", "consumers")

#: The cards the settings offer, in the order shown. `asks`: what the owner
#: pastes beyond the client id and secret. `console`: where the keys are made.
CARDS: tuple[dict[str, Any], ...] = (
    {"provider": "google", "name": "Google", "kind": "oidc", "asks": [],
     "console": "https://console.cloud.google.com/apis/credentials",
     "steps": "In Google Cloud, open APIs & Services → Credentials → Create credentials → OAuth client ID, "
              "choose Web application, and add each redirect address below under Authorised redirect URIs."},
    {"provider": "microsoft", "name": "Microsoft", "kind": "oidc", "asks": ["tenant"],
     "console": "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
     "steps": "In Microsoft Entra, open App registrations → New registration, add each redirect address below as a "
              "Web redirect URI, then make a client secret under Certificates & secrets."},
    {"provider": "linkedin", "name": "LinkedIn", "kind": "oidc", "asks": [],
     "console": "https://www.linkedin.com/developers/apps",
     "steps": "In LinkedIn Developers, create an app, add the product \"Sign In with LinkedIn using OpenID Connect\", "
              "and add each redirect address below under Auth → Authorized redirect URLs."},
    {"provider": "okta", "name": "Okta", "kind": "oidc", "asks": ["issuer"],
     "console": "https://help.okta.com/en-us/content/topics/apps/apps_app_integration_wizard_oidc.htm",
     "steps": "In Okta's admin console, open Applications → Create App Integration → OIDC → Web Application, "
              "and add each redirect address below as a sign-in redirect URI."},
    {"provider": "oidc", "name": "OpenID Connect", "kind": "oidc", "asks": ["issuer"], "console": "",
     "steps": "In your identity provider, register a web application (confidential client) with each redirect "
              "address below, and copy its issuer address, client ID and client secret."},
    {"provider": "saml", "name": "SAML", "kind": "saml", "asks": ["metadata"], "console": "",
     "steps": "In your identity provider, create a SAML application. Give it each redirect address below, then copy "
              "its metadata URL (or download the metadata file) and add it here."},
)


class SettingsRefused(ValueError):
    """What the owner asked cannot be done, said in words. `status` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# The Blueprint, read and changed through Smith's seams
# --------------------------------------------------------------------------- #

def _load(output_dir: str | Path | None):
    from services.blueprint.service import BlueprintService
    if not output_dir:
        raise SettingsRefused("This app has not been built yet.", 409)
    try:
        return BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError as exc:
        raise SettingsRefused("This app has no Blueprint yet.", 409) from exc


def _app_root(output_dir: str | Path) -> Path | None:
    root = Path(output_dir) / "app"
    return root if root.is_dir() else None


def _entries(doc: dict) -> list[dict]:
    si = (doc.get("security") or {}).get("signIn") or {}
    return [e for e in si.get("sso") or [] if isinstance(e, dict) and e.get("id")]


def _entry(doc: dict, entry_id: str) -> dict:
    e = next((e for e in _entries(doc) if str(e.get("id")) == str(entry_id)), None)
    if e is None:
        raise SettingsRefused("This app has no such sign-in provider.", 404)
    return e


def _card(provider: str) -> dict:
    """The card for an entry's provider (`entra` is Microsoft's older word)."""
    p = "microsoft" if provider == "entra" else provider
    return next((c for c in CARDS if c["provider"] == p), CARDS[4])


def add_provider(output_dir: str, provider: str, *, name: str = "") -> dict:
    """A new provider entry, through Smith's own connect."""
    from services.smith import sign_in_connect
    svc = _load(output_dir)
    try:
        out = sign_in_connect.connect(svc, provider=provider, name=name, output_dir=str(output_dir))
    except sign_in_connect.NoSignInAdapter as exc:
        raise SettingsRefused(f"{provider!r} is not a sign-in provider this app can use.") from exc
    return {"entry": out["entry"], "name": out["name"]}


def change_ways(output_dir: str, *, password: bool | None, magic_link: bool | None) -> dict:
    from services.smith.sign_in_change import SignInRefused, set_ways
    svc = _load(output_dir)
    try:
        return set_ways(svc, password=password, magic_link=magic_link, asked="App settings → Sign-in",
                        app_root=_app_root(output_dir))
    except SignInRefused as exc:
        raise SettingsRefused(str(exc)) from exc


def change_authenticator(output_dir: str, role: str, level: str) -> dict:
    """A role's two-step sign-in, through Smith's own seam (`sign_in_change.set_role_authenticator`)."""
    from services.smith.sign_in_change import SignInRefused, set_role_authenticator
    svc = _load(output_dir)
    try:
        return set_role_authenticator(svc, role, level, asked="App settings → Sign-in", app_root=_app_root(output_dir))
    except SignInRefused as exc:
        raise SettingsRefused(str(exc)) from exc


def change_provider(output_dir: str, entry_id: str, changes: dict[str, Any]) -> dict | None:
    """One provider's settings, through Smith's own `edit_entry`. Nothing to
    change: nothing written."""
    from services.smith.sign_in_change import SignInRefused, edit_entry
    keys = ("name", "domains", "provisioning", "sign_up_role", "role_map", "role_claim", "role_default")
    said = {k: changes[k] for k in keys if changes.get(k) is not None}
    if not said:
        return None
    svc = _load(output_dir)
    _entry(svc.doc, entry_id)
    try:
        return edit_entry(svc, entry_id, asked="App settings → Sign-in", app_root=_app_root(output_dir), **said)
    except SignInRefused as exc:
        raise SettingsRefused(str(exc)) from exc


def remove_provider(output_dir: str, entry_id: str) -> dict:
    from services.smith.sign_in_change import SignInRefused, remove_entry
    svc = _load(output_dir)
    _entry(svc.doc, entry_id)
    try:
        return remove_entry(svc, entry_id, asked="App settings → Sign-in", app_root=_app_root(output_dir))
    except SignInRefused as exc:
        raise SettingsRefused(str(exc)) from exc


# --------------------------------------------------------------------------- #
# The keys: the app's own rows, over the organisation's
# --------------------------------------------------------------------------- #

def _names(entry_id: str) -> dict[str, str]:
    from services.blueprint.projection import sso_secret_names
    n = sso_secret_names(entry_id)
    return {"issuer": n["issuerKey"], "clientId": n["clientIdKey"], "clientSecret": n["clientSecretKey"]}


async def _rows(db: Any, project: Any, names: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the organisation's rows, the app's own) holding a value, by name."""
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.sign_in_keys import scope_for, split_rows
    rows = (await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == project.org_id, PlatformIntegration.key.in_(names),
        PlatformIntegration.value_ct.isnot(None)))).scalars().all()
    org, own = split_rows(rows, scope_for(project.short_id))
    return {r.key: r for r in org}, {r.key: r for r in own}


def _plain(row: Any) -> str:
    """One row's value, in memory only — for the issuer shown and the check."""
    from services.platform_integrations_crypto import CryptoError, decrypt
    if row is None:
        return ""
    try:
        return decrypt(row.provider, row.value_ct, row.value_iv)
    except CryptoError:
        logger.warning("[sign-in-settings] a stored %s could not be read", row.key)
        return ""


async def _connected(db: Any, project: Any, entry_id: str) -> dict[str, Any] | None:
    """The connection this app signs in with for one entry (Settings → Connections), when it chose one:
    {label, side, values: {issuer, clientId, clientSecret}} — Live's when set, else Test's. In memory only."""
    from models.connection import Connection
    from services.connections import connectors as C
    from services.connections import store
    need = f"{C.SIGN_IN}:{entry_id}"
    row = next((r for r in await store.app_rows(db, project.id) if r.need == need), None)
    if row is None:
        return None
    names = _names(entry_id)
    for side in (store.LIVE, store.TEST):
        cid = getattr(row, f"{side}_connection_id")
        conn = await db.get(Connection, cid) if cid else None
        connector = C.get(conn.connector) if conn is not None else None
        if conn is None or conn.deleted_at is not None or connector is None or conn.org_id != project.org_id:
            continue
        given = connector.env_for(await store.keys_of(db, conn, side), need)
        return {"label": conn.label, "side": side, "connectionId": str(conn.id),
                "values": {field: given.get(name, "") for field, name in names.items()}}
    return {"label": None, "side": None, "connectionId": None, "values": {}}


async def _values(db: Any, project: Any, entry_id: str) -> dict[str, str]:
    """The values the app is reached with for one entry: its connection's, when it chose one; else its own
    over the organisation's (by entry, as the env writer and the publish read them)."""
    from services.sign_in_keys import overlay
    connected = await _connected(db, project, entry_id)
    if connected is not None:
        return {field: connected["values"].get(field, "") for field in _names(entry_id)}
    names = _names(entry_id)
    org, own = await _rows(db, project, list(names.values()))
    values = overlay({k: _plain(r) for k, r in org.items()}, {k: _plain(r) for k, r in own.items()})
    return {field: values.get(name, "") for field, name in names.items()}


async def _write(db: Any, project: Any, key: str, value: str, by: Any = None) -> None:
    """Set (or, with "", delete) one of the app's own rows."""
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.platform_integrations_crypto import CryptoError, encrypt
    from services.sign_in_keys import scope_for
    scope = scope_for(project.short_id)
    row = (await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == project.org_id, PlatformIntegration.provider == scope,
        PlatformIntegration.key == key))).scalar_one_or_none()
    if not value:
        if row is not None:
            await db.delete(row)
        return
    try:
        ct, iv = encrypt(scope, value)
    except CryptoError as exc:
        raise SettingsRefused("The platform cannot keep keys yet: its encryption secret is not set.", 500) from exc
    if row is None:
        db.add(PlatformIntegration(org_id=project.org_id, provider=scope, key=key, value_ct=ct, value_iv=iv,
                                   updated_by=by))
    else:
        row.value_ct, row.value_iv, row.updated_by = ct, iv, by


async def _sync_env(db: Any, project: Any) -> None:
    """The app's preview reads its `.env.local`: rewritten now, for this app alone."""
    from services.env_writer import write_env_local_from_platform
    from services.sign_in_keys import scope_for
    if not project.output_dir:
        return
    try:
        await write_env_local_from_platform(project.output_dir, project.org_id, db, scope=scope_for(project.short_id))
    except Exception:  # noqa: BLE001 — the keys are saved; the preview catches up at its next sync
        logger.warning("[sign-in-settings] .env.local not rewritten for %s", project.short_id, exc_info=True)


def _clean_issuer(raw: str) -> str:
    v = str(raw or "").strip().rstrip("/")
    if not v:
        return ""
    if "://" not in v:
        v = f"https://{v}"
    if not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[^\s]*)?$", v) and not v.startswith("http://localhost"):
        raise SettingsRefused(f"{raw}: not a sign-in service's address (https://…).")
    return v


async def _tenant_issuer(tenant: str, http: httpx.AsyncClient | None) -> str:
    """One Microsoft organisation's issuer, from its tenant ID or its domain.
    A domain is turned into the ID Microsoft puts in every token, by its own
    discovery document (an issuer under the domain would never match one)."""
    t = str(tenant or "").strip().strip("/")
    if not t or t.lower() in _ANY_TENANT:
        return ""
    if _GUID.match(t):
        return f"https://login.microsoftonline.com/{t.lower()}/v2.0"
    if not re.match(r"^[A-Za-z0-9.-]+$", t):
        raise SettingsRefused(f"{tenant}: a tenant is its ID (00000000-0000-…) or its domain (contoso.onmicrosoft.com).")
    url = f"https://login.microsoftonline.com/{t}/v2.0/.well-known/openid-configuration"
    try:
        async with _client(http) as c:
            r = await c.get(url)
        issuer = str((r.json() or {}).get("issuer") or "") if r.status_code == 200 else ""
    except (httpx.HTTPError, ValueError):
        issuer = ""
    if not _MS_TENANT.match(issuer):
        raise SettingsRefused(f"Microsoft does not know the organisation {tenant!r}. Use its tenant ID, from Entra's Overview page.")
    return issuer.rstrip("/")


async def save_keys(db: Any, project: Any, entry_id: str, keys: dict[str, Any], *, by: Any = None,
                    http: httpx.AsyncClient | None = None) -> list[str]:
    """The keys the owner pasted, as the app's own. A field left out is left
    as it is; "" removes the app's own value (the organisation's, if any,
    applies again). Returns the fields changed — never their values."""
    doc = _load(project.output_dir).doc
    entry = _entry(doc, entry_id)
    provider = str(entry.get("provider") or "oidc")
    names = _names(entry_id)
    changed: list[str] = []
    if keys.get("clientId") is not None:
        await _write(db, project, names["clientId"], str(keys["clientId"]).strip()[:512], by)
        changed.append("clientId")
    if keys.get("clientSecret") is not None:
        await _write(db, project, names["clientSecret"], str(keys["clientSecret"]).strip()[:4096], by)
        changed.append("clientSecret")
    if provider in ("microsoft", "entra") and keys.get("tenant") is not None:
        await _write(db, project, names["issuer"], await _tenant_issuer(str(keys["tenant"]), http), by)
        changed.append("issuer")
    elif provider in ("okta", "oidc") and keys.get("issuer") is not None:
        await _write(db, project, names["issuer"], _clean_issuer(str(keys["issuer"])), by)
        changed.append("issuer")
    if changed:
        await db.commit()
        forget_check(project.output_dir, entry_id)
        await _sync_env(db, project)
    return changed


async def drop_keys(db: Any, project: Any, entry_id: str) -> None:
    """The app's own keys for an entry, gone (the organisation's are left)."""
    for key in _names(entry_id).values():
        await _write(db, project, key, "")
    await db.commit()
    forget_check(project.output_dir, entry_id)
    await _sync_env(db, project)


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

_CHECKS = "signInChecks"


def _checks(output_dir: str | Path | None) -> dict[str, Any]:
    from services import app_settings
    held = app_settings.read(output_dir).get(_CHECKS)
    return held if isinstance(held, dict) else {}


def _keep_checks(output_dir: str | Path, checks: dict[str, Any]) -> None:
    from services import app_settings
    data = app_settings.read(output_dir)
    data[_CHECKS] = checks
    path = Path(output_dir) / app_settings.PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), "utf-8")


def forget_check(output_dir: str | Path | None, entry_id: str) -> None:
    """New keys are not the ones that were proven."""
    if not output_dir:
        return
    checks = _checks(output_dir)
    if checks.pop(entry_id, None) is not None:
        _keep_checks(output_dir, checks)


class _client:
    """The given client (tests), else a short-lived one."""

    def __init__(self, http: httpx.AsyncClient | None):
        self.http = http
        self.own: httpx.AsyncClient | None = None

    async def __aenter__(self) -> httpx.AsyncClient:
        if self.http is not None:
            return self.http
        self.own = httpx.AsyncClient(timeout=10.0, follow_redirects=True)
        return self.own

    async def __aexit__(self, *exc: Any) -> None:
        if self.own is not None:
            await self.own.aclose()


def _first_line(text: Any) -> str:
    """A provider's own description of an error, its first line only
    (Microsoft's carries trace and correlation ids after it)."""
    line = str(text or "").replace("\r", "\n").split("\n")[0].strip()
    return line[:220]


async def check_oidc(*, name: str, issuer: str, client_id: str, client_secret: str, redirect_uri: str,
                     secret_in_body: bool = False, http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Prove an OpenID Connect client without a person: the issuer answers as
    a sign-in service, then a token request with a code that cannot be right
    says whether the client was known. `ok`: True proven, False refused,
    None answered in a way that proves nothing either way."""
    steps: list[dict[str, Any]] = []

    def done(ok: bool | None, said: str) -> dict[str, Any]:
        return {"ok": ok, "said": said, "steps": steps}

    if not issuer:
        return done(False, f"{name} needs its issuer's address.")
    async with _client(http) as c:
        try:
            r = await c.get(f"{issuer.rstrip('/')}/.well-known/openid-configuration")
            meta = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            meta = None
        if not isinstance(meta, dict) or not meta.get("token_endpoint"):
            steps.append({"step": "issuer", "ok": False})
            return done(False, f"{issuer} did not answer as a sign-in service (no OpenID Connect discovery document there). "
                               "Check the address.")
        steps.append({"step": "issuer", "ok": True, "said": f"{issuer} answers as a sign-in service."})
        if not client_id or not client_secret:
            return done(False, f"Paste the client ID and the client secret from {name}.")
        data = {"grant_type": "authorization_code", "code": CHECK_CODE, "redirect_uri": redirect_uri}
        methods = meta.get("token_endpoint_auth_methods_supported") or []
        auth = None
        if secret_in_body or (methods and "client_secret_basic" not in methods):
            data.update(client_id=client_id, client_secret=client_secret)
        else:
            auth = httpx.BasicAuth(client_id, client_secret)
        try:
            r = await c.post(str(meta["token_endpoint"]), data=data, auth=auth, headers={"Accept": "application/json"})
            body = r.json()
        except (httpx.HTTPError, ValueError):
            steps.append({"step": "client", "ok": None})
            return done(None, f"{name} did not answer the test sign-in in a way that can be read. Try again in a minute.")
    error = str((body or {}).get("error") or "") if isinstance(body, dict) else ""
    words = _first_line((body or {}).get("error_description")) if isinstance(body, dict) else ""
    if r.status_code == 200 or error == "invalid_grant":
        steps.append({"step": "client", "ok": True})
        return done(True, f"{name} accepted the client ID and secret. People can sign in once the app is published "
                          "with them and the redirect addresses are registered.")
    if error in ("invalid_client", "unauthorized_client"):
        steps.append({"step": "client", "ok": False})
        return done(False, f"{name} refused the client ID or the secret" + (f" (it said: {words})" if words else "")
                    + ". Copy both again; a secret is shown once, when it is made.")
    if "AADSTS50194" in words:
        steps.append({"step": "client", "ok": False})
        return done(False, "This Microsoft app is for one organisation's accounts only: enter that organisation's tenant "
                           "ID, or change the app registration to accept accounts in any organisation.")
    steps.append({"step": "client", "ok": None})
    return done(None, f"{name} answered “{error or r.status_code}”" + (f" ({words})" if words else "")
                + ": the keys were not refused, but this check cannot prove them. The first real sign-in will.")


async def check_saml(*, project: Any, entry_id: str, callbacks: list[str], metadata_url: str = "",
                     metadata_xml: str = "", http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Read the identity provider's metadata; register it with the platform's
    SAML bridge when one is hosted. Returns the keys the bridge answered
    (to be kept as the app's own) under `keys`, never in what is said."""
    from services.sso import jackson_client
    steps: list[dict[str, Any]] = []
    xml = str(metadata_xml or "").strip()
    if not xml and metadata_url:
        try:
            async with _client(http) as c:
                r = await c.get(metadata_url.strip())
            xml = r.text if r.status_code == 200 else ""
        except httpx.HTTPError:
            xml = ""
        if not xml:
            return {"ok": False, "said": f"{metadata_url} could not be read. Check the metadata address.", "steps": steps}
    if not xml:
        return {"ok": False, "said": "Add the identity provider's SAML metadata: its address, or the file.", "steps": steps}
    entity = re.search(r"entityID\s*=\s*\"([^\"]+)\"", xml)
    sso_at = re.search(r"SingleSignOnService[^>]*Location\s*=\s*\"([^\"]+)\"", xml)
    if not entity or not sso_at:
        return {"ok": False, "said": "That is not SAML identity-provider metadata (no entityID or sign-in address in it).",
                "steps": steps}
    steps.append({"step": "metadata", "ok": True, "said": f"The metadata names {entity.group(1)}, signing in at {sso_at.group(1)}."})
    if not jackson_client.configured():
        return {"ok": None, "steps": steps,
                "said": f"The metadata names {entity.group(1)}. This platform does not host its SAML bridge yet, so the "
                        "connection cannot be made here: the platform's operator sets JACKSON_URL and JACKSON_API_KEY "
                        "(docker compose --profile sso). Nothing was saved."}
    import asyncio
    try:
        keys = await asyncio.to_thread(
            jackson_client.register_saml, str(project.id), callbacks[0].rsplit("/api/auth/callback/", 1)[0], entry_id,
            metadata_xml=metadata_xml.strip() if metadata_xml else "", metadata_url="" if metadata_xml else metadata_url.strip(),
            name=f"{project.short_id}:{entry_id}", more_redirects=callbacks[1:])
    except Exception as exc:  # noqa: BLE001 — said in words
        return {"ok": False, "said": f"The SAML bridge did not take the metadata: {str(exc)[:200]}", "steps": steps}
    steps.append({"step": "bridge", "ok": True})
    return {"ok": True, "said": f"Registered {entity.group(1)} with the platform's SAML bridge. People can sign in once "
                                "the app is published.", "steps": steps, "keys": keys}


async def check(db: Any, project: Any, entry_id: str, *, metadata_url: str = "", metadata_xml: str = "",
                http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Prove one provider's settings and keep the answer (until its keys change)."""
    from services.deploy.sign_in_address import callbacks_for
    doc = _load(project.output_dir).doc
    entry = _entry(doc, entry_id)
    name = str(entry.get("name") or entry_id)
    callbacks = [c["url"] for c in callbacks_for(project.output_dir, entry_id, project.short_id)]
    kind = "saml" if str(entry.get("kind")) == "saml" or str(entry.get("provider")) == "saml" else "oidc"
    if kind == "saml":
        out = await check_saml(project=project, entry_id=entry_id, callbacks=callbacks, metadata_url=metadata_url,
                               metadata_xml=metadata_xml, http=http)
        held = out.pop("keys", None)
        if held:
            names = _names(entry_id)
            for field in ("issuer", "clientId", "clientSecret"):
                await _write(db, project, names[field], str(held.get(names[field]) or ""))
            await db.commit()
            await _sync_env(db, project)
    else:
        values = await _values(db, project, entry_id)
        issuer = values["issuer"].rstrip("/") or _fixed_issuer(str(entry.get("provider") or ""))
        out = await check_oidc(name=name, issuer=issuer, client_id=values["clientId"], client_secret=values["clientSecret"],
                               redirect_uri=callbacks[0] if callbacks else "", secret_in_body=_secret_in_body(entry, issuer),
                               http=http)
    checks = _checks(project.output_dir)
    checks[entry_id] = {"ok": out["ok"], "said": out["said"], "at": time.time()}
    _keep_checks(project.output_dir, checks)
    return out


def _fixed_issuer(provider: str) -> str:
    from services.smith.sign_in_connect import service_named
    svc = service_named(provider)
    return svc.fixed_issuer if svc else ""


def _secret_in_body(entry: dict, issuer: str) -> bool:
    """As the app's `secretInBody`: LinkedIn by its word or its issuer's host."""
    host = re.sub(r"^https?://", "", issuer or "").split("/")[0].lower()
    return str(entry.get("provider")) == "linkedin" or host == "linkedin.com" or host.endswith(".linkedin.com")


# --------------------------------------------------------------------------- #
# The view
# --------------------------------------------------------------------------- #

async def view(db: Any, project: Any) -> dict[str, Any]:
    """Everything App settings → Sign-in shows. Never a secret: which keys are
    set and from where, and the issuer's address."""
    from services.blueprint.projection import sign_in_policy
    from services.deploy.sign_in_address import app_addresses, callbacks_for
    from services.sso import jackson_client
    doc = _load(project.output_dir).doc
    si = (doc.get("security") or {}).get("signIn") or {}
    policy = sign_in_policy(doc)
    checks = _checks(project.output_dir)
    providers: list[dict[str, Any]] = []
    for e in _entries(doc):
        eid = str(e["id"])
        provider = str(e.get("provider") or ("saml" if e.get("kind") == "saml" else "oidc"))
        card = _card(provider)
        names = _names(eid)
        org, own = await _rows(db, project, list(names.values()))
        mine = any(n in own for n in names.values())
        # AN APP THAT CHOSE A CONNECTION FOR THIS SIGN-IN (Settings → Connections) is reached with that
        # connection's keys and nothing else: the older rows are not what it publishes with.
        connected = await _connected(db, project, eid)

        def held(field: str) -> dict[str, Any]:
            if connected is not None:
                return {"set": bool(connected["values"].get(field)), "from": "connection" if connected["values"].get(field) else None}
            n = names[field]
            source = "app" if n in own else ("organisation" if n in org and not mine else None)
            return {"set": source is not None, "from": source}
        keys = {f: held(f) for f in ("clientId", "clientSecret", "issuer")}
        if connected is not None:
            issuer_set = str(connected["values"].get("issuer") or "").rstrip("/")
        else:
            issuer_row = own.get(names["issuer"]) if mine else org.get(names["issuer"])
            issuer_set = _plain(issuer_row).rstrip("/") if issuer_row is not None else ""
        fixed = _fixed_issuer(provider)
        issuer = issuer_set or fixed
        tenant = None
        m = _MS_TENANT.match(issuer or "")
        if provider in ("microsoft", "entra") and m and m.group(1).lower() not in _ANY_TENANT:
            tenant = m.group(1)
        kind = "saml" if str(e.get("kind")) == "saml" or provider == "saml" else "oidc"
        ready = bool(issuer) and keys["clientId"]["set"] and (kind == "saml" or keys["clientSecret"]["set"])
        last = checks.get(eid) if isinstance(checks.get(eid), dict) else None
        if not ready:
            status = "needs_keys"
        elif last is None:
            status = "not_checked"
        elif last.get("ok") is True:
            status = "connected"
        elif last.get("ok") is False:
            status = "check_failed"
        else:
            status = "not_proven"
        rf = e.get("roleFrom") if isinstance(e.get("roleFrom"), dict) else None
        providers.append({
            "id": eid, "name": str(e.get("name") or eid), "kind": kind, "provider": provider,
            "brand": "microsoft" if provider == "entra" else card["provider"] if provider != "oidc" else _brand_of(issuer),
            "domains": list(e.get("domains") or []),
            "provisioning": str(e.get("provisioning") or "just_in_time"),
            "signUpRole": e.get("signUpRole") or None,
            "roleFrom": ({"claim": str(rf.get("claim") or "groups"), "map": dict(rf.get("map") or {}),
                          "default": rf.get("default") or None} if rf else None),
            "keys": keys, "issuer": issuer, "issuerFixed": bool(fixed) and not issuer_set, "tenant": tenant,
            "status": status, "check": last,
            "connection": ({"id": connected["connectionId"], "label": connected["label"]} if connected else None),
            "callbacks": callbacks_for(project.output_dir, eid, project.short_id),
            # The variable names, for the "advanced" disclosure only.
            "names": names,
        })
    from services.smith.sign_in_change import authenticator_of
    live = [r for r in doc.get("roles") or [] if isinstance(r, dict) and r.get("id")
            and str(r.get("status") or "").upper() not in ("DEPRECATED", "REMOVED")]
    name_by = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in doc.get("roles") or [] if isinstance(r, dict)}
    roles = []
    for r in live:
        # TWO-STEP SIGN-IN per role (`signIn.roleRules[].authenticator`), as the runtime combines the rules
        level, shared = authenticator_of(si, str(r.get("id")))
        roles.append({"id": str(r.get("id")), "name": str(r.get("name") or r.get("id")), "authenticator": level,
                      "authenticatorSharedWith": [name_by.get(x, x) for x in shared]})
    return {"password": policy["password"], "magicLink": policy["magicLink"],
            "passwordSaid": si.get("password") is not False, "providers": providers, "roles": roles,
            "addresses": app_addresses(project.output_dir, project.short_id),
            "cards": [dict(c) for c in CARDS], "samlBridge": jackson_client.configured()}


def _brand_of(issuer: str) -> str:
    """An OpenID Connect entry's mark by its issuer's host, as the login page draws it."""
    host = re.sub(r"^https?://", "", issuer or "").split("/")[0].lower()
    for brand, pattern in (("linkedin", r"(^|\.)linkedin\.com$"), ("google", r"(^|\.)google\.com$"),
                           ("microsoft", r"(^|\.)(microsoftonline|microsoft)\.com$"), ("okta", r"(^|\.)okta(preview)?\.com$")):
        if re.search(pattern, host):
            return brand
    return "oidc"


__all__ = ["CARDS", "CHECK_CODE", "SettingsRefused", "add_provider", "change_provider", "change_ways", "check",
           "check_oidc", "check_saml", "drop_keys", "forget_check", "remove_provider", "save_keys", "view"]

