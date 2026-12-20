"""Connections: made once per organisation, picked per application, separately for Test and Live.

THE TWO SIDES. A connection's `test` keys reach previews and the test version of an app; its `live` keys reach
production and nothing else. A connection marked `shared` has one set that serves both. Each side of an app
reads only its own connection (`env_for_app`), so a Live key cannot reach Test, nor a Test key Live — and a
connector that can tell its keys' side (`Connector.side_of`) refuses a set saved on the wrong side.

WHAT AN APP IS GIVEN. For each need an app has pointed at a connection (`AppConnection`), it is given that
connection's keys under the names it reads, and NONE of the names another connector of that kind would give it
(an app sending through Resend is not also handed the organisation's mail server). A need no application row
covers is untouched: such an app reads the organisation's Integrations keys exactly as before.

BROUGHT OVER, NOT COPIED. `bring_over` makes a connection for every set of keys an organisation already holds
(its mail server, Resend, Microsoft 365 mail, Google Maps, Mews, and each app's own sign-in keys) and points the
apps that use them at it. Such a connection reads its keys where they already are (`source`), until someone sets
its keys here; nothing is copied, so the Integrations page and Connections cannot disagree.

Values never leave this module except into an application's environment. Views carry masks, never values.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select

from models.connection import AppConnection, Connection
from models.platform_integration import PlatformIntegration
from services.connections import connectors as C
from services.platform_integrations_crypto import CryptoError, decrypt, encrypt

logger = logging.getLogger(__name__)

TEST, LIVE = "test", "live"
SIDES = (TEST, LIVE)
LABEL_MAX = 80


class ConnectionError_(ValueError):
    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = status


def side_of_environment(environment: str) -> str:
    """The connection side an app environment reads: production → live; test and previews → test."""
    return LIVE if str(environment or "").lower() in ("production", "live") else TEST


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #

def _subkey(connection_id: Any, side: str) -> str:
    return f"connection:{connection_id}:{side}"


def _stored_side(row: Connection, side: str) -> str:
    """Where a side's keys are kept: a shared connection keeps one set, as live."""
    return LIVE if row.shared else side


def has_keys(row: Connection, side: str) -> bool:
    return bool(row.live_ct if _stored_side(row, side) == LIVE else row.test_ct)


def _own_keys(row: Connection, side: str) -> dict[str, str]:
    stored = _stored_side(row, side)
    ct, iv = (row.live_ct, row.live_iv) if stored == LIVE else (row.test_ct, row.test_iv)
    if not ct or not iv:
        return {}
    try:
        data = json.loads(decrypt(_subkey(row.id, stored), ct, iv))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (CryptoError, ValueError) as exc:
        logger.warning("[connections] %s %s keys unreadable: %s", row.id, stored, exc)
        return {}


def _plain(row: PlatformIntegration) -> str:
    try:
        return decrypt(row.provider, row.value_ct, row.value_iv)
    except CryptoError:
        logger.warning("[connections] an older %s could not be read", row.key)
        return ""


async def _source_keys(db: Any, row: Connection) -> dict[str, str]:
    """The keys a brought-over connection reads where they were kept before Connections."""
    src = row.source if isinstance(row.source, dict) else None
    connector = C.get(row.connector)
    if not src or connector is None:
        return {}
    if src.get("kind") == "app" and connector.serves == C.SIGN_IN:
        from services.blueprint.projection import sso_secret_names
        from services.sign_in_keys import overlay
        names = sso_secret_names(str(src.get("entry") or ""))
        wanted = {names["issuerKey"]: "issuer", names["clientIdKey"]: "client_id", names["clientSecretKey"]: "client_secret"}
        rows = await _rows(db, row.org_id, list(wanted))
        scope = str(src.get("scope") or "")
        org = {r.key: _plain(r) for r in rows if not r.provider.startswith("signin:")}
        own = {r.key: _plain(r) for r in rows if r.provider == scope}
        return {wanted[k]: v for k, v in overlay(org, own).items() if v and k in wanted}
    if src.get("kind") == "organisation":
        rows = await _rows(db, row.org_id, [f.name for f in connector.fields])
        return {r.key: v for r in rows if not r.provider.startswith(("signin:", "app:")) and (v := _plain(r))}
    return {}


