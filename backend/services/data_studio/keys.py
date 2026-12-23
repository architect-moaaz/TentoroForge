"""Data Studio keys (plan 2026-12-22-data-studio-bi.md, part 4): how an outside tool — Excel, Google Sheets,
Looker, a script — reads Studio's agreed numbers without per-tool code.

A key is read-only, made by a data owner, limited to chosen reports, boards and datasets, and reads as one person:
the tool sees exactly the rows that person sees. It can expire and be revoked; when it was last used is kept. Only its
digest is stored; the key is shown once.

What a tool reads, the same three ways for every item:
- CSV and JSON — a report's answer, a board tile's answer, or a dataset's records;
- OData v4 — one entity set per report, board tile and dataset table, which Excel and most BI tools connect to
  natively (and refresh). `$top`, `$skip`, `$select`, `$filter` (eq, ne, gt, ge, lt, le, and, or, not, contains,
  startswith, endswith) and `$orderby` are honoured (plan 2026-12-23 part E), so Excel and Power Query fold their
  filters into the request; anything else (`$expand`, a function Studio lacks…) is refused in words rather than
  ignored, since ignoring one would hand back rows the tool believes were filtered. A filter is read here, never
  written into SQL, and runs over the rows the key's person may already see.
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
ANSWERED = ("$top", "$skip", "$select", "$format", "$filter", "$orderby")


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
    Excel asks for both), `X-Studio-Key`, or `?key=` (a tool that can only take an address)."""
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
                if t.get("kind") == "text" or not B.tile_query(t, reports.get(str(it.id)) or {}):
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


# ── $filter and $orderby (plan 2026-12-23 part E) ───────────────────────────

class ODataProblem(ValueError):
    """A filter or an order Studio cannot answer; the message says which part."""


_TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<dt>\d{4}-\d\d-\d\d(?:T[\d:.]+(?:Z|[+-]\d\d:\d\d)?)?)"
                    r"|(?P<num>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|(?P<punct>[(),])|(?P<word>[A-Za-z_][A-Za-z0-9_]*))")
_CMP = ("eq", "ne", "gt", "ge", "lt", "le")
_FNS = ("contains", "startswith", "endswith")
#: A filter longer than this is someone's mistake or an attack, not a tool's fold.
MAX_FILTER = 2000


def _tokens(text: str) -> list[tuple[str, Any]]:
    out, at = [], 0
    text = text.strip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m or m.end() == at:
            raise ODataProblem(f"$filter has something Data Studio cannot read near “{text[at:at + 20]}”.")
        at = m.end()
        kind = m.lastgroup
        v = m.group(kind)
        if kind == "str":
            out.append(("lit", v[1:-1].replace("''", "'")))
        elif kind == "dt":
            out.append(("lit", v))
        elif kind == "num":
            out.append(("lit", float(v)))
        elif kind == "punct":
            out.append((v, v))
        elif v in ("true", "false"):
            out.append(("lit", v == "true"))
        elif v == "null":
            out.append(("lit", None))
        else:
            out.append(("word", v))
    return out


