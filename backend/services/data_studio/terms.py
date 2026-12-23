"""Terms as the organisation's metrics layer (plan 2026-12-22-data-studio-bi.md, part 1).

A term is the one agreed definition of a number or a group of records. Everything else points at it by name — reports,
board tiles, row rules, rates — so a number means the same thing wherever it is shown. This module keeps that true:

- **Review.** Only an *agreed* term counts in any number. Anyone who may create in Studio may propose a new term or a
  change to one; it waits, changing nothing, until a data owner accepts it. A data owner's own change waits too, so
  the impact is seen before anything moves.
- **Lineage.** What each item uses, and what uses each term — directly, through a rate, or through a board's report.
- **Impact.** A proposed change run both ways on the current copy, for every report and tile that would move.
- **Canonical answers.** An answer that copied a term's conditions out is stored as the term, so it follows the term.

State lives in the term's body (`status`, `agreed_by`, `agreed_at`, `proposal`); a term written before this has no
status and is agreed.
"""
from __future__ import annotations

import copy
import datetime as dt
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.data_studio import StudioItem
from services.data_studio import access as A
from services.data_studio import items as I

#: The definition's own fields: what a proposal may change and what the impact compares.
DEFINITION = ("definition", "record", "where", "measure", "rate")
#: How many reports and tiles an impact runs, at most (each runs twice).
IMPACT_LIMIT = 20


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def status(body: dict[str, Any] | None) -> str:
    return (body or {}).get("status") or "agreed"


def definition(body: dict[str, Any] | None) -> dict[str, Any]:
    return {k: (body or {}).get(k) for k in DEFINITION}


def agreed_only(rows: list[StudioItem]) -> list[StudioItem]:
    """The terms that count in numbers: agreed, named, not deleted."""
    return [t for t in rows if t.deleted_at is None and t.name.strip() and status(t.body) == "agreed"]


def for_catalogue(rows: list[StudioItem]) -> dict[str, dict[str, Any]]:
    """`Catalogue.terms`: each agreed term's current definition, by lower-case name. A pending proposal is not in it."""
    return {t.name.strip().lower(): {"name": t.name.strip(), **definition(t.body)} for t in agreed_only(rows)}


# ── review ─────────────────────────────────────────────────────────────────

def new_body(clean: dict[str, Any], who: A.Who, owner: bool) -> dict[str, Any]:
    """A new term: agreed at once when a data owner writes it (nothing uses it yet), otherwise proposed."""
    if owner:
        return {**clean, "status": "agreed", "agreed_by": who.email, "agreed_at": now()}
    return {**clean, "status": "proposed", "proposed_by": who.email, "proposed_at": now()}


def propose(item: StudioItem, who: A.Who, clean: dict[str, Any] | None, name: str | None, note: str = "") -> dict[str, Any]:
    """The term's body with a change waiting beside its current definition. A proposed (not yet agreed) term is
    changed in place instead: nothing uses it, so there is nothing to protect."""
    body = dict(item.body or {})
    wanted_name = (name or "").strip()[:255] or None
    if status(body) == "proposed":
        return {**body, **(clean or {})}
    if (clean is None or definition(clean) == definition(body)) and (not wanted_name or wanted_name == item.name):
        return body                                                     # nothing would change: no proposal
    body["proposal"] = {"body": definition(clean) if clean is not None else definition(body),
                        "name": wanted_name if wanted_name and wanted_name != item.name else None,
                        "by": who.email, "at": now(), "note": str(note or "")[:500]}
    return body


