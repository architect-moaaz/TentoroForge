"""Data Studio keys (plan 2026-12-22-data-studio-bi.md, part 4): how an outside tool — Power BI, Excel, Tableau,
Looker, a script — reads Studio's agreed numbers without per-tool code.

A key is read-only, made by a data owner, limited to chosen reports, boards and datasets, and reads as one person:
the tool sees exactly the rows that person sees. It can expire and be revoked; when it was last used is kept. Only its
digest is stored; the key is shown once.

What a tool reads, the same three ways for every item:
- CSV and JSON — a report's answer, a board tile's answer, or a dataset's records;
- OData v4 — one entity set per report, board tile and dataset table, which Power BI, Excel and Tableau connect to
  natively (and refresh). `$top`, `$skip` and `$select` are honoured; a query option Studio does not answer
  (`$filter`, `$orderby`, `$expand`…) is refused in words rather than ignored, since ignoring one would hand back
  rows the tool believes were filtered.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
from typing import Any
from xml.sax.saxutils import escape

PREFIX = "fsk_"
KINDS = ("report", "board", "source", "feed")
MAX_ITEMS = 50
#: A dataset's records come a page at a time; OData follows `@odata.nextLink`.
PAGE = 1000
#: The most records one CSV or JSON download carries.
DOWNLOAD_MAX = 200_000
#: OData query options Studio answers; any other `$…` is refused.
ANSWERED = ("$top", "$skip", "$select", "$format")


def new_token() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def usable(key: Any, now: dt.datetime | None = None) -> str | None:
    """Why the key can't be used now, in words; None when it can."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if key.revoked_at is not None:
        return "This key was revoked."
    exp = key.expires_at
    if exp is not None and (exp if exp.tzinfo else exp.replace(tzinfo=dt.timezone.utc)) <= now:
        return "This key has expired. A data owner can make a new one."
    return None


def view(key: Any, names: dict[str, str] | None = None) -> dict[str, Any]:
    return {"id": str(key.id), "name": key.name, "last4": key.last4, "items": [
                {"id": i, "name": (names or {}).get(i)} for i in key.items or []],
            "acts_as": str(key.acts_as), "expires_at": key.expires_at.isoformat() if key.expires_at else None,
            "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
            "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None, "uses": key.uses or 0,
            "created_at": key.created_at.isoformat() if key.created_at else None}