async def _rows(db: Any, org_id: Any, names: Iterable[str]) -> list[PlatformIntegration]:
    names = list(names)
    if not names:
        return []
    return list((await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == org_id, PlatformIntegration.key.in_(names),
        PlatformIntegration.value_ct.isnot(None)))).scalars().all())


async def keys_of(db: Any, row: Connection, side: str) -> dict[str, str]:
    """One side's keys: its own when set here, else (brought over) where they were kept before."""
    own = _own_keys(row, side)
    if own or has_keys(row, side):
        return own
    return await _source_keys(db, row)


def seal(row: Connection, side: str, keys: dict[str, str]) -> None:
    stored = _stored_side(row, side)
    try:
        ct, iv = encrypt(_subkey(row.id, stored), json.dumps(keys, sort_keys=True))
    except CryptoError as exc:
        raise ConnectionError_("Forge cannot keep keys yet: its encryption secret is not set.", status=500) from exc
    if stored == LIVE:
        row.live_ct, row.live_iv = ct, iv
    else:
        row.test_ct, row.test_iv = ct, iv
    row.fields_set = {**(row.fields_set or {}), stored: sorted(k for k, v in keys.items() if v)}


def _clear(row: Connection, side: str) -> None:
    stored = _stored_side(row, side)
    if stored == LIVE:
        row.live_ct = row.live_iv = None
    else:
        row.test_ct = row.test_iv = None
    row.fields_set = {k: v for k, v in (row.fields_set or {}).items() if k != stored}


async def _field_names(db: Any, row: Connection, side: str) -> set[str]:
    """The names of the fields a side holds, WITHOUT opening a key: kept beside its own set, or (brought over)
    the names of the rows it reads."""
    if has_keys(row, side):
        return set((row.fields_set or {}).get(_stored_side(row, side)) or ())
    src = row.source if isinstance(row.source, dict) else None
    connector = C.get(row.connector)
    if not src or connector is None:
        return set()
    if src.get("kind") == "app" and connector.serves == C.SIGN_IN:
        from services.blueprint.projection import sso_secret_names
        names = sso_secret_names(str(src.get("entry") or ""))
        field = {names["issuerKey"]: "issuer", names["clientIdKey"]: "client_id", names["clientSecretKey"]: "client_secret"}
        scope = str(src.get("scope") or "")
        return {field[r.key] for r in await _rows(db, row.org_id, list(field))
                if r.provider == scope or not r.provider.startswith("signin:")}
    return {r.key for r in await _rows(db, row.org_id, [f.name for f in connector.fields])
            if not r.provider.startswith(("signin:", "app:"))}


# --------------------------------------------------------------------------- #
# Reading and changing
# --------------------------------------------------------------------------- #

async def list_for_org(db: Any, org_id: Any) -> list[Connection]:
    return list((await db.execute(select(Connection).where(
        Connection.org_id == org_id, Connection.deleted_at.is_(None)).order_by(Connection.created_at))).scalars().all())


async def get(db: Any, org_id: Any, connection_id: Any) -> Connection:
    try:
        cid = uuid.UUID(str(connection_id))
    except ValueError as exc:
        raise ConnectionError_("No such connection.", status=404) from exc
    row = (await db.execute(select(Connection).where(
        Connection.id == cid, Connection.org_id == org_id, Connection.deleted_at.is_(None)))).scalar_one_or_none()
    if row is None:
        raise ConnectionError_("No such connection.", status=404)
    return row


def _label(text: Any, fallback: str) -> str:
    out = " ".join(str(text or "").split())[:LABEL_MAX]
    return out or fallback


async def create(db: Any, org_id: Any, connector_id: str, *, label: str = "", shared: bool = False,
                 by: Any = None) -> Connection:
    connector = next((c for c in C.available_to(org_id) if c.id == connector_id), None)
    if connector is None:
        raise ConnectionError_(f"Forge does not know how to connect to {connector_id!r}.")
    row = Connection(id=uuid.uuid4(), org_id=org_id, connector=connector.id, label=_label(label, connector.name),
                     shared=bool(shared), checks={}, setup=[], fields_set={}, created_by=by, updated_by=by)
    db.add(row)
    await db.flush()
    return row