async def accept(db: AsyncSession, item: StudioItem, who: A.Who) -> StudioItem:
    """A data owner agrees a proposed term, or the change waiting on an agreed one. A rename is carried to every
    report, tile, row rule and rate that names the term, so none of them is left pointing at nothing."""
    body = dict(item.body or {})
    stamp = {"agreed_by": who.email, "agreed_at": now()}
    if status(body) == "proposed":
        body = {**{k: v for k, v in body.items() if k not in ("proposal", "proposed_by", "proposed_at")},
                "status": "agreed", **stamp}
        await I.save(db, item, who, body=body)
        await I.event(db, item.org_id, item.id, who.email, "term_agreed", {"name": item.name, "new": True})
        return item
    p = body.get("proposal")
    if not p:
        raise HTTPException(status_code=409, detail="There is no change waiting on this term.")
    old_name = item.name
    new = {**{k: v for k, v in body.items() if k != "proposal"}, **(p.get("body") or {}), "status": "agreed", **stamp}
    if p.get("name"):
        await I._term_name_is_free(db, item.org_id, p["name"], besides=item.id)
    await I.save(db, item, who, name=p.get("name"), body=new)
    renamed = 0
    if p.get("name") and p["name"].strip().lower() != old_name.strip().lower():
        renamed = await rename_everywhere(db, item.org_id, old_name, p["name"], who)
    await I.event(db, item.org_id, item.id, who.email, "term_agreed",
                  {"name": item.name, "was": old_name if p.get("name") else None, "renamed_in": renamed, "by": p.get("by")})
    return item


async def turn_down(db: AsyncSession, item: StudioItem, who: A.Who) -> StudioItem | None:
    """Clear the change waiting on an agreed term; a proposed term that is turned down is removed (it was never used)."""
    body = dict(item.body or {})
    if status(body) == "proposed":
        await I.remove(db, item, who)
        await I.event(db, item.org_id, item.id, who.email, "term_turned_down", {"name": item.name, "new": True})
        return None
    if not body.get("proposal"):
        raise HTTPException(status_code=409, detail="There is no change waiting on this term.")
    by = body["proposal"].get("by")
    body.pop("proposal", None)
    item.body = body                    # not a new version: the agreed definition did not change
    await I.event(db, item.org_id, item.id, who.email, "term_turned_down", {"name": item.name, "by": by})
    return item


# ── what uses what ─────────────────────────────────────────────────────────

def _query_terms(q: Any) -> set[str]:
    q = q if isinstance(q, dict) else {}
    out = {str(c["term"]) for c in q.get("where") or [] if isinstance(c, dict) and c.get("term")}
    out |= {str(m["term"]) for m in q.get("measures") or [] if isinstance(m, dict) and m.get("term")}
    return out


def direct_terms(item: StudioItem) -> set[str]:
    """The term names an item names itself (not through another item)."""
    b = item.body or {}
    if item.kind == "report":
        return _query_terms(b.get("query"))
    if item.kind == "board":
        return set().union(*[_query_terms(t.get("query")) for t in b.get("tiles") or [] if isinstance(t, dict)] or [set()])
    if item.kind == "term":
        rate = b.get("rate") or {}
        return {str(rate[k]) for k in ("top", "bottom") if rate.get(k)}
    if item.kind == "source":
        return set().union(*[_query_terms({"where": r.get("where")}) for t in b.get("tables") or [] if isinstance(t, dict)
                             for r in t.get("row_rules") or [] if isinstance(r, dict)] or [set()])
    return set()


def _reports_of(board: StudioItem) -> set[str]:
    return {str(t["report_id"]) for t in (board.body or {}).get("tiles") or [] if isinstance(t, dict) and t.get("report_id")}


async def _all(db: AsyncSession, org_id: uuid.UUID) -> list[StudioItem]:
    return list((await db.execute(select(StudioItem).where(
        StudioItem.org_id == org_id, StudioItem.deleted_at.is_(None),
        StudioItem.kind.in_(("report", "board", "term", "source"))))).scalars().all())


def _ref(item: StudioItem, via: str | None = None) -> dict[str, Any]:
    return {"id": str(item.id), "kind": item.kind, "name": item.name, "trusted": item.trusted, **({"via": via} if via else {})}


