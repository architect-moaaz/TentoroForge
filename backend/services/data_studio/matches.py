"""Cross-app links (spec §3.3, §6): "Customer in Shop and Guest in Stay look like the same person".

Code finds the candidates and measures them on the copied data; a person answers Yes, No or Not sure. A Yes is kept
(a `match` item) and puts a field on both records (`Catalogue.add_matches`) that reads the other record's label through
the value they share. It is never a free-form join: only a confirmed pair of fields, one row of the other app per shared
value, and only the rows the person may read there. Nothing is guessed from a field's meaning alone; the proposal is
the measured overlap of what the two copies hold.
"""
from __future__ import annotations

import re
from typing import Any

from services.data_studio import query as Q
from services.data_studio import store
from services.data_studio.catalogue import Catalogue, Field, RecordType, words

#: Words that name the same kind of value in different apps: a field in one group matches a field in the same group.
GROUPS: dict[str, set[str]] = {
    "email": {"email", "emailaddress", "mail", "contactemail", "workemail", "useremail", "customeremail", "guestemail"},
    "phone": {"phone", "phonenumber", "mobile", "mobilenumber", "telephone", "cell", "contactphone"},
    "tax": {"vat", "vatnumber", "vatid", "taxid", "taxnumber", "gst", "gstin", "ein", "nationalid", "passportnumber", "idnumber"},
    "reference": {"sku", "barcode", "ean", "upc", "isbn", "iban", "registrationnumber", "licensenumber", "plate"},
}
#: Equal names that say nothing: two apps each have a "name" or a "status" and they are not the same thing.
GENERIC = {"name", "title", "description", "notes", "note", "status", "type", "category", "address", "city", "country", "comment",
           "comments", "label", "code", "number", "reference", "text", "value", "kind", "state", "region", "id"}
#: What it takes to propose (and to accept a Yes): enough shared values, and values that identify one row each.
MIN_SHARED = 3
MIN_RATE = 0.5
MIN_UNIQUE = 0.9
MAX_PAIRS = 60


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _group(f: Field) -> str | None:
    n = _norm(f.name) or _norm(f.label)
    return next((g for g, names in GROUPS.items() if n in names or _norm(f.label) in names), None)


def _usable(r: RecordType, cat: Catalogue, org_id: Any) -> bool:
    return not r.live and store.has_table(org_id, r.app, r.table)


def _candidates(f: Field) -> bool:
    return f.kind == "text" and not f.sensitive and not f.virtual


def pair_key(a: dict[str, str], b: dict[str, str]) -> str:
    """The same pair whichever side is named first."""
    return "|".join(sorted([f"{a['record']}.{a['field']}", f"{b['record']}.{b['field']}"]))


def measure(org_id: Any, ra: RecordType, fa: Field, rb: RecordType, fb: Field) -> dict[str, Any]:
    """How the two copies' values overlap, counted in DuckDB over the copied files (no value is returned)."""
    import duckdb

    con = duckdb.connect()
    try:
        for stmt in store.duck_setup(org_id):
            con.execute(stmt)
        norm = lambda f: f"lower(trim(CAST({Q._q(f.name)} AS VARCHAR)))"  # noqa: E731
        con.execute(f"CREATE TEMP TABLE a_ AS SELECT {norm(fa)} AS v FROM {Q._parquet(org_id, ra)} WHERE {Q._q(fa.name)} IS NOT NULL")
        con.execute(f"CREATE TEMP TABLE b_ AS SELECT {norm(fb)} AS v FROM {Q._parquet(org_id, rb)} WHERE {Q._q(fb.name)} IS NOT NULL")
        a_rows, a_dist = con.execute("SELECT count(*), count(DISTINCT v) FROM a_ WHERE v <> ''").fetchone()
        b_rows, b_dist = con.execute("SELECT count(*), count(DISTINCT v) FROM b_ WHERE v <> ''").fetchone()
        shared = con.execute("SELECT count(DISTINCT v) FROM a_ WHERE v <> '' AND v IN (SELECT v FROM b_ WHERE v <> '')").fetchone()[0]
    finally:
        con.close()
    smaller = min(a_dist, b_dist)
    return {"a_rows": a_rows, "a_distinct": a_dist, "b_rows": b_rows, "b_distinct": b_dist, "shared": shared, "of": smaller,
            "rate": round(shared / smaller, 3) if smaller else 0.0,
            "a_unique": round(a_dist / a_rows, 3) if a_rows else 0.0, "b_unique": round(b_dist / b_rows, 3) if b_rows else 0.0}


def fits(m: dict[str, Any]) -> str | None:
    """None when the overlap is good enough to link on; else why not, in words."""
    if m["shared"] < MIN_SHARED:
        return f"Only {m['shared']} value{'' if m['shared'] == 1 else 's'} are in both, which is too few to say they are the same thing."
    if m["rate"] < MIN_RATE:
        return f"Only {round(m['rate'] * 100)}% of the values are in both."
    if m["a_unique"] < MIN_UNIQUE or m["b_unique"] < MIN_UNIQUE:
        return "Some rows share the same value here, so a row could be matched to the wrong one. Link on a value each row has to itself."
    return None


def _say(ra: RecordType, rb: RecordType, fa: Field, m: dict[str, Any]) -> str:
    return (f"{ra.label} in {ra.app_name} and {rb.label} in {rb.app_name} look like the same thing — "
            f"matched on {fa.label.lower()} for {round(m['rate'] * 100)}% of them ({m['shared']:,} of {m['of']:,}).")


def proposals(org_id: Any, cat: Catalogue, decided: set[str]) -> list[dict[str, Any]]:
    """Pairs of fields in different apps that look like the same thing, best first. `decided` holds `pair_key`s already
    answered (a Yes, a No or a Not sure), which are not proposed again."""
    recs = [r for r in cat.records() if _usable(r, cat, org_id)]
    pairs: list[tuple[RecordType, Field, RecordType, Field]] = []
    for i, ra in enumerate(recs):
        for rb in recs[i + 1:]:
            if ra.app == rb.app:
                continue
            for fa in filter(_candidates, ra.fields):
                for fb in filter(_candidates, rb.fields):
                    ga, gb = _group(fa), _group(fb)
                    same_kind = ga is not None and ga == gb
                    same_word = _norm(fa.name) == _norm(fb.name) and _norm(fa.name) not in GENERIC and len(_norm(fa.name)) >= 3
                    if not (same_kind or same_word):
                        continue
                    key = pair_key({"record": ra.key, "field": fa.name}, {"record": rb.key, "field": fb.name})
                    if key not in decided:
                        pairs.append((ra, fa, rb, fb))
    out = []
    for ra, fa, rb, fb in pairs[:MAX_PAIRS]:
        try:
            m = measure(org_id, ra, fa, rb, fb)
        except Exception:  # noqa: BLE001 — a table that cannot be read is not a candidate
            continue
        if fits(m):
            continue
        out.append({"a": {"record": ra.key, "field": fa.name, "label": f"{ra.label} in {ra.app_name}", "field_label": fa.label},
                    "b": {"record": rb.key, "field": fb.name, "label": f"{rb.label} in {rb.app_name}", "field_label": fb.label},
                    "matched_on": fa.label, "rate": m["rate"], "shared": m["shared"], "of": m["of"], "say": _say(ra, rb, fa, m)})
    return sorted(out, key=lambda p: (-p["rate"], -p["shared"]))
