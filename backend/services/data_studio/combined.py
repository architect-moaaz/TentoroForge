"""Combined records (plan 2026-12-23 part A): one kind of record made of several, from different apps or sources.

"All customers" is the Shop's customers and the Stay's guests read as one list: the data owner names the fields the
combined record has and, for each part, which of its fields fills each one. Every row says where it came from
(`came_from`), so a report can count customers by app as easily as in total. A combined record is a reading, never a
copy: each question reads every part's own copy, each part with the person's own row rules there, so combining
records never shows anyone a row they could not see in the part itself. Sensitive fields are never combined.

The body, as stored:

    {"parts": [{"record": "ab12cd34.customers", "fields": {"email": "email", "name": "fullName", "country": "country"}},
               {"record": "ef56gh78.guests",    "fields": {"email": "guestEmail", "name": "name", "country": ""}}],
     "fields": [{"name": "email", "label": "Email", "kind": "text"}, ...]}
"""
from __future__ import annotations

import re
from typing import Any

from services.data_studio import catalogue as C

MIN_PARTS, MAX_PARTS, MAX_FIELDS = 2, 8, 30
KINDS = ("text", "choice", "number", "money", "date", "time", "flag")
#: What a part's field may fill: a number fills a number, a date a date; anything reads as text.
_FITS = {"number": ("number", "money"), "money": ("number", "money"), "date": ("date", "time"), "time": ("date", "time"),
         "flag": ("flag",), "text": None, "choice": None}
_SQL = {"number": "DOUBLE", "money": "DOUBLE", "date": "DATE", "time": "TIMESTAMP", "flag": "BOOLEAN"}
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
APP_PREFIX = "cmb_"
CAME_FROM = "came_from"


class Problem(ValueError):
    """Why a combined record can't be saved, in words for the data owner."""


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:40] or "combined"


def clean(body: dict[str, Any] | None, cat: C.Catalogue | None) -> dict[str, Any]:
    """The body as stored, or a Problem naming the part or field that does not fit."""
    body = body if isinstance(body, dict) else {}
    fields_in = body.get("fields") if isinstance(body.get("fields"), list) else []
    fields, seen = [], set()
    for f in fields_in[:MAX_FIELDS + 1]:
        f = f if isinstance(f, dict) else {}
        label = str(f.get("label") or f.get("name") or "").strip()[:80]
        name = str(f.get("name") or _slug(label)).strip().lower()
        kind = str(f.get("kind") or "text")
        if not _NAME.match(name) or name in (CAME_FROM, "id"):
            raise Problem(f"“{label or name}” can't be a field's name here; use letters, numbers and _, not id or came_from.")
        if kind not in KINDS:
            raise Problem(f"“{label}” must be text, a choice, a number, money, a date, a time or yes/no.")
        if name in seen:
            raise Problem(f"Two fields are called “{name}”.")
        seen.add(name)
        fields.append({"name": name, "label": label or C.words(name), "kind": kind})
    if not fields:
        raise Problem("Name at least one field the combined record has, like Email or Country.")
    if len(fields) > MAX_FIELDS:
        raise Problem(f"A combined record has at most {MAX_FIELDS} fields.")
    parts_in = body.get("parts") if isinstance(body.get("parts"), list) else []
    if not (MIN_PARTS <= len(parts_in) <= MAX_PARTS):
        raise Problem(f"Combine between {MIN_PARTS} and {MAX_PARTS} kinds of record.")
    parts, keys = [], set()
    for p in parts_in:
        p = p if isinstance(p, dict) else {}
        key = str(p.get("record") or "")
        r = cat.record(key) if cat is not None else None
        if cat is not None and r is None:
            raise Problem("One of the parts is not in your data any more.")
        if r is not None and r.app.startswith(APP_PREFIX):
            raise Problem("A combined record can't be a part of another one.")
        if key in keys:
            raise Problem(f"{r.label if r else key} is in the list twice.")
        keys.add(key)
        mapping_in = p.get("fields") if isinstance(p.get("fields"), dict) else {}
        mapping: dict[str, str] = {}
        for f in fields:
            src = str(mapping_in.get(f["name"]) or "")
            if src and r is not None:
                g = r.field(src)
                if g is None:
                    raise Problem(f"{r.label} in {r.app_name} has no field “{src}”.")
                if g.sensitive:
                    raise Problem(f"“{g.label}” is sensitive in {r.app_name}, so it can't be combined.")
                if g.virtual or g.kind in ("file",):
                    raise Problem(f"“{g.label}” in {r.app_name} can't fill a field of a combined record.")
                fits = _FITS[f["kind"]]
                if fits is not None and g.kind not in fits:
                    raise Problem(f"“{g.label}” in {r.app_name} is {g.kind}, so it can't fill “{f['label']}”, which is {f['kind']}.")
            mapping[f["name"]] = src
        if not any(mapping.values()):
            raise Problem(f"Pick at least one field of {r.label if r else key} to fill the combined record.")
        parts.append({"record": key, "fields": mapping})
    return {"parts": parts, "fields": fields}