def used_by_items(everything: list[StudioItem], name: str) -> list[tuple[StudioItem, str | None]]:
    """Every item that uses the term `name`: directly, through a rate built on it, or through a report on a board."""
    key = name.strip().lower()
    terms_using = {t.name.strip().lower(): t for t in everything if t.kind == "term" and key in {x.lower() for x in direct_terms(t)}}
    out: list[tuple[StudioItem, str | None]] = [(t, None) for t in terms_using.values()]
    reports: dict[str, StudioItem] = {}
    for it in everything:
        if it.kind == "term":
            continue
        names = {x.lower() for x in direct_terms(it)}
        if key in names:
            out.append((it, None))
            if it.kind == "report":
                reports[str(it.id)] = it
        else:
            via = next((terms_using[n].name for n in names if n in terms_using), None)
            if via:
                out.append((it, f"through “{via}”"))
                if it.kind == "report":
                    reports[str(it.id)] = it
    seen = {str(i.id) for i, _ in out}
    for board in (b for b in everything if b.kind == "board"):
        hit = next((reports[r] for r in _reports_of(board) if r in reports), None)
        if hit is not None and str(board.id) not in seen:
            out.append((board, f"through the report “{hit.name}”"))
    return out


async def lineage(db: AsyncSession, item: StudioItem, who: A.Who) -> dict[str, Any]:
    """What this item uses (terms; a board's reports too) and, for a term, what uses it. Items the person may not
    open are counted, never named."""
    everything = await _all(db, item.org_id)
    by_name = {t.name.strip().lower(): t for t in everything if t.kind == "term"}
    by_id = {str(i.id): i for i in everything}
    uses: list[dict[str, Any]] = []
    for n in sorted(direct_terms(item), key=str.lower):
        t = by_name.get(n.lower())
        uses.append(_ref(t) if t else {"kind": "term", "name": n, "missing": True})
    if item.kind == "board":
        for rid in sorted(_reports_of(item)):
            r = by_id.get(rid)
            if r is not None and await A.level(db, r, who):
                uses.append(_ref(r))
                uses += [{**_ref(by_name[n.lower()]), "via": f"through the report “{r.name}”"}
                         for n in sorted(direct_terms(r), key=str.lower) if n.lower() in by_name]
    used_by, hidden = [], 0
    if item.kind == "term":
        for it, via in used_by_items(everything, item.name):
            if await A.level(db, it, who):
                used_by.append(_ref(it, via))
            else:
                hidden += 1
    return {"uses": uses, "used_by": used_by, "hidden": hidden}


async def rename_everywhere(db: AsyncSession, org_id: uuid.UUID, old: str, new: str, who: A.Who) -> int:
    """Carry a term's new name into everything that names it. Each changed item keeps a version, as any save does."""
    key = old.strip().lower()

    def fix_query(q: Any) -> Any:
        if not isinstance(q, dict):
            return q
        q = copy.deepcopy(q)
        for part in ("where", "measures"):
            for c in q.get(part) or []:
                if isinstance(c, dict) and str(c.get("term") or "").strip().lower() == key:
                    c["term"] = new
        return q

    changed = 0
    for it in await _all(db, org_id):
        b = copy.deepcopy(it.body or {})
        if it.kind == "report":
            b["query"] = fix_query(b.get("query"))
        elif it.kind == "board":
            for t in b.get("tiles") or []:
                if isinstance(t, dict):
                    t["query"] = fix_query(t.get("query"))
        elif it.kind == "term":
            for side in ("top", "bottom"):
                if str((b.get("rate") or {}).get(side) or "").strip().lower() == key:
                    b["rate"][side] = new
        elif it.kind == "source":
            for t in b.get("tables") or []:
                for r in t.get("row_rules") or []:
                    r["where"] = fix_query({"where": r.get("where")}).get("where")
        if b != (it.body or {}):
            was_trusted = it.trusted
            await I.save(db, it, who, body=b)
            it.trusted = was_trusted          # the same meaning under its new name: a trusted item stays trusted
            changed += 1
    return changed