async def set_keys(db: Any, row: Connection, side: str, values: dict[str, Any], *, by: Any = None,
                   obtained: bool = False) -> Connection:
    """Save one side's keys. A field left empty keeps what it had, and a null clears it;
    the whole set is refused when a required field would be empty, or the keys say they are the other side's."""
    if side not in SIDES:
        raise ConnectionError_("Keys are saved for Test or for Live.")
    connector = C.get(row.connector)
    if connector is None:
        raise ConnectionError_("This connection's system is no longer offered.", status=409)
    # A value the provider sign-in fills (`obtained`) is never typed: only the sign-in sets it.
    allowed = connector.fields if obtained else connector.typed_fields()
    unknown = sorted(set(values) - {f.name for f in allowed})
    if unknown:
        raise ConnectionError_(f"{connector.name} has no field called {', '.join(unknown)}.")
    merged = {**(await keys_of(db, row, side))}
    for name, value in values.items():
        if value is None:            # cleared on purpose
            merged.pop(name, None)
            continue
        text = str(value).strip()
        if text:                     # empty: kept as it was (a secret is never sent back to be re-sent)
            merged[name] = text
    missing = connector.missing(merged)
    if missing:
        raise ConnectionError_(f"{connector.name} needs: {', '.join(missing)}.")
    said = connector.side_of(merged)
    if said and not row.shared and said != side:
        other = "Test" if said == TEST else "Live"
        raise ConnectionError_(f"These are {other} keys: save them under {other}.")
    seal(row, side, merged)
    row.source = None if all(has_keys(row, s) for s in SIDES) else row.source
    row.checks = {k: v for k, v in (row.checks or {}).items() if k != _stored_side(row, side)}
    row.updated_by = by
    await db.flush()
    return row


async def clear_keys(db: Any, row: Connection, side: str, *, by: Any = None) -> Connection:
    _clear(row, side)
    row.updated_by = by
    await db.flush()
    return row


async def change(db: Any, row: Connection, *, label: str | None = None, shared: bool | None = None,
                 by: Any = None) -> Connection:
    if label is not None:
        row.label = _label(label, row.label)
    if shared is not None and bool(shared) != row.shared:
        if shared and row.test_ct and not row.live_ct:
            # The one set becomes the live set: what served Test now serves both.
            keys = _own_keys(row, TEST)
            row.shared = True
            seal(row, LIVE, keys)
        else:
            row.shared = bool(shared)
        if row.shared:
            # One set now serves both: the Test set is not kept beside it.
            row.test_ct = row.test_iv = None
    row.updated_by = by
    await db.flush()
    return row


async def remove(db: Any, row: Connection, *, by: Any = None) -> None:
    row.deleted_at = datetime.now(timezone.utc)
    row.updated_by = by
    await db.flush()


def record_check(row: Connection, side: str, result: dict[str, Any]) -> None:
    """Keep a Test's result on the side it proved (no key is ever in one)."""
    kept = {k: v for k, v in result.items() if k in ("ok", "said", "fix", "steps", "at")}
    row.checks = {**(row.checks or {}), _stored_side(row, side): kept}


#: What a connection's card says, worst first.
FAILING, NEEDS_ACTION, CONNECTED, NOT_CONNECTED = "failing", "needs_action", "connected", "not_connected"


