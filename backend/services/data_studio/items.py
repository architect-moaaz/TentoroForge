"""Reports, boards, folders and terms: saved, versioned, shared (spec §3.4–3.5, §4, §12).

One row kind for all of them (`studio_items`): a kind, a name, a folder, an
owner and a JSON body. Every save keeps the version before it, so any item can
be put back. Changing a Trusted item drops the mark until a data owner gives it
again. Every view, save, share and export is an event in the organisation's
Studio trail.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.data_studio import StudioEvent, StudioItem, StudioItemVersion, StudioShare
from services.data_studio import access as A

TILE_KINDS = ("report", "text")
ROW_MODES = ("own", "same")
# plan 2026-12-22-data-studio-beyond.md part E: pages, free layout, a look, phone, saved views
LAYOUTS = ("flow", "free")
THEMES = ("studio", "ocean", "forest", "sunset", "berry", "mono", "contrast")
DENSITIES = ("comfortable", "compact")
GRID = 12               # a free layout's columns
MAX_PAGES, MAX_VIEWS = 12, 20


def _int(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


def _pos(p: Any) -> dict[str, int] | None:
    """A tile's place on a free layout: column, row, width and height in grid cells."""
    if not isinstance(p, dict):
        return None
    w = _int(p.get("w"), 1, GRID, 4)
    return {"x": _int(p.get("x"), 0, GRID - w, 0), "y": _int(p.get("y"), 0, 400, 0), "w": w, "h": _int(p.get("h"), 1, 12, 3)}


def _clean_filters(raw: Any, limit: int = 8) -> list[dict[str, Any]]:
    out = []
    for f in raw or []:
        if isinstance(f, dict) and f.get("label"):
            op = f.get("op") if f.get("op") in ("is", "in", "between", "gte", "lte", "contains") else None
            out.append({"label": str(f["label"])[:80], "value": f.get("value"), **({"op": op} if op else {})})
    return out[:limit]


def _clean_board(body: dict[str, Any]) -> dict[str, Any]:
    pages = []
    for i, pg in enumerate(body.get("pages") or []):
        if isinstance(pg, dict) and len(pages) < MAX_PAGES:
            pid = str(pg.get("id") or f"p{i + 1}")[:40]
            if pid not in {x["id"] for x in pages}:
                pages.append({"id": pid, "name": str(pg.get("name") or f"Page {len(pages) + 1}")[:60]})
    page_ids = [p["id"] for p in pages]
    tiles = []
    for i, t in enumerate(body.get("tiles") or []):
        if not isinstance(t, dict) or t.get("kind", "report") not in TILE_KINDS:
            continue
        extra: dict[str, Any] = {}
        if page_ids:
            extra["page"] = str(t.get("page")) if str(t.get("page")) in page_ids else page_ids[0]
        if _pos(t.get("pos")):
            extra["pos"] = _pos(t.get("pos"))
        if t.get("phone") is False:
            extra["phone"] = False
        tiles.append({**extra,
            "id": str(t.get("id") or f"t{i + 1}")[:40],
            "kind": t.get("kind", "report"),
            "report_id": str(t["report_id"]) if t.get("report_id") else None,
            "query": t.get("query") if isinstance(t.get("query"), dict) else None,
            "title": str(t.get("title") or "")[:160],
            "text": str(t.get("text") or "")[:4000],
            "w": max(1, min(int(t.get("w") or 2), 4)),
            "h": max(1, min(int(t.get("h") or 1), 3)),
        })
    filters = _clean_filters(body.get("filters"))
    views = []
    for i, v in enumerate(body.get("views") or []):
        if isinstance(v, dict) and str(v.get("name") or "").strip() and len(views) < MAX_VIEWS:
            views.append({"id": str(v.get("id") or f"v{i + 1}")[:40], "name": str(v["name"]).strip()[:60],
                          "filters": _clean_filters(v.get("filters"), 12),
                          "period": v.get("period") if isinstance(v.get("period"), str) else None,
                          "page": str(v.get("page")) if str(v.get("page")) in page_ids else None})
    from services.data_studio.query import WINDOWS
    period = body.get("period") if body.get("period") is None or (body.get("period") in WINDOWS and body.get("period") != "yesterday") else None
    out = {"tiles": tiles[:40], "filters": filters[:8], "period": period,
           "rows": body.get("rows") if body.get("rows") in ROW_MODES else "own",
           "description": str(body.get("description") or "")[:500]}
    for k, allowed in (("layout", LAYOUTS), ("theme", THEMES), ("density", DENSITIES)):
        if body.get(k) in allowed and body.get(k) != allowed[0]:
            out[k] = body[k]
    if pages:
        out["pages"] = pages
    if views:
        out["views"] = views
    params, switches = _clean_params(body.get("params")), _clean_switches(body.get("switches"))
    if params:
        out["params"] = params
    if switches:
        out["switches"] = switches
    return out