# ── impact ─────────────────────────────────────────────────────────────────

def _summary(out: dict[str, Any]) -> dict[str, Any]:
    """An answer in one line: its number, or how many rows and the first value's total."""
    cols, rows = out.get("columns") or [], out.get("rows") or []
    m = next((i for i, c in enumerate(cols) if c.get("role") == "measure"), None)
    if m is not None and len(rows) == 1 and not any(c.get("role") == "dimension" for c in cols):
        return {"number": rows[0][m]}
    total = None
    if m is not None:
        try:
            total = round(sum(float(r[m] or 0) for r in rows), 2)
        except (TypeError, ValueError):
            total = None
    return {"rows": len(rows), "total": total}


def proposed_catalogue(cat: Any, item: StudioItem) -> Any:
    """The catalogue as it would be with this term's proposal (or, for a proposed term, the term itself) agreed."""
    after = copy.copy(cat)
    after.terms = dict(getattr(cat, "terms", None) or {})
    body = item.body or {}
    p = body.get("proposal")
    new_def = (p or {}).get("body") if p else definition(body)
    new_name = ((p or {}).get("name") or item.name).strip()
    after.terms.pop(item.name.strip().lower(), None)
    after.terms[new_name.lower()] = {"name": new_name, **(new_def or {})}
    return after