def token_from(headers: Any, query: Any) -> str | None:
    """The key, from wherever the tool puts it: `Authorization: Bearer …`, Basic (as the user name or the password —
    Excel and Power BI ask for both), `X-Studio-Key`, or `?key=` (a tool that can only take an address)."""
    import base64

    auth = str(headers.get("authorization") or "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    if auth.lower().startswith("basic "):
        try:
            user, _, pw = base64.b64decode(auth[6:].strip()).decode("utf-8", "replace").partition(":")
        except ValueError:
            return None
        for part in (pw, user):
            if part.startswith(PREFIX):
                return part
        return None
    return (headers.get("x-studio-key") or query.get("key") or "").strip() or None


# ── naming the sets ────────────────────────────────────────────────────────

def set_name(*parts: str) -> str:
    """An OData identifier from words: letters, digits and _; starting with a letter."""
    s = re.sub(r"[^0-9A-Za-z]+", "_", "_".join(p for p in parts if p)).strip("_")[:100] or "Set"
    return s if s[0].isalpha() else "S_" + s


def sets_for(cat: Any, items: list[Any], reports: dict[str, dict[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Every entity set a key's items give: {name, item, kind: answer|records, tile?, record?, title}."""
    from services.data_studio import boards as B
    from services.data_studio import datasets

    out: list[dict[str, Any]] = []
    for it in items:
        short = str(it.id).replace("-", "")[:8]
        if it.kind == "report":
            out.append({"name": set_name(it.name, short), "item": it, "kind": "answer", "title": it.name})
        elif it.kind == "board":
            for t in (it.body or {}).get("tiles") or []:
                if t.get("kind") in ("text", "powerbi") or not B.tile_query(t, reports.get(str(it.id)) or {}):
                    continue
                out.append({"name": set_name(it.name, t.get("title") or str(t.get("id")), short), "item": it,
                            "kind": "answer", "tile": str(t.get("id")), "title": f"{it.name}: {t.get('title') or 'tile'}"})
        else:
            app = datasets.app_id(it.id) if it.kind == "source" else "feed_" + str(it.id).replace("-", "")[:8]
            for r in (r for a in cat.apps for r in a.records):
                if r.app == app:
                    out.append({"name": set_name(it.name, r.label, short), "item": it, "kind": "records",
                                "record": r.key, "title": f"{it.name}: {r.label}"})
    seen: dict[str, int] = {}
    for s in out:              # two items with the same name keep apart
        n = seen.get(s["name"], 0)
        seen[s["name"]] = n + 1
        if n:
            s["name"] = f"{s['name']}_{n + 1}"
    return out


# ── OData ──────────────────────────────────────────────────────────────────

EDM = {"number": "Edm.Double", "money": "Edm.Double", "flag": "Edm.Boolean", "date": "Edm.Date",
       "time": "Edm.DateTimeOffset", "percent": "Edm.Double"}


def answer_props(columns: list[dict[str, Any]]) -> list[dict[str, str]]:
    """An answer's columns as properties: Row (the key OData needs), then each column by a safe name."""
    props, seen = [{"name": "Row", "type": "Edm.Int64", "key": "Row"}], {"Row"}
    for c in columns:
        n = set_name(str(c.get("key") or c.get("label") or "Value"))
        while n in seen:
            n += "_"
        seen.add(n)
        edm = "Edm.String" if c.get("bucket") else EDM.get(str(c.get("kind")), "Edm.String")
        props.append({"name": n, "type": edm, "label": str(c.get("label") or n)})
    return props


def record_props(fields: list[dict[str, Any]]) -> list[dict[str, str]]:
    has_id = any(f["name"] == "id" for f in fields)
    props = [] if has_id else [{"name": "Row", "type": "Edm.Int64", "key": "Row"}]
    seen = {p["name"] for p in props}
    for f in fields:
        n = set_name(f["name"])
        while n in seen:
            n += "_"
        seen.add(n)
        props.append({"name": n, "type": "Edm.String" if f["name"] == "id" else EDM.get(f["kind"], "Edm.String"),
                      "label": f["label"], "field": f["name"], **({"key": n} if f["name"] == "id" else {})})
    return props


def value(v: Any, edm: str) -> Any:
    """One cell as OData JSON writes it."""
    if v is None:
        return None
    if edm == "Edm.Double":
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    if edm == "Edm.Boolean":
        return bool(v) if not isinstance(v, str) else v.lower() in ("true", "1", "yes")
    if edm == "Edm.Date":
        return str(v)[:10]
    if edm == "Edm.DateTimeOffset":
        s = str(v).replace(" ", "T")
        if len(s) == 10:
            s += "T00:00:00"
        return s if re.search(r"(Z|[+-]\d\d:\d\d)$", s) else s + "Z"
    if edm == "Edm.Int64":
        return int(v)
    return v if isinstance(v, str) else str(v)


def metadata(sets: list[dict[str, Any]], props: dict[str, list[dict[str, str]]]) -> str:
    """The CSDL document (EDMX 4.0) describing every set."""
    types, members = [], []
    for s in sets:
        p = props[s["name"]]
        key = next(x["name"] for x in p if x.get("key"))
        lines = [f'<EntityType Name="{s["name"]}"><Key><PropertyRef Name="{key}"/></Key>']
        for x in p:
            nullable = "false" if x.get("key") else "true"
            lines.append(f'<Property Name="{x["name"]}" Type="{x["type"]}" Nullable="{nullable}">'
                         f'<Annotation Term="Core.Description" String="{escape(x.get("label") or x["name"], {chr(34): "&quot;"})}"/>'
                         f"</Property>")
        lines.append("</EntityType>")
        types.append("".join(lines))
        members.append(f'<EntitySet Name="{s["name"]}" EntityType="Studio.{s["name"]}">'
                       f'<Annotation Term="Core.Description" String="{escape(s["title"], {chr(34): "&quot;"})}"/></EntitySet>')
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<edmx:Edmx xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx" Version="4.0">'
            '<edmx:Reference Uri="https://oasis-tcs.github.io/odata-vocabularies/vocabularies/Org.OData.Core.V1.xml">'
            '<edmx:Include Namespace="Org.OData.Core.V1" Alias="Core"/></edmx:Reference>'
            '<edmx:DataServices><Schema xmlns="http://docs.oasis-open.org/odata/ns/edm" Namespace="Studio">'
            + "".join(types) + '<EntityContainer Name="DataStudio">' + "".join(members) + "</EntityContainer>"
            "</Schema></edmx:DataServices></edmx:Edmx>")


def refused_options(query: Any) -> list[str]:
    return sorted(k for k in query.keys() if k.startswith("$") and k not in ANSWERED)