MAX_PARAMS = 6
MAX_SWITCHES = 4
MAX_OPTIONS = 8


def _num(v: Any, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f or abs(f) == float("inf") else f


def _clean_params(raw: Any) -> list[dict[str, Any]]:
    """A board's what-if values (plan 2026-12-23 part F): a name a formula uses as [Name], a range and a start."""
    from services.data_studio.query import _PARAM_NAME
    out: list[dict[str, Any]] = []
    for i, p in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(p, dict) or len(out) >= MAX_PARAMS:
            continue
        name = str(p.get("name") or "").strip()
        if not _PARAM_NAME.match(name) or any(x["name"].lower() == name.lower() for x in out):
            continue
        lo, hi = _num(p.get("min"), 0.0), _num(p.get("max"), 100.0)
        if hi <= lo:
            lo, hi = min(lo, hi), max(lo, hi) + (1.0 if lo == hi else 0.0)
        step = _num(p.get("step"), (hi - lo) / 100)
        step = step if 0 < step <= hi - lo else (hi - lo) / 100
        out.append({"id": str(p.get("id") or f"p{i + 1}")[:40], "name": name, "min": lo, "max": hi, "step": step,
                    "value": max(lo, min(hi, _num(p.get("value"), lo)))})
    return out


def _clean_switches(raw: Any) -> list[dict[str, Any]]:
    """A board's switches: which field (a grouping) or which number (a value) the board's tiles of one kind of
    record use, picked by the viewer from a short list."""
    out: list[dict[str, Any]] = []
    for i, s in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(s, dict) or len(out) >= MAX_SWITCHES or s.get("slot") not in ("value", "grouping"):
            continue
        opts = []
        for o in s.get("options") or []:
            if isinstance(o, dict) and len(opts) < MAX_OPTIONS and (o.get("field") or s["slot"] == "value"):
                agg = o.get("aggregation") if o.get("aggregation") in ("count", "sum", "avg", "median", "min", "max", "distinct") else None
                opts.append({"label": str(o.get("label") or o.get("field") or "Records")[:60],
                             "field": str(o["field"])[:120] if o.get("field") else None, **({"aggregation": agg} if agg else {})})
        if len(opts) < 2:
            continue
        v = int(_num(s.get("value"), 0))
        out.append({"id": str(s.get("id") or f"s{i + 1}")[:40], "name": str(s.get("name") or "Show")[:60],
                    "record": str(s.get("record") or "")[:120], "slot": s["slot"], "options": opts,
                    "value": v if 0 <= v < len(opts) else 0})
    return out


def clean(kind: str, body: dict[str, Any] | None, cat: Any = None) -> dict[str, Any]:
    """The body as stored, or HTTP 422 saying what is wrong with it."""
    from services.data_studio import query as Q

    body = body if isinstance(body, dict) else {}
    if kind == "report":
        if cat is None:
            return {"query": body.get("query") or {}, "note": str(body.get("note") or "")[:500]}
        try:
            return {"query": Q.check(cat, body.get("query") or {}).q, "note": str(body.get("note") or "")[:500]}
        except Q.QueryProblem as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if kind == "board":
        return _clean_board(body)
    if kind == "term":
        return clean_term(body, cat)
    if kind == "folder":
        return {}
    if kind == "combined":
        from services.data_studio import combined
        try:
            return combined.clean(body, cat)
        except combined.Problem as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return body


def clean_term(body: dict[str, Any], cat: Any = None) -> dict[str, Any]:
    """A term's definition as stored: which records (conditions), a number (a way to add up, with its own conditions),
    a rate (one agreed number over another, on the same record), or only words. Never built from another term,
    except a rate from two numbers. Its review state (status, proposal) is the routes' to set, never the body's."""
    from services.data_studio import query as Q

    body = body if isinstance(body, dict) else {}
    out = {"definition": str(body.get("definition") or "")[:1000], "record": str(body.get("record") or ""),
           "where": body.get("where") if isinstance(body.get("where"), list) else [],
           "measure": body.get("measure") if isinstance(body.get("measure"), dict) else None,
           "rate": body.get("rate") if isinstance(body.get("rate"), dict) else None}
    if any(isinstance(w, dict) and w.get("term") for w in out["where"]) or (out["measure"] or {}).get("term"):
        raise HTTPException(status_code=422, detail="A term cannot be built from another term.")
    if out["rate"]:
        top, bottom = (str(out["rate"].get(k) or "").strip() for k in ("top", "bottom"))
        if not top or not bottom:
            raise HTTPException(status_code=422, detail="A rate says which agreed number goes on top and which below.")
        if out["measure"] or out["where"]:
            raise HTTPException(status_code=422, detail="A rate is one number over another; put any conditions in those numbers.")
        out["rate"] = {"top": top[:255], "bottom": bottom[:255]}
    if out["measure"]:
        out["measure"] = {"aggregation": str(out["measure"].get("aggregation") or ""), "field": out["measure"].get("field")}
    if (out["where"] or out["measure"] or out["rate"]) and not out["record"]:
        raise HTTPException(status_code=422, detail="Say which kind of record this term is about.")
    if cat is not None and out["record"]:
        try:
            if out["rate"]:
                for side in ("top", "bottom"):
                    t = (getattr(cat, "terms", None) or {}).get(out["rate"][side].lower())
                    if t is None or Q.term_kind(t) != "number":
                        raise Q.QueryProblem(f"“{out['rate'][side]}” is not an agreed number, so a rate can’t divide by it.")
                    if t.get("record") != out["record"]:
                        raise Q.QueryProblem(f"“{t['name']}” is about another kind of record; both numbers of a rate are about the same one.")
            Q.check(cat, {"from": {"record": out["record"]}, "where": out["where"],
                          "measures": [out["measure"]] if out["measure"] else None})
        except Q.QueryProblem as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not out["definition"].strip() and not (out["where"] or out["measure"] or out["rate"]):
        raise HTTPException(status_code=422, detail="Say what the term means — in words, as a rule, or both.")
    return out


#: What Data Studio does that the organisation's admins should find in the platform's own audit trail, beside
#: everything else they audit: who can see what changes, data leaves, a connection is made, or an app's records are
#: written. (Opening and saving are in the item's own activity, not here: they are too many to be a trail.)
AUDITED = frozenset({"shared", "trusted", "untrusted", "settings", "store_moved", "link_made", "link_revoked", "link_opened",
                     "exported", "scheduled", "deleted", "rows_added", "cell_changed", "feed_promoted", "feed_undone",
                     "app_prepared", "rows_mode", "access_asked", "access_approved", "access_declined", "match_answered", "match_removed",
                     "term_proposed", "term_agreed", "term_turned_down",
                     "app_chart_changed", "app_chart_placed", "alert_made", "alert_firing", "alert_ok",
                     "schedule_changed", "schedule_removed", "schedule_stopped", "key_made", "key_revoked", "embed_made", "embed_off",
                     "access_asked", "access_approved", "access_declined", "match_answered", "match_removed",
                     # board stages (plan 2026-12-23 part H)
                     "stages_on", "stages_off", "published", "rolled_back"})
AUDITED_KINDS = ("source", "feed", "term", "board", "report")       # "created" is audited for these only (folders are noise)


def _audit_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Only simple values (text, numbers, yes/no, short lists of them): never a settings object or a row."""
    ok = (str, int, float, bool, type(None))
    out: dict[str, Any] = {}
    for k, v in (detail or {}).items():
        if isinstance(v, ok):
            out[str(k)] = v[:300] if isinstance(v, str) else v
        elif isinstance(v, (list, tuple)) and all(isinstance(x, ok) for x in v):
            out[str(k)] = [x[:100] if isinstance(x, str) else x for x in list(v)[:20]]
    return out


async def event(db: AsyncSession, org_id: uuid.UUID, item_id: uuid.UUID | None, actor: str, action: str,
                detail: dict[str, Any] | None = None) -> None:
    db.add(StudioEvent(org_id=org_id, item_id=item_id, actor=actor, action=action, detail=detail or {}))
    if action in AUDITED or (action == "created" and (detail or {}).get("kind") in AUDITED_KINDS):
        await _audit(db, org_id, item_id, actor, action, detail or {})


async def _audit(db: AsyncSession, org_id: uuid.UUID, item_id: uuid.UUID | None, actor: str, action: str,
                 detail: dict[str, Any]) -> None:
    """Mirror one event into the platform audit trail. Best effort: a trail that cannot be written is logged and the
    person's action still goes through (the item's own activity has it either way)."""
    import logging

    try:
        from models.auth import PlatformUser
        from services.audit_service import audit_log

        user_id = None
        if "@" in (actor or ""):
            user_id = (await db.execute(select(PlatformUser.id).where(func.lower(PlatformUser.email) == actor.strip().lower()))).scalar_one_or_none()
        async with db.begin_nested():       # a savepoint: a failed write here rolls back only itself, never the person's work
            await audit_log(db, user_id, f"studio.{action}", "studio_item" if item_id else "studio",
                            str(item_id) if item_id else None, {"by": actor, **_audit_detail(detail)}, org_id=org_id)
    except Exception:  # noqa: BLE001 — never let the trail stop the work
        logging.getLogger(__name__).exception("[studio] could not write %s to the audit trail", action)


async def get(db: AsyncSession, org_id: uuid.UUID, item_id: uuid.UUID, who: A.Who, need: str = "viewer",
              kind: str | None = None) -> tuple[StudioItem, str]:
    item = await db.get(StudioItem, item_id)
    if item is None or item.org_id != org_id or item.deleted_at is not None or (kind and item.kind != kind):
        raise HTTPException(status_code=404, detail="That is not here, or it was deleted.")
    have = await A.level(db, item, who)
    if have is None:
        raise HTTPException(status_code=403, detail="You don’t have access to this. Ask its owner to share it.")
    if not A.at_least(have, need):
        raise HTTPException(status_code=403, detail=f"You can {'view' if have == 'viewer' else 'edit'} this, "
                                                     f"but not {'change' if need == 'editor' else 'manage'} it.")
    return item, have


async def listing(db: AsyncSession, org_id: uuid.UUID, who: A.Who, kind: str | None = None) -> list[dict[str, Any]]:
    q = select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.deleted_at.is_(None))
    if kind:
        q = q.where(StudioItem.kind == kind)
    out = []
    for item in (await db.execute(q.order_by(StudioItem.updated_at.desc()))).scalars().all():
        have = await A.level(db, item, who)
        if have:
            out.append(summary(item, have))
    return out


def summary(item: StudioItem, have: str) -> dict[str, Any]:
    return {"id": str(item.id), "kind": item.kind, "name": item.name, "folder_id": str(item.folder_id) if item.folder_id else None,
            "owner_id": str(item.owner_id), "trusted": item.trusted, "version": item.version, "level": have,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            "created_at": item.created_at.isoformat() if item.created_at else None, "glance": glance(item)}


def glance(item: StudioItem) -> dict[str, Any]:
    """What a list card draws without opening the item: a report's chart kind and
    record, a board's tile layout, a feed's route, a source's kind and tables.
    Shapes only — never a value from the data."""
    body = item.body or {}
    try:
        if item.kind == "report":
            q = body.get("query") or {}
            dims = q.get("dimensions") or []
            shown = q.get("show") if q.get("show") not in (None, "", "auto") else None
            chart = shown or ("line" if dims and dims[0].get("bucket") else "bar" if dims else "number")
            return {"chart": chart, "record": (q.get("from") or {}).get("record")}
        if item.kind == "board":
            return {"tiles": [[int(t.get("w") or 2), int(t.get("h") or 1), t.get("kind") or "report"]
                              for t in (body.get("tiles") or [])[:16]]}
        if item.kind == "feed":
            to = body.get("to") or {}
            return {"from": (body.get("from") or {}).get("record"),
                    "to": to.get("name") if to.get("kind") == "dataset" else to.get("record"),
                    "to_kind": to.get("kind"), "side": to.get("side"), "paused": bool(body.get("paused"))}
        if item.kind == "term":
            # a term's words and what it is about: text its author wrote, never a value from the data
            from services.data_studio import query as Q
            return {"record": body.get("record") or None, "means": str(body.get("definition") or "")[:240],
                    "number": bool(body.get("measure")), "term_kind": Q.term_kind(body),
                    "status": body.get("status") or "agreed", "proposal": bool(body.get("proposal"))}
        if item.kind == "source":
            tables = body.get("tables") or []
            return {"source_kind": body.get("kind"), "tables": sum(1 for t in tables if t.get("use", True))}
    except (AttributeError, TypeError, ValueError):
        return {}
    return {}


def full(item: StudioItem, have: str) -> dict[str, Any]:
    return {**summary(item, have), "body": item.body or {}}


async def _term_name_is_free(db: AsyncSession, org_id: uuid.UUID, name: str, besides: uuid.UUID | None = None) -> None:
    """A term is found by its name, so an organisation has one meaning per name (any capitals): two
    "Active customer" terms would make a report quietly pick one, which is exactly what a term prevents."""
    q = select(StudioItem.id).where(StudioItem.org_id == org_id, StudioItem.kind == "term", StudioItem.deleted_at.is_(None),
                                    func.lower(func.trim(StudioItem.name)) == name.strip().lower())
    if besides:
        q = q.where(StudioItem.id != besides)
    if (await db.execute(q.limit(1))).first():
        raise HTTPException(status_code=409, detail=f"There is already a term called “{name.strip()}”. Change that one, or pick another name.")


async def create(db: AsyncSession, org_id: uuid.UUID, who: A.Who, kind: str, name: str, body: dict[str, Any],
                 folder_id: uuid.UUID | None = None) -> StudioItem:
    if kind == "term":
        await _term_name_is_free(db, org_id, name or "Untitled")
    if folder_id:
        await get(db, org_id, folder_id, who, "editor", kind="folder")
    item = StudioItem(id=uuid.uuid4(), org_id=org_id, kind=kind, name=(name or "Untitled")[:255],
                      folder_id=folder_id, owner_id=who.user_id, body=body, version=1)
    db.add(item)
    await db.flush()
    db.add(StudioItemVersion(item_id=item.id, version=1, name=item.name, body=body, saved_by=who.user_id))
    await event(db, org_id, item.id, who.email, "created", {"kind": kind})
    return item


async def save(db: AsyncSession, item: StudioItem, who: A.Who, *, name: str | None = None,
               body: dict[str, Any] | None = None, folder_id: Any = ...) -> StudioItem:
    changed = False
    if name is not None and name.strip() and name.strip() != item.name:
        if item.kind == "term":
            await _term_name_is_free(db, item.org_id, name, besides=item.id)
        item.name, changed = name.strip()[:255], True
        item.trusted = False              # a Trusted item renamed is a different thing to the person who trusted it
    if body is not None and (item.body or {}).get("stage") and "stage" not in body:
        body = {**body, "stage": item.body["stage"]}   # a board's stage is kept by publishing, never by an edit
    if body is not None and body != (item.body or {}):
        item.body, changed = body, True
        if item.trusted:
            item.trusted = False          # a changed Trusted item waits to be trusted again (spec §4.1)
    if folder_id is not ... and folder_id != item.folder_id:
        item.folder_id, changed = folder_id, True
        item.trusted = False              # moved into another folder, it is shared differently
    if changed:
        item.version = (item.version or 1) + 1
        item.updated_at = dt.datetime.now(dt.timezone.utc)
        db.add(StudioItemVersion(item_id=item.id, version=item.version, name=item.name, body=item.body or {},
                                 saved_by=who.user_id))
        await event(db, item.org_id, item.id, who.email, "saved", {"version": item.version})
    return item


async def versions(db: AsyncSession, item: StudioItem) -> list[dict[str, Any]]:
    rows = (await db.execute(select(StudioItemVersion).where(StudioItemVersion.item_id == item.id)
                             .order_by(StudioItemVersion.version.desc()).limit(50))).scalars().all()
    return [{"version": v.version, "name": v.name, "saved_at": v.saved_at.isoformat() if v.saved_at else None,
             "saved_by": str(v.saved_by) if v.saved_by else None} for v in rows]


async def restore(db: AsyncSession, item: StudioItem, who: A.Who, version: int) -> StudioItem:
    v = (await db.execute(select(StudioItemVersion).where(StudioItemVersion.item_id == item.id,
                                                         StudioItemVersion.version == version))).scalar_one_or_none()
    if v is None:
        raise HTTPException(status_code=404, detail="There is no such version.")
    return await save(db, item, who, name=v.name, body={k: x for k, x in (v.body or {}).items() if k != "stage"})


# ── board stages (plan 2026-12-23 part H) ───────────────────────────────────
# A board with stages keeps two things: the draft its editors change (the item's body, every save a version) and the
# version its viewers see (`body.stage.published`). Links, embeds, keys and schedules read what is published.
# Publishing a version, or going back to an earlier one, is audited; neither makes a new version.

def staged(item: Any) -> dict[str, Any] | None:
    return (item.body or {}).get("stage") if getattr(item, "kind", None) == "board" else None


async def live(db: AsyncSession, item: StudioItem) -> Any:
    """The item as its viewers see it: a staged board as its published version (a copy; the item is untouched)."""
    st = staged(item)
    if not st or not st.get("published"):
        return item
    v = (await db.execute(select(StudioItemVersion).where(StudioItemVersion.item_id == item.id,
                                                         StudioItemVersion.version == int(st["published"])))).scalar_one_or_none()
    if v is None:
        return item
    import types
    copy_ = types.SimpleNamespace(**{c.key: getattr(item, c.key) for c in StudioItem.__table__.columns})
    copy_.body = {k: x for k, x in (v.body or {}).items() if k != "stage"}
    copy_.name, copy_.version = v.name, v.version
    return copy_


async def set_stage(db: AsyncSession, item: StudioItem, who: A.Who, *, on: bool | None = None,
                    publish: int | None = None) -> StudioItem:
    """Turn stages on (what viewers see now is published) or off (viewers see every save), or publish a version."""
    from sqlalchemy.orm.attributes import flag_modified

    body = dict(item.body or {})
    st = dict(body.get("stage") or {})
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    if on is False:
        body.pop("stage", None)
        await event(db, item.org_id, item.id, who.email, "stages_off", {"version": item.version})
    else:
        if on and not st:
            st = {"published": item.version, "at": now, "by": who.email}
            await event(db, item.org_id, item.id, who.email, "stages_on", {"version": item.version})
        if publish is not None:
            if not st:
                raise HTTPException(status_code=422, detail="Turn on drafts first: this board shows every save as it is made.")
            have = (await db.execute(select(StudioItemVersion.version).where(StudioItemVersion.item_id == item.id,
                                                                            StudioItemVersion.version == publish))).first()
            if not have:
                raise HTTPException(status_code=404, detail="There is no such version.")
            back = publish < int(st.get("published") or 0)
            st = {"published": publish, "at": now, "by": who.email}
            await event(db, item.org_id, item.id, who.email, "rolled_back" if back else "published", {"version": publish})
        body["stage"] = st
    item.body = body
    flag_modified(item, "body")
    return item


async def remove(db: AsyncSession, item: StudioItem, who: A.Who) -> None:
    item.deleted_at = dt.datetime.now(dt.timezone.utc)
    await event(db, item.org_id, item.id, who.email, "deleted", {})


# ── sharing ────────────────────────────────────────────────────────────────

async def shares(db: AsyncSession, item: StudioItem) -> list[dict[str, Any]]:
    rows = (await db.execute(select(StudioShare).where(StudioShare.item_id == item.id))).scalars().all()
    return [{"principal_kind": s.principal_kind, "principal_id": s.principal_id, "level": s.level} for s in rows]


async def set_shares(db: AsyncSession, item: StudioItem, who: A.Who, have: str, wanted: list[dict[str, Any]]) -> None:
    """Replace the share list. An editor shares at their own level or below; only the owner gives editor."""
    from sqlalchemy import delete

    clean_list = []
    for s in wanted or []:
        kind, pid, lvl = str(s.get("principal_kind")), str(s.get("principal_id") or ""), str(s.get("level") or "viewer")
        if kind not in A.PRINCIPALS or not pid or lvl not in ("editor", "viewer"):
            raise HTTPException(status_code=422, detail="Each share names a person, a role, a team or a level, and viewer or editor.")
        if A.LEVELS[lvl] > A.LEVELS[have] or (lvl == "editor" and have != "owner"):
            raise HTTPException(status_code=403, detail="You can share only at your own level or below.")
        clean_list.append((kind, pid[:64], lvl))
    await db.execute(delete(StudioShare).where(StudioShare.item_id == item.id))
    for kind, pid, lvl in dict.fromkeys(clean_list):
        db.add(StudioShare(item_id=item.id, principal_kind=kind, principal_id=pid, level=lvl))
    await event(db, item.org_id, item.id, who.email, "shared", {"count": len(clean_list)})


# ── how much an item is used ───────────────────────────────────────────────

#: What counts as someone opening an item: in Studio, or through one of its links.
OPENED = ("viewed", "link_opened")


async def usage(db: AsyncSession, item: StudioItem) -> dict[str, Any]:
    """Opens in the last 30 and 90 days, how many different people (a link counts as one), and the last open."""
    now = dt.datetime.now(dt.timezone.utc)
    out: dict[str, Any] = {}
    for days in (30, 90):
        since = now - dt.timedelta(days=days)
        row = (await db.execute(select(func.count(StudioEvent.id), func.count(func.distinct(StudioEvent.actor)))
                                .where(StudioEvent.item_id == item.id, StudioEvent.action.in_(OPENED),
                                       StudioEvent.at >= since))).one()
        out[f"opens_{days}d"], out[f"people_{days}d"] = int(row[0] or 0), int(row[1] or 0)
    last = (await db.execute(select(func.max(StudioEvent.at)).where(StudioEvent.item_id == item.id,
                                                                   StudioEvent.action.in_(OPENED)))).scalar_one_or_none()
    out["last_opened"] = last.isoformat() if last else None
    return out