def suggest(cat: C.Catalogue, keys: list[str]) -> dict[str, Any]:
    """A first draft for the given parts: a field for every name (or label) at least two parts share, each part's field
    filling it. The data owner edits it before saving; nothing is saved from here."""
    recs = [r for r in (cat.record(k) for k in keys) if r is not None]
    by: dict[str, dict[str, C.Field]] = {}
    for r in recs:
        for g in r.fields:
            if g.sensitive or g.virtual or g.kind in ("file", "id", "link") or g.name == "id":
                continue
            by.setdefault(_slug(g.label), {})[r.key] = g
    fields, parts = [], {r.key: {} for r in recs}
    for name, got in by.items():
        if len(got) < 2 or not _NAME.match(name) or name in (CAME_FROM, "id"):
            continue
        kinds = {g.kind for g in got.values()}
        kind = next(iter(kinds)) if len(kinds) == 1 and next(iter(kinds)) in KINDS else \
            "number" if kinds <= {"number", "money"} else "date" if kinds <= {"date", "time"} else "text"
        fields.append({"name": name, "label": next(iter(got.values())).label, "kind": kind})
        for k, g in got.items():
            parts[k][name] = g.name
    return {"fields": fields[:MAX_FIELDS], "parts": [{"record": k, "fields": parts[k]} for k in parts]}


def record_of(item: Any, cat: C.Catalogue) -> C.App | None:
    """The combined record as the catalogue shows it, or None when a part is gone (it is then said on the item)."""
    b = item.body or {}
    parts = [p for p in b.get("parts") or [] if cat.record(str(p.get("record") or ""))]
    if len(parts) < MIN_PARTS or len(parts) != len(b.get("parts") or []):
        return None
    sid = APP_PREFIX + str(item.id).replace("-", "")[:8]
    names = [f"{cat.record(p['record']).label} ({cat.record(p['record']).app_name})" for p in parts]
    fields = [C.Field(name=f["name"], column=f["name"], label=f["label"], kind=f["kind"]) for f in b.get("fields") or []]
    fields.append(C.Field(name=CAME_FROM, column=CAME_FROM, label="Came from", kind="choice", choices=names,
                          description="Which of the combined records this row is."))
    fields.append(C.Field(name="id", column="id", label="Id", kind="id"))
    label = next((f["name"] for f in b.get("fields") or [] if f["kind"] in ("text", "choice")), "")
    rec = C.RecordType(key=f"{sid}.{_slug(item.name)}", app=sid, app_name=item.name, entity_id=str(item.id),
                       name=item.name, table=_slug(item.name), label_field=label,
                       description="Combined from " + ", ".join(names) + ".", fields=fields, union=parts)
    return C.App(short_id=sid, name=item.name, output_dir="", records=[rec], kind="combined")


def _text(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def sql(s: Any, record: C.RecordType) -> str:
    """The combined record's rows: every part's own copy, each read with the person's row rules there, as one list."""
    from services.data_studio.query import _q

    selects = []
    for i, p in enumerate(record.union or []):
        part = s.cat.record(p["record"])
        alias = f"p{i + 1}"
        cols = []
        for f in record.fields:
            if f.name in (CAME_FROM, "id"):
                continue
            src = (p.get("fields") or {}).get(f.name) or ""
            typ = _SQL.get(f.kind, "VARCHAR")
            cols.append(f"TRY_CAST({alias}.{_q(src)} AS {typ}) AS {_q(f.name)}" if src and part.field(src)
                        else f"CAST(NULL AS {typ}) AS {_q(f.name)}")
        cols.append(f"{_text(f'{part.label} ({part.app_name})')} AS {_q(CAME_FROM)}")
        rid = f"CAST({alias}.\"id\" AS VARCHAR)" if part.field("id") else "CAST(row_number() OVER () AS VARCHAR)"
        cols.append(f"{_text(f'{i + 1}:')} || {rid} AS \"id\"")
        own = s.restrict(alias, part)
        selects.append(f"SELECT {', '.join(cols)} FROM {s.source(part)} AS {alias}" + (f" WHERE {own}" if own else ""))
    return "(" + " UNION ALL ".join(selects) + ")"