def parse_filter(text: str, names: set[str]) -> Any:
    """`Region eq 'North' and Amount gt 10` as a small tree, or an ODataProblem saying what is not answered."""
    if len(text or "") > MAX_FILTER:
        raise ODataProblem("$filter is too long.")
    toks, pos = _tokens(text or ""), [0]

    def peek() -> tuple[str, Any] | None:
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take(kind: str | None = None, value: Any = None) -> tuple[str, Any]:
        t = peek()
        if t is None or (kind and t[0] != kind) or (value is not None and t[1] != value):
            raise ODataProblem("$filter ends too soon or has something out of place.")
        pos[0] += 1
        return t

    def prop() -> str:
        name = take("word")[1]
        if name not in names:
            raise ODataProblem(f"There is no {name} to filter by.")
        return name

    def lit() -> Any:
        return take("lit")[1]

    def term() -> Any:
        t = peek()
        if t and t[0] == "(":
            take("(")
            inner = either()
            take(")")
            return inner
        if t and t == ("word", "not"):
            take()
            return ("not", term())
        if t and t[0] == "word" and t[1] in _FNS:
            fn = take()[1]
            take("(")
            p = prop()
            take(",")
            v = lit()
            take(")")
            if not isinstance(v, str):
                raise ODataProblem(f"{fn} takes text in quotes.")
            return ("fn", fn, p, v)
        if t and t[0] == "word" and t[1] not in names:
            raise ODataProblem(f"Data Studio does not answer “{t[1]}” in $filter." if peek_is_call()
                               else f"There is no {t[1]} to filter by.")
        p = prop()
        op = take("word")[1]
        if op not in _CMP:
            raise ODataProblem(f"Data Studio does not answer “{op}” in $filter; use eq, ne, gt, ge, lt or le.")
        return ("cmp", op, p, lit())

    def peek_is_call() -> bool:
        return pos[0] + 1 < len(toks) and toks[pos[0] + 1][0] == "("

    def both() -> Any:
        left = term()
        while peek() == ("word", "and"):
            take()
            left = ("and", left, term())
        return left

    def either() -> Any:
        left = both()
        while peek() == ("word", "or"):
            take()
            left = ("or", left, both())
        return left

    tree = either()
    if peek() is not None:
        raise ODataProblem(f"$filter has something Data Studio cannot read: “{peek()[1]}”.")
    return tree


def _cmp(op: str, v: Any, lit: Any) -> bool:
    if op in ("eq", "ne") and (v is None or lit is None):
        return (v is None and lit is None) == (op == "eq")
    if v is None or lit is None:
        return False
    if isinstance(lit, bool) or isinstance(v, bool):
        a, b = bool(v), bool(lit)
    elif isinstance(lit, float):
        try:
            a, b = float(v), lit
        except (TypeError, ValueError):
            return False
    else:
        a, b = str(v), str(lit)
        if re.fullmatch(r"\d{4}-\d\d-\d\d", b) and re.match(r"\d{4}-\d\d-\d\dT", a) and op in ("eq", "ne"):
            a = a[:10]                  # a date set beside a date and time: the day is what is compared
    return {"eq": a == b, "ne": a != b, "gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]


def matches(tree: Any, row: dict[str, Any]) -> bool:
    kind = tree[0]
    if kind == "and":
        return matches(tree[1], row) and matches(tree[2], row)
    if kind == "or":
        return matches(tree[1], row) or matches(tree[2], row)
    if kind == "not":
        return not matches(tree[1], row)
    if kind == "fn":
        v = row.get(tree[2])
        if v is None:
            return False
        v = str(v)
        return {"contains": tree[3] in v, "startswith": v.startswith(tree[3]), "endswith": v.endswith(tree[3])}[tree[1]]
    return _cmp(tree[1], row.get(tree[2]), tree[3])


def parse_orderby(text: str, names: set[str]) -> list[tuple[str, bool]]:
    """`Amount desc, Region` as [(name, descending)]."""
    out = []
    for part in [p.strip() for p in (text or "").split(",") if p.strip()][:8]:
        bits = part.split()
        if bits[0] not in names or len(bits) > 2 or (len(bits) == 2 and bits[1] not in ("asc", "desc")):
            raise ODataProblem(f"$orderby cannot sort by “{part}”.")
        out.append((bits[0], len(bits) == 2 and bits[1] == "desc"))
    return out


def ordered(rows: list[dict[str, Any]], order: list[tuple[str, bool]]) -> list[dict[str, Any]]:
    """Rows sorted by each key in turn, empty values last either way."""
    out = list(rows)
    for name, desc in reversed(order):
        filled = [r for r in out if r.get(name) is not None]
        empty = [r for r in out if r.get(name) is None]
        filled.sort(key=lambda r: (isinstance(r[name], str), r[name]), reverse=desc)
        out = filled + empty
    return out
