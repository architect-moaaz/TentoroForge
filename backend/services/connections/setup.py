"""Provider setup: what has to be set at the provider for a connection to work, each with the value to copy, for
Test and for Live, checked where it can be and ticked by a person where it cannot.

Items come from the connector (`Connector.setup`), filled with this organisation's real values:
- sign-in return addresses: each app that signs in with the connection, its Test address on Test and its Live
  address (and every other address it answers at) on Live (`services.deploy.sign_in_address.callbacks_for`);
  each is probed at the provider, which says plainly when it does not know an address;
- Forge's own return address for a provider sign-in (`services.connections.oauth.redirect_uri`);
- mail DNS: SPF, DKIM and DMARC for the "Send as" address's domain, read from public DNS;
- permissions and notes: ticked by the person who set them.

State lives on the connection (`Connection.setup`), one entry per item, side and value:
{key, done, by, at, check: {ok, said, at}}. A value is done when ticked or proven.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from services.connections import connectors as C

logger = logging.getLogger(__name__)

SIDES = ("test", "live")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def key_of(item_id: str, side: str, value: str) -> str:
    return f"{item_id}|{side}|{value}"


def _state(row: Any) -> dict[str, dict[str, Any]]:
    return {str(e.get("key")): e for e in (row.setup or []) if isinstance(e, dict) and e.get("key")}


def _done(entry: dict[str, Any] | None) -> bool:
    return bool(entry and (entry.get("done") or (entry.get("check") or {}).get("ok") is True))


# --------------------------------------------------------------------------- #
# The values each item needs
# --------------------------------------------------------------------------- #

async def _apps_using(db: Any, row: Any) -> list[tuple[Any, Any, str]]:
    """(project, app-connection row, side) for each app side pointing at this connection."""
    from sqlalchemy import or_, select

    from models.connection import AppConnection
    from models.project import Project
    rows = (await db.execute(select(AppConnection).where(or_(AppConnection.test_connection_id == row.id,
                                                             AppConnection.live_connection_id == row.id)))).scalars().all()
    out = []
    for r in rows:
        project = await db.get(Project, r.project_id)
        if project is None or project.org_id != row.org_id:
            continue
        for side in SIDES:
            if getattr(r, f"{side}_connection_id") == row.id:
                out.append((project, r, side))
    return out


def _callbacks(project: Any, entry_id: str, side: str) -> list[str]:
    from services.deploy.sign_in_address import callbacks_for
    try:
        found = callbacks_for(project.output_dir, entry_id, getattr(project, "short_id", "") or "") if project.output_dir else []
    except Exception:  # noqa: BLE001 — an app with no definition has no addresses yet
        found = []
    wanted = ("test",) if side == "test" else ("production", "domain")
    return [c["url"] for c in found if c.get("kind") in wanted and c.get("url")]


def _mail_domain(keys: dict[str, str]) -> str:
    from services.msgraph_sign_in import address_of
    sender = address_of(keys.get("FORGE_EMAIL_FROM", "") or keys.get("SMTP_USER", ""))
    return sender.rpartition("@")[2].lower() if "@" in sender else ""


async def items(db: Any, row: Any) -> list[dict[str, Any]]:
    """The checklist for one connection, as the screens show it."""
    from services.connections import oauth, store
    connector = C.get(row.connector)
    if connector is None:
        return []
    state = _state(row)
    apps = await _apps_using(db, row) if any(i.kind == "callback" and i.id != "forge_redirect" for i in connector.setup) else []
    out: list[dict[str, Any]] = []
    for item in connector.setup:
        values: list[dict[str, Any]] = []
        if item.id == "forge_redirect":
            values.append({"side": "both", "value": oauth.redirect_uri(), "app": None})
        elif item.id == "saml_sp":
            from services.sso.jackson_client import service_provider
            sp = service_provider()
            # One thing to do at the identity provider, with several values to copy into it.
            copies = [{"name": name, "value": sp[k]} for k, name in
                      (("acs", "ACS URL"), ("entityId", "Entity ID"), ("metadata", "Metadata address")) if sp.get(k)]
            if copies:
                values.append({"side": "both", "value": "", "app": None, "copies": copies})
        elif item.kind == "callback":
            for project, app_row, side in apps:
                entry = app_row.need.partition(":")[2]
                if not app_row.need.startswith(C.SIGN_IN + ":"):
                    continue
                for url in _callbacks(project, entry, side):
                    values.append({"side": side, "value": url, "app": project.name})
        elif item.kind == "dns":
            for side in (("live",) if row.shared else SIDES):
                if not store.has_keys(row, side) and not row.source:
                    continue
                domain = _mail_domain(await store.keys_of(db, row, side))
                # The records are the domain's, whichever side sends from it: one row per domain.
                if domain and not any(v["value"] == domain for v in values):
                    values.append({"side": "both", "value": domain, "app": None})
        else:
            values.append({"side": "both", "value": "", "app": None})
        rows = []
        for v in values:
            k = key_of(item.id, v["side"], v["value"])
            e = state.get(k) or {}
            rows.append({**v, "key": k, "done": _done(e), "ticked": bool(e.get("done")), "check": e.get("check")})
        from services.connections.registrars import LABELS
        out.append({"id": item.id, "kind": item.kind, "label": item.label, "how": item.how, "helpUrl": item.help_url,
                    "checkable": item.kind in ("dns",) or item.kind == "callback" and item.id != "forge_redirect",
                    "registers": item.registers or None, "registerLabel": LABELS.get(item.registers) if item.registers else None,
                    "values": rows, "done": bool(rows) and all(r["done"] for r in rows)})
    return out


def outstanding(listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"item": i["label"], **v} for i in listed for v in i["values"] if not v["done"]]


# --------------------------------------------------------------------------- #
# Ticks and checks
# --------------------------------------------------------------------------- #

def mark(row: Any, key: str, *, done: bool, by: Any = None, check: dict[str, Any] | None = None) -> None:
    state = _state(row)
    entry = dict(state.get(key) or {"key": key})
    if check is not None:
        entry["check"] = check
    else:
        entry.update(done=bool(done), by=str(by) if by else None, at=_now())
    state[key] = entry
    row.setup = list(state.values())


async def _doh(c: httpx.AsyncClient, name: str, rtype: str) -> list[str]:
    r = await c.get("https://cloudflare-dns.com/dns-query", params={"name": name, "type": rtype},
                    headers={"accept": "application/dns-json"})
    return [str(a.get("data") or "").strip('"').replace('" "', "") for a in (r.json().get("Answer") or [])]


#: What each mail connector's SPF should name, when the provider is known.
_SPF_NAMES = {"msgraph": "spf.protection.outlook.com", "resend": "amazonses.com"}


async def check_dns(connector: C.Connector, item_id: str, domain: str, http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Read one mail record from public DNS. {ok, said, at}."""
    from services.connections.runner import _own
    async with _own(http) as c:
        try:
            if item_id == "spf":
                spf = [t for t in await _doh(c, domain, "TXT") if t.lower().startswith("v=spf1")]
                if not spf:
                    return {"ok": False, "at": _now(), "said": f"{domain} has no SPF record: add a TXT record starting v=spf1."}
                want = _SPF_NAMES.get(connector.id)
                if want and want not in spf[0].lower():
                    return {"ok": False, "at": _now(), "said": f"{domain}'s SPF does not name {want}: add include:{want} to it."}
                return {"ok": True, "at": _now(), "said": f"{domain} has an SPF record."}
            if item_id == "dmarc":
                found = [t for t in await _doh(c, f"_dmarc.{domain}", "TXT") if t.lower().startswith("v=dmarc1")]
                return ({"ok": True, "at": _now(), "said": f"{domain} has a DMARC record."} if found else
                        {"ok": False, "at": _now(), "said": f"_dmarc.{domain} has no DMARC record: add v=DMARC1; p=none;"})
            if item_id == "dkim":
                selectors = ("selector1", "selector2") if connector.id == "msgraph" else ("resend",) if connector.id == "resend" else ()
                for s in selectors:
                    if await _doh(c, f"{s}._domainkey.{domain}", "CNAME") or await _doh(c, f"{s}._domainkey.{domain}", "TXT"):
                        return {"ok": True, "at": _now(), "said": f"{domain} has a DKIM record ({s})."}
                return {"ok": None if not selectors else False, "at": _now(),
                        "said": (f"No DKIM record found at {selectors[0]}._domainkey.{domain}." if selectors else
                                 "Forge cannot tell which DKIM name your mail server signs with: tick it once added.")}
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            return {"ok": None, "at": _now(), "said": f"Public DNS could not be read ({type(exc).__name__})."}
    return {"ok": None, "at": _now(), "said": ""}