def status(row: Connection, setup_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """{state, reasons}: Failing when a side's last Test was refused; Needs action when a side is not signed in,
    not yet tested, or something at the provider is not set; Connected when every side with keys is proven."""
    from services.connections.oauth import signed_in
    connector = C.get(row.connector)
    sides = [s for s in ((LIVE,) if row.shared else SIDES) if has_keys(row, s) or row.source]
    if not sides or connector is None:
        return {"state": NOT_CONNECTED, "reasons": []}
    reasons: list[str] = []
    failing = False
    for side in sides:
        words = "" if row.shared else (" on Test" if side == TEST else " on Live")
        check = (row.checks or {}).get(_stored_side(row, side)) or {}
        if connector.oauth and has_keys(row, side) and not signed_in(connector, set((row.fields_set or {}).get(_stored_side(row, side)) or ())):
            reasons.append(f"Not signed in{words} yet.")
        elif check.get("ok") is False:
            failing = True
            reasons.append(f"{check.get('said') or 'The last test failed'}{words}.".replace("..", "."))
        elif not check:
            reasons.append(f"Not tested{words} yet.")
    # A permission or a note is proven by a passing Test (the call could not pass without it); an address, a
    # webhook or a DNS record is not, as the Test does not use them.
    proven = any(((row.checks or {}).get(_stored_side(row, side)) or {}).get("ok") is True for side in sides)
    todo = [v for i in (setup_items or []) for v in i.get("values", []) if not v.get("done")
            and not (proven and i.get("kind") in ("permission", "note"))]
    if todo:
        reasons.append(f"{len(todo)} thing{'s' if len(todo) != 1 else ''} to set at the provider.")
    return {"state": FAILING if failing else NEEDS_ACTION if reasons else CONNECTED, "reasons": reasons}


def view(row: Connection, *, in_use: int = 0, setup_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A connection as the screens show it. Names of the fields set, never values."""
    from services.connections.oauth import signed_in
    connector = C.get(row.connector)
    sides: dict[str, Any] = {}
    for side in SIDES:
        own = _own_keys(row, side) if has_keys(row, side) else {}
        names = set((row.fields_set or {}).get(_stored_side(row, side)) or ())
        sides[side] = {"set": has_keys(row, side) or bool(row.source),
                       "fields": {f.name: (C.mask(own[f.name]) if f.secret else own[f.name])
                                  for f in (connector.typed_fields() if connector else ()) if own.get(f.name)},
                       "signedIn": bool(connector and connector.oauth and signed_in(connector, names)),
                       "check": (row.checks or {}).get(_stored_side(row, side))}
    return {"id": str(row.id), "connector": row.connector, "connectorName": connector.name if connector else row.connector,
            "group": connector.group if connector else "", "serves": connector.serves if connector else "",
            "label": row.label, "shared": bool(row.shared), "broughtOver": bool(row.source), "sides": sides,
            "signIn": bool(connector and connector.oauth), "status": status(row, setup_items),
            "setupOpen": sum(1 for i in (setup_items or []) for v in i.get("values", []) if not v.get("done")),
            "inUse": in_use, "updatedAt": row.updated_at.isoformat() if row.updated_at else None}


# --------------------------------------------------------------------------- #
# Applications
# --------------------------------------------------------------------------- #

async def app_rows(db: Any, project_id: Any) -> list[AppConnection]:
    return list((await db.execute(select(AppConnection).where(AppConnection.project_id == project_id))).scalars().all())


async def choose(db: Any, project: Any, need: str, *, test: Any = ..., live: Any = ..., by: Any = None) -> AppConnection:
    """Point one of an app's needs at a connection, for Test, for Live or both (None: no connection on that side)."""
    kind = C.need_kind(need)
    if not kind:
        raise ConnectionError_(f"{need!r} is not something an app connects for.")
    row = (await db.execute(select(AppConnection).where(
        AppConnection.project_id == project.id, AppConnection.need == need))).scalar_one_or_none()
    if row is None:
        row = AppConnection(id=uuid.uuid4(), project_id=project.id, need=need)
        db.add(row)
    for side, chosen in ((TEST, test), (LIVE, live)):
        if chosen is ...:
            continue
        if chosen is None or chosen == "":
            value = None
        else:
            conn = await get(db, project.org_id, chosen)
            connector = C.get(conn.connector)
            if connector is None or connector.serves != kind:
                raise ConnectionError_(f"{conn.label} cannot serve this app's {C.NEED_WORDS.get(kind, kind)}.")
            value = conn.id
        setattr(row, f"{side}_connection_id", value)
    row.updated_by = by
    await db.flush()
    return row


async def env_for_app(db: Any, project: Any, environment: str) -> tuple[dict[str, str], tuple[str, ...]]:
    """(the names and values this side of the app is given from its connections, the names it must not carry).

    Applied over the organisation's older keys. An app with no connection rows gets ({}, ()): nothing changes."""
    side = side_of_environment(environment)
    rows = await app_rows(db, project.id)
    env: dict[str, str] = {}
    remove: set[str] = set()
    for app_row in rows:
        kind = C.need_kind(app_row.need)
        if not kind:
            continue
        # Every name a connector of this kind could give the app for this need: none of them reaches it
        # unless the chosen connection gives it.
        for connector in C.serving(kind, app_row.need):
            remove |= connector.names_for(app_row.need)
        chosen_id = getattr(app_row, f"{side}_connection_id")
        conn = await db.get(Connection, chosen_id) if chosen_id else None
        if conn is None or conn.deleted_at is not None or conn.org_id != project.org_id:
            continue
        connector = C.get(conn.connector)
        if connector is None:
            continue
        given = connector.env_for(await keys_of(db, conn, side), app_row.need)
        env.update(given)
    remove -= set(env)
    return env, tuple(sorted(remove))


async def presence_for_app(db: Any, project: Any) -> tuple[set[str], set[str]]:
    """(the names some side of the app is given by its connections, the names no side of it may carry) — names
    only, nothing opened. For "is this app connected?": a name counts when either side has it."""
    given: dict[str, set[str]] = {TEST: set(), LIVE: set()}
    removed: dict[str, set[str]] = {TEST: set(), LIVE: set()}
    for app_row in await app_rows(db, project.id):
        kind = C.need_kind(app_row.need)
        if not kind:
            continue
        every = set().union(*(c.names_for(app_row.need) for c in C.serving(kind, app_row.need)))
        for side in SIDES:
            removed[side] |= every
            chosen_id = getattr(app_row, f"{side}_connection_id")
            conn = await db.get(Connection, chosen_id) if chosen_id else None
            connector = C.get(conn.connector) if conn is not None else None
            if conn is None or conn.deleted_at is not None or conn.org_id != project.org_id or connector is None:
                continue
            given[side] |= connector.names_given(await _field_names(db, conn, side), app_row.need)
    both_given = given[TEST] | given[LIVE]
    return both_given, (removed[TEST] & removed[LIVE]) - both_given


async def env_for_output_dir(db: Any, output_dir: Any, environment: str) -> tuple[dict[str, str], tuple[str, ...]]:
    """`env_for_app` for the project kept at `output_dir` (the preview's writer knows the folder, not the project)."""
    from models.project import Project
    if not output_dir:
        return {}, ()
    project = (await db.execute(select(Project).where(
        Project.output_dir == str(output_dir).rstrip("/")))).scalars().first()
    return await env_for_app(db, project, environment) if project is not None else ({}, ())


# --------------------------------------------------------------------------- #
# Bringing over what an organisation set before Connections
# --------------------------------------------------------------------------- #

def _load_doc(output_dir: Any) -> dict | None:
    if not output_dir:
        return None
    try:
        return json.loads((Path(output_dir) / ".forge" / "blueprint" / "current.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _sso_entries(doc: dict | None) -> list[dict]:
    sec = ((doc or {}).get("security") or {}).get("signIn") if isinstance((doc or {}).get("security"), dict) else None
    return [e for e in ((sec or {}).get("sso") or []) if isinstance(e, dict) and e.get("id")]


def _mail_in_use(doc: dict | None, set_names: set[str]) -> str | None:
    """The mail connector an app sends through today: the one it declares when its keys are set, else the
    runtime's own order (`services.smith.email_connect.LIVE_KEY`: mail server, Microsoft 365, Resend)."""
    from services.smith.email_connect import LIVE_KEY, declared
    row = declared(doc or {}) if doc else None
    provider = str((row or {}).get("provider") or "")
    if provider in LIVE_KEY and LIVE_KEY[provider] in set_names:
        return provider
    return next((p for p, key in LIVE_KEY.items() if key in set_names), None)


async def bring_over(db: Any, org_id: Any, *, by: Any = None) -> dict[str, Any]:
    """Make a connection for each set of keys the organisation holds and none yet stands for, and point the apps
    that use them at it, Test and Live alike (both sides read the same keys today). Safe to run again."""
    from models.project import Project
    from services.blueprint.projection import sso_secret_names
    from services.sign_in_keys import scope_for
    made: list[Connection] = []
    pointed = 0
    existing = await list_for_org(db, org_id)

    def has_source(source: dict) -> Connection | None:
        return next((c for c in existing + made if (c.source or {}) == source), None)

    rows = list((await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == org_id, PlatformIntegration.value_ct.isnot(None)))).scalars().all())
    org_names = {r.key for r in rows if not r.provider.startswith(("signin:", "app:"))}

    # The organisation's own: mail, maps, Mews.
    by_connector: dict[str, Connection] = {}
    for connector in C.CONNECTORS.values():
        if connector.serves == C.SIGN_IN or not connector.legacy_provider:
            continue
        lead = connector.lead_field()
        if not lead or lead not in org_names:
            continue
        source = {"kind": "organisation", "connector": connector.id}
        conn = has_source(source)
        if conn is None:
            conn = Connection(id=uuid.uuid4(), org_id=org_id, connector=connector.id, label=connector.name,
                              shared=True, source=source, checks={}, setup=[], fields_set={}, created_by=by, updated_by=by)
            db.add(conn)
            made.append(conn)
        by_connector[connector.id] = conn

    projects = list((await db.execute(select(Project).where(Project.org_id == org_id))).scalars().all())
    for project in projects:
        doc = _load_doc(project.output_dir)
        if doc is None:
            continue
        have = {r.need for r in await app_rows(db, project.id)}
        wanted: list[tuple[str, Connection]] = []
        mail = _mail_in_use(doc, org_names)
        if mail and mail in by_connector and C.EMAIL in _needs_of(doc):
            wanted.append((C.EMAIL, by_connector[mail]))
        for kind in (C.MAPS, C.MEWS):
            conn = next((c for cid, c in by_connector.items() if C.CONNECTORS[cid].serves == kind), None)
            if conn is not None and kind in _needs_of(doc):
                wanted.append((kind, conn))
        # Each sign-in entry whose keys are set: the app's own over the organisation's, as it signs in today.
        scope = scope_for(project.short_id)
        for entry in _sso_entries(doc):
            connector = C.for_sign_in_entry(entry)
            if connector is None:
                continue
            sso = sso_secret_names(str(entry["id"]))
            names = {sso["clientIdKey"], sso["clientSecretKey"]}
            held = {r.key for r in rows if r.key in names and (r.provider == scope or not r.provider.startswith("signin:"))}
            if names - held:
                continue
            source = {"kind": "app", "scope": scope, "entry": str(entry["id"])}
            conn = has_source(source)
            if conn is None:
                conn = Connection(id=uuid.uuid4(), org_id=org_id, connector=connector.id,
                                  label=_label(f"{connector.name} · {project.name or project.short_id}", connector.name),
                                  shared=True, source=source, checks={}, setup=[], fields_set={}, created_by=by, updated_by=by)
                db.add(conn)
                made.append(conn)
            wanted.append((f"{C.SIGN_IN}:{entry['id']}", conn))
        for need, conn in wanted:
            if need in have:
                continue
            db.add(AppConnection(id=uuid.uuid4(), project_id=project.id, need=need,
                                 test_connection_id=conn.id, live_connection_id=conn.id, updated_by=by))
            have.add(need)
            pointed += 1
    await db.flush()
    return {"made": [view(c) for c in made], "pointed": pointed}


def _needs_of(doc: dict | None) -> set[str]:
    """The kinds of connection an app's Blueprint says it needs."""
    return {n["kind"] for n in C.needs_of(doc)}


async def in_use_counts(db: Any, org_id: Any) -> dict[str, int]:
    from models.project import Project
    rows = (await db.execute(select(AppConnection).join(Project, Project.id == AppConnection.project_id).where(
        Project.org_id == org_id))).scalars().all()
    out: dict[str, int] = {}
    for r in rows:
        for cid in {r.test_connection_id, r.live_connection_id} - {None}:
            out[str(cid)] = out.get(str(cid), 0) + 1
    return out


__all__ = ["LIVE", "SIDES", "TEST", "ConnectionError_", "app_rows", "bring_over", "change", "choose", "clear_keys",
           "create", "env_for_app", "env_for_output_dir", "get", "has_keys", "in_use_counts", "keys_of", "list_for_org", "presence_for_app", "remove", "set_keys",
           "side_of_environment", "view"]