def _renamed_query(q: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    q = copy.deepcopy(q)
    for part in ("where", "measures"):
        for c in q.get(part) or []:
            if isinstance(c, dict) and str(c.get("term") or "").strip().lower() == old.strip().lower():
                c["term"] = new
    return q


def impact_queries(item: StudioItem, everything: list[StudioItem]) -> list[dict[str, Any]]:
    """The report objects an impact runs (for working out whose rows it reads)."""
    out = [{"from": {"record": (item.body or {}).get("record") or ""}}]
    for it, _via in used_by_items(everything, item.name):
        if it.kind == "report":
            out.append((it.body or {}).get("query") or {})
        elif it.kind == "board":
            out += [t["query"] for t in (it.body or {}).get("tiles") or [] if isinstance(t, dict) and isinstance(t.get("query"), dict)]
    return out


def impact(org_id: Any, cat: Any, item: StudioItem, everything: list[StudioItem], *, allowed: Any = None) -> dict[str, Any]:
    """What agreeing the waiting change would move: each report and tile that uses the term, run now and as it
    would be — on the rows the person reviewing may see (`allowed`), like every other number in Studio."""
    from services.data_studio import query as Q

    after = proposed_catalogue(cat, item)
    p = (item.body or {}).get("proposal") or {}
    new_name = p.get("name") or item.name
    runs: list[tuple[StudioItem, str, dict[str, Any]]] = []
    rules: list[dict[str, Any]] = []
    for it, via in used_by_items(everything, item.name):
        if it.kind == "report":
            runs.append((it, it.name, (it.body or {}).get("query") or {}))
        elif it.kind == "board":
            for t in (it.body or {}).get("tiles") or []:
                if isinstance(t, dict) and isinstance(t.get("query"), dict):
                    runs.append((it, f"{it.name}: {t.get('title') or 'a tile'}", t["query"]))
        elif it.kind == "source":
            rules.append({**_ref(it, via), "says": "changes which rows people see in this source's data"})
        elif it.kind == "term":
            pass                       # a rate on this term: its own reports are among the uses above
    seen, rows = set(), []
    for it, label, q in runs[:IMPACT_LIMIT]:
        key = (str(it.id), label)
        if key in seen:
            continue
        seen.add(key)
        row: dict[str, Any] = {**_ref(it), "label": label}
        for side, c, query in (("before", cat, q), ("after", after, _renamed_query(q, item.name, new_name))):
            try:
                row[side] = _summary(Q.run(org_id, c, query, allowed=allowed))
            except Q.QueryProblem as exc:
                row[side] = {"cannot": str(exc)}
        row["changes"] = row["before"] != row["after"]
        rows.append(row)
    return {"reports": rows, "row_rules": rules, "more": max(0, len(runs) - IMPACT_LIMIT),
            # whether these numbers are only this person's rows (an admin's slice names no record: every row)
            "own_rows": any(v is not None for v in getattr(allowed, "ids", {}).values()),
            "notes": list(getattr(allowed, "notes", []) or [])}


# ── answers follow terms ───────────────────────────────────────────────────

def _norm(c: dict[str, Any]) -> tuple:
    v = c.get("value")
    if isinstance(v, list):
        v = tuple(sorted(str(x).lower() for x in v))
    elif isinstance(v, str):
        v = v.lower()
    return (c.get("field"), c.get("op"), v)


def follow_terms(cat: Any, q: dict[str, Any]) -> dict[str, Any]:
    """A checked report object with every agreed term whose conditions it copied out put back as the term, and a
    measure that is exactly an agreed number (with no conditions of its own) named as that number. The answer is the
    same today; tomorrow it follows the term. Larger terms are tried first, so "Big open claim" wins over "Open claim"."""
    from services.data_studio import query as Q

    terms = getattr(cat, "terms", None) or {}
    record = cat.record((q.get("from") or {}).get("record") or "")
    if record is None or not terms:
        return q
    q = copy.deepcopy(q)
    plain = [c for c in q.get("where") or [] if not c.get("term")]
    named = [c for c in q.get("where") or [] if c.get("term")]
    candidates = []
    for t in terms.values():
        if t.get("record") != record.key:
            continue
        kind = Q.term_kind(t)
        if kind == "records":
            try:
                conds = [Q._condition(record, x, {}) for x in t.get("where") or []]
            except Q.QueryProblem:
                continue
            candidates.append((len(conds), t["name"], conds))
        elif kind == "number" and not t.get("where"):
            for m in q.get("measures") or []:
                if not m.get("term") and not m.get("as") and m.get("aggregation") == t["measure"].get("aggregation") \
                        and (m.get("field") or None) == (t["measure"].get("field") or None) and m["aggregation"] != "count":
                    m["term"] = t["name"]
    for _n, name, conds in sorted(candidates, key=lambda x: -x[0]):
        want = [_norm(c) for c in conds]
        have = [_norm(c) for c in plain]
        if want and all(w in have for w in want):
            for w in want:
                plain.pop(have.index(w))
                have.remove(w)
            if not any(str(c["term"]).lower() == name.lower() for c in named):
                named.append({"term": name})
    q["where"] = named + plain
    return q


# ── data owners hear about proposals ───────────────────────────────────────

async def tell_data_owners(db: AsyncSession, org_id: uuid.UUID, settings: dict[str, Any], item: StudioItem,
                           who: A.Who, what: str) -> int:
    """An in-app note to each data owner (not the person who proposed it) that a term waits for them."""
    from models.auth import PlatformUser
    from services.data_studio import clock
    from services.notification_service import NotificationService

    emails = await clock.emails_for(db, org_id, [{"principal_kind": "member_role", "principal_id": "owner"},
                                                 {"principal_kind": "member_role", "principal_id": "admin"},
                                                 *(settings.get("data_owners") or [])])
    emails.discard(who.email)
    if not emails:
        return 0
    from sqlalchemy import func
    users = (await db.execute(select(PlatformUser).where(func.lower(PlatformUser.email).in_(sorted(emails))))).scalars().all()
    svc = NotificationService(db)
    for u in users:
        await svc.create(u.id, "studio_term", f"A term waits for you: {item.name}",
                         f"{who.email} {what}. Data Studio changes nothing until a data owner accepts it.",
                         link=f"/org/{org_id}/data-studio/terms?term={item.id}", metadata={"term_id": str(item.id)})
    return len(users)