#: The answer a provider gives when it does not know a return address.
_MISMATCH = re.compile(r"redirect_uri_mismatch|AADSTS50011|redirect_uri.{0,40}(does not match|not match|invalid)|"
                       r"invalid redirect|The redirect_uri is not whitelisted", re.IGNORECASE)


async def probe_redirect(connector: C.Connector, keys: dict[str, str], url: str,
                         http: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Ask the provider's sign-in page about one return address without signing anyone in. {ok, said, at}:
    False when the provider says it does not know the address; True when it goes on to its sign-in; None else."""
    import httpx as _h

    from services.connections.runner import _own
    issuer = keys.get("issuer") or connector.fixed_issuer() or (
        "https://login.microsoftonline.com/common/v2.0" if connector.id == "microsoft" else "")
    if not issuer or not keys.get("client_id"):
        return {"ok": None, "at": _now(), "said": "Save the keys first: the address is checked with them."}
    async with _own(http) as c:
        try:
            meta = (await c.get(f"{issuer.rstrip('/')}/.well-known/openid-configuration")).json()
            r = await c.get(str(meta["authorization_endpoint"]), params={
                "client_id": keys["client_id"], "redirect_uri": url, "response_type": "code", "scope": "openid",
                "state": "forge-check"})
        except (_h.HTTPError, ValueError, KeyError) as exc:
            return {"ok": None, "at": _now(), "said": f"The provider could not be asked ({type(exc).__name__})."}
    text = f"{r.headers.get('location', '')} {r.text[:20000]}"
    if _MISMATCH.search(text):
        return {"ok": False, "at": _now(), "said": f"{connector.name.removesuffix(' sign-in')} does not know {url} yet."}
    if r.status_code in (200, 302, 303) and "error=" not in r.headers.get("location", ""):
        return {"ok": True, "at": _now(), "said": f"{connector.name.removesuffix(' sign-in')} knows this address."}
    return {"ok": None, "at": _now(), "said": "The provider's answer does not say either way: tick it once added."}


async def check(db: Any, row: Any, key: str | None = None) -> list[dict[str, Any]]:
    """Check every checkable value (or one), keep what was found, give the checklist again."""
    from services.connections import store
    connector = C.get(row.connector)
    if connector is None:
        return []
    keys_by_side: dict[str, dict[str, str]] = {}
    for item in await items(db, row):
        if not item["checkable"]:
            continue
        for v in item["values"]:
            if key and v["key"] != key:
                continue
            if item["kind"] == "dns":
                found = await check_dns(connector, item["id"], v["value"])
            elif item.get("registers") == "saml_bridge":
                continue  # Forge's own bridge: allowed by registering (below), not asked
            else:
                side = v["side"] if v["side"] in SIDES else "live"
                if side not in keys_by_side:
                    keys_by_side[side] = await store.keys_of(db, row, side)
                found = await probe_redirect(connector, keys_by_side[side], v["value"])
            mark(row, v["key"], done=False, check=found)
    if any(i.registers == "saml_bridge" for i in connector.setup):
        await register(db, row, only="saml_bridge")
    await db.flush()
    return await items(db, row)


# --------------------------------------------------------------------------- #
# Added by Forge, where the provider lets it
# --------------------------------------------------------------------------- #

def bridge_tenant(row: Any, side: str) -> str:
    """The connection side's name at the SAML bridge (one registration per connection and side)."""
    from services.connections import store
    return f"connection-{row.id}-{store._stored_side(row, side)}"


async def register(db: Any, row: Any, *, sides: tuple[str, ...] | None = None, extra: dict[str, list[str]] | None = None,
                   only: str | None = None, http: httpx.AsyncClient | None = None) -> list[dict[str, Any]]:
    """Add every app address (and `extra`, per side) at the provider for each registering item, keep what the
    provider gave (`obtained`), mark each address with the answer. [{item, side, ok, said, fix}]."""
    from services.connections import registrars, store
    connector = C.get(row.connector)
    if connector is None or connector.origin != "built-in":
        return []
    listed = {i["id"]: i for i in await items(db, row)}
    answers: list[dict[str, Any]] = []
    for item in connector.setup:
        if not item.registers or (only and item.registers != only) or item.id not in listed:
            continue
        values = listed[item.id]["values"]
        for side in (("live",) if row.shared else SIDES):
            if sides and side not in sides and not row.shared:
                continue
            if not (store.has_keys(row, side) or row.source):
                continue
            mine = [v for v in values if row.shared or v["side"] == side]
            urls = list(dict.fromkeys([v["value"] for v in mine] + list((extra or {}).get(side) or [])))
            got = await registrars.register(item.registers, tenant=bridge_tenant(row, side), label=f"{row.label} ({side})",
                                            keys=await store.keys_of(db, row, side), urls=urls, http=http)
            obtained = got.pop("obtained", None)
            if obtained:
                await store.set_keys(db, row, side, obtained, obtained=True)
            check = {"ok": got.get("ok"), "said": got.get("said") or "", "at": _now()}
            for url in urls:
                if got.get("ok") is True or not _done(_state(row).get(key_of(item.id, side, url))):
                    mark(row, key_of(item.id, side, url), done=False, check=check)
            answers.append({"item": item.label, "side": side, **got})
    await db.flush()
    return answers


__all__ = ["bridge_tenant", "check", "check_dns", "items", "key_of", "mark", "outstanding", "probe_redirect", "register"]
