"""Data Studio keys and what an outside tool reads with one (plan 2026-12-22-data-studio-bi.md, part 4).

Managing keys — /api/orgs/{org_id}/studio/keys — is for data owners. Reading — /api/studio-feeds/{org_id}/… — takes a
key and nothing else: no sign-in, no cookie. Each read is held to the key's items and to the rows the person it reads
as may see, exactly as Studio shows them that person.
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import json
import uuid
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from pydantic import Field as PField
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio import items as I
from services.data_studio import keys as K
from services.data_studio import query as Q
from services.data_studio import runner as R
from services.features import feature_gate

manage = APIRouter(prefix="/api/orgs/{org_id}/studio/keys", tags=["data-studio-keys"],
                   dependencies=[Depends(feature_gate("data_studio"))])
feeds = APIRouter(prefix="/api/studio-feeds/{org_id}", tags=["data-studio-feeds"])


def _owner(c: Any) -> None:
    if not A.is_data_owner(c.who, c.settings):
        raise HTTPException(status_code=403, detail="Keys for outside tools are made by the organisation's data owners.")


async def _names(db: AsyncSession, ids: list[str]) -> dict[str, str]:
    from models.data_studio import StudioItem
    good = []
    for i in ids:
        try:
            good.append(uuid.UUID(str(i)))
        except ValueError:
            continue
    if not good:
        return {}
    rows = (await db.execute(select(StudioItem).where(StudioItem.id.in_(good)))).scalars().all()
    return {str(r.id): r.name for r in rows if r.deleted_at is None}


@manage.get("")
async def list_keys(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioKey
    c = await _ctx(org_id, user, db)
    _owner(c)
    rows = (await db.execute(select(StudioKey).where(StudioKey.org_id == org_id)
                             .order_by(StudioKey.created_at.desc()))).scalars().all()
    names = await _names(db, [i for k in rows for i in k.items or []])
    return [K.view(k, names) for k in rows]


class KeyIn(BaseModel):
    name: str = PField(min_length=1, max_length=120)
    items: list[str] = PField(min_length=1, max_length=K.MAX_ITEMS)
    #: Whose rows it reads; the person making it when left out.
    acts_as: str | None = None
    #: Days until it stops working; it never does when left out.
    expires_in_days: int | None = PField(default=None, ge=1, le=730)


@manage.post("", status_code=201)
async def make_key(org_id: uuid.UUID, body: KeyIn, user: PlatformUser = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """A key for one tool. The key itself is in this answer only."""
    from models.data_studio import StudioKey
    c = await _ctx(org_id, user, db)
    _owner(c)
    ids = []
    for raw in dict.fromkeys(body.items):
        try:
            item, _ = await I.get(db, org_id, uuid.UUID(str(raw)), c.who)
        except ValueError:
            raise HTTPException(status_code=422, detail="One of those is not a report, board or dataset.") from None
        if item.kind not in K.KINDS:
            raise HTTPException(status_code=422, detail=f"“{item.name}” is a {item.kind}; a key reads reports, boards and datasets.")
        ids.append(str(item.id))
    acts = c.who.user_id
    if body.acts_as and body.acts_as != str(c.who.user_id):
        try:
            acts = uuid.UUID(body.acts_as)
        except ValueError:
            raise HTTPException(status_code=422, detail="Pick a person in the organisation.") from None
        if (await R.reader_for_user(db, org_id, acts)).who is None:
            raise HTTPException(status_code=422, detail="That person is not in the organisation.")
    token = K.new_token()
    key = StudioKey(org_id=org_id, name=body.name.strip(), token_hash=K.digest(token), last4=token[-4:], items=ids,
                    acts_as=acts, created_by=c.who.user_id,
                    expires_at=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=body.expires_in_days))
                    if body.expires_in_days else None)
    db.add(key)
    await db.flush()
    await I.event(db, org_id, None, c.who.email, "key_made", {"name": key.name, "last4": key.last4, "items": len(ids),
                                                              "acts_as": str(acts)})
    await db.commit()
    return {**K.view(key, await _names(db, ids)), "key": token}


@manage.delete("/{key_id}", status_code=204)
async def revoke_key(org_id: uuid.UUID, key_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> Response:
    from models.data_studio import StudioKey
    c = await _ctx(org_id, user, db)
    _owner(c)
    key = await db.get(StudioKey, key_id)
    if key is None or key.org_id != org_id:
        raise HTTPException(status_code=404, detail="No such key.")
    if key.revoked_at is None:
        key.revoked_at = dt.datetime.now(dt.timezone.utc)
        await I.event(db, org_id, None, c.who.email, "key_revoked", {"name": key.name, "last4": key.last4})
        await db.commit()
    return Response(status_code=204)


# ── reading with a key ─────────────────────────────────────────────────────

def _no(status: int, said: str) -> HTTPException:
    headers = {"WWW-Authenticate": 'Basic realm="Data Studio", charset="UTF-8"'} if status == 401 else None
    return HTTPException(status_code=status, detail=said, headers=headers)


async def _key(db: AsyncSession, org_id: uuid.UUID, request: Request) -> tuple[Any, Any]:
    """The key and the person it reads as, or a refusal in words."""
    from models.data_studio import StudioKey
    from services.features import require_enabled

    token = K.token_from(request.headers, request.query_params)
    if not token:
        raise _no(401, "Give a Data Studio key: as the password, as a Bearer token, or in X-Studio-Key.")
    key = (await db.execute(select(StudioKey).where(StudioKey.token_hash == K.digest(token)))).scalar_one_or_none()
    if key is None or key.org_id != org_id:
        raise _no(401, "That is not a Data Studio key of this organisation.")
    why = K.usable(key)
    if why:
        raise _no(401, why)
    try:
        await require_enabled(db, org_id, "data_studio")
    except HTTPException:
        raise _no(403, "Data Studio is turned off for this organisation.") from None
    reader = await R.reader_for_user(db, org_id, key.acts_as)
    if reader.who is None:
        raise _no(401, "The person this key reads as is no longer in the organisation.")
    key.last_used_at = dt.datetime.now(dt.timezone.utc)
    key.uses = (key.uses or 0) + 1
    await db.commit()
    return key, reader


async def _items(db: AsyncSession, org_id: uuid.UUID, key: Any) -> list[Any]:
    from models.data_studio import StudioItem
    ids = [uuid.UUID(i) for i in key.items or []]
    rows = (await db.execute(select(StudioItem).where(StudioItem.id.in_(ids), StudioItem.org_id == org_id,
                                                      StudioItem.deleted_at.is_(None)))).scalars().all() if ids else []
    rows = [await I.live(db, r) for r in rows]          # a staged board as published: what a tool reads is agreed
    return sorted(rows, key=lambda r: (key.items or []).index(str(r.id)))


async def _answer(db: AsyncSession, org_id: uuid.UUID, item: Any, reader: Any, tile: str | None) -> dict[str, Any]:
    """A report's answer, or one tile of a board's, as the reader sees it."""
    result = await R.run_item(db, org_id, item, viewer=reader)
    tiles = [t for t in result.get("tiles") or [] if t.get("kind") != "text"]
    t = tiles[0] if item.kind == "report" else next((x for x in tiles if str(x.get("id")) == str(tile or "")), None)
    if t is None:
        raise _no(404, "Say which tile of the board (tile=…).")
    if t.get("error"):
        raise _no(422, t["error"])
    return {"title": t.get("title"), "columns": t.get("columns") or [], "rows": t.get("rows") or [],
            "fresh": result.get("fresh"), "how": t.get("how")}


async def _records(db: AsyncSession, org_id: uuid.UUID, reader: Any, record_key: str, skip: int, top: int) -> dict[str, Any]:
    ctx = await R.context(db, org_id)
    allowed = await R.slice_for(db, ctx, reader, [{"from": {"record": record_key}}])
    try:
        return await asyncio.to_thread(Q.records, org_id, ctx.cat, record_key, allowed=allowed, skip=skip, top=top)
    except Q.QueryProblem as exc:
        raise _no(422, str(exc)) from exc


class _TooMany(Exception):
    """More rows than may be read whole to filter them."""


async def _every_record(db: AsyncSession, org_id: uuid.UUID, reader: Any, record_key: str) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Every record the person may read (to `K.DOWNLOAD_MAX`), as OData rows."""
    rows: list[dict[str, Any]] = []
    props: list[dict[str, str]] = []
    skip = 0
    while True:
        got = await _records(db, org_id, reader, record_key, skip, 5000)
        props = props or K.record_props(got["fields"])
        for i, r in enumerate(got["rows"]):
            row = {p["name"]: K.value(r.get(p["field"]), p["type"]) for p in props if p.get("field")}
            if any(p["name"] == "Row" for p in props):
                row["Row"] = skip + i + 1
            rows.append(row)
        skip += len(got["rows"])
        if not got["more"]:
            return props, rows
        if skip >= K.DOWNLOAD_MAX:
            raise _TooMany()


def _dataset_records(cat: Any, item: Any) -> list[Any]:
    return [s for s in K.sets_for(cat, [item], {}) if s["kind"] == "records"]


@feeds.get("/items/{item_id}.{fmt}")
async def item_feed(org_id: uuid.UUID, item_id: uuid.UUID, fmt: str, request: Request,
                    db: AsyncSession = Depends(get_db)) -> Response:
    """A report's or board tile's answer (`tile=`), or a dataset's records (`table=` when it has several), as CSV or
    JSON."""
    if fmt not in ("csv", "json"):
        raise _no(404, "Ask for .csv or .json.")
    key, reader = await _key(db, org_id, request)
    if str(item_id) not in (key.items or []):
        raise _no(403, "This key does not read that.")
    item = next((i for i in await _items(db, org_id, key) if i.id == item_id), None)
    if item is None:
        raise _no(404, "That was deleted.")
    qp = request.query_params
    if item.kind in ("report", "board"):
        a = await _answer(db, org_id, item, reader, qp.get("tile"))
        heads = [c.get("label") or c.get("key") for c in a["columns"]]
        rows = a["rows"]
        meta = {"title": a["title"], "fresh": a["fresh"], "how": a["how"]}
    else:
        ctx = await R.context(db, org_id)
        sets = _dataset_records(ctx.cat, item)
        pick = next((s for s in sets if s["record"].split(".", 1)[-1] == qp.get("table")), sets[0] if len(sets) == 1 else None)
        if pick is None:
            raise _no(404, "Say which table (table=…): " + ", ".join(s["record"].split(".", 1)[-1] for s in sets) if sets
                      else "This dataset has not been copied yet.")
        got_rows, skip, fields = [], 0, []
        while len(got_rows) < K.DOWNLOAD_MAX:
            got = await _records(db, org_id, reader, pick["record"], skip, 5000)
            fields = got["fields"]
            got_rows += [[r[f["name"]] for f in fields] for r in got["rows"]]
            if not got["more"]:
                break
            skip += 5000
        heads, rows, meta = [f["label"] for f in fields], got_rows, {"title": pick["title"]}
    if fmt == "json":
        return Response(json.dumps({**meta, "columns": heads, "rows": rows}, default=str), media_type="application/json")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(heads)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'inline; filename="{K.set_name(item.name)}.csv"'})


# ── OData v4 ───────────────────────────────────────────────────────────────

def _odata(body: Any, *, status: int = 200, xml: bool = False) -> Response:
    return Response(body if xml else json.dumps(body, default=str), status_code=status,
                    media_type="application/xml" if xml else "application/json;odata.metadata=minimal",
                    headers={"OData-Version": "4.0"})


async def _sets(db: AsyncSession, org_id: uuid.UUID, key: Any, reader: Any) -> list[dict[str, Any]]:
    items = await _items(db, org_id, key)
    ctx = await R.context(db, org_id)
    reports = {str(i.id): await R.reports_of(db, org_id, i.body or {}) for i in items if i.kind == "board"}
    return K.sets_for(ctx.cat, items, reports)


async def _props(db: AsyncSession, org_id: uuid.UUID, reader: Any, s: dict[str, Any]) -> list[dict[str, str]]:
    if s["kind"] == "records":
        got = await _records(db, org_id, reader, s["record"], 0, 1)
        return K.record_props(got["fields"])
    a = await _answer(db, org_id, s["item"], reader, s.get("tile"))
    return K.answer_props(a["columns"])


def _root(request: Request, org_id: uuid.UUID) -> str:
    return str(request.base_url).rstrip("/") + f"/api/studio-feeds/{org_id}/odata"


@feeds.get("/odata")
@feeds.get("/odata/")
async def odata_service(org_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    key, reader = await _key(db, org_id, request)
    root = _root(request, org_id)
    return _odata({"@odata.context": f"{root}/$metadata",
                   "value": [{"name": s["name"], "kind": "EntitySet", "url": s["name"], "title": s["title"]}
                             for s in await _sets(db, org_id, key, reader)]})


@feeds.get("/odata/$metadata")
async def odata_metadata(org_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    key, reader = await _key(db, org_id, request)
    sets, props = [], {}
    for s in await _sets(db, org_id, key, reader):
        try:
            props[s["name"]] = await _props(db, org_id, reader, s)
            sets.append(s)
        except HTTPException:
            continue            # a tile that can't be answered now is left out rather than breaking the whole feed
    return _odata(K.metadata(sets, props), xml=True)


@feeds.get("/odata/{set_name}")
async def odata_set(org_id: uuid.UUID, set_name: str, request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    key, reader = await _key(db, org_id, request)
    qp = request.query_params
    refused = K.refused_options(qp)
    if refused:
        return _odata({"error": {"code": "NotImplemented", "message":
                       f"Data Studio does not answer {', '.join(refused)}. Filter and sort in the tool, or make the "
                       "report in Data Studio do it — then every tool reads the same agreed numbers."}}, status=501)
    s = next((x for x in await _sets(db, org_id, key, reader) if x["name"] == set_name), None)
    if s is None:
        return _odata({"error": {"code": "NotFound", "message": f"This key reads no set called {set_name}."}}, status=404)
    try:
        skip = max(0, int(qp.get("$skip") or 0))
        top = int(qp["$top"]) if qp.get("$top") else None
    except ValueError:
        return _odata({"error": {"code": "BadRequest", "message": "$top and $skip are whole numbers."}}, status=400)
    root = _root(request, org_id)
    select_ = [x.strip() for x in (qp.get("$select") or "").split(",") if x.strip()]
    nxt = None
    sifted = bool(qp.get("$filter") or qp.get("$orderby"))
    if sifted:
        # Excel's and Power Query's own filters, folded into the request (plan 2026-12-23 part E): read every row the
        # person may see, keep and sort them here, then page. Never written into SQL.
        try:
            if s["kind"] == "records":
                props, rows = await _every_record(db, org_id, reader, s["record"])
            else:
                a = await _answer(db, org_id, s["item"], reader, s.get("tile"))
                props = K.answer_props(a["columns"])
                rows = [{"Row": n + 1, **{p["name"]: K.value(v, p["type"]) for p, v in zip(props[1:], r)}}
                        for n, r in enumerate(a["rows"])]
            names = {p["name"] for p in props}
            if qp.get("$filter"):
                tree = K.parse_filter(qp["$filter"], names)
                rows = [r for r in rows if K.matches(tree, r)]
            if qp.get("$orderby"):
                rows = K.ordered(rows, K.parse_orderby(qp["$orderby"], names))
        except K.ODataProblem as exc:
            return _odata({"error": {"code": "NotImplemented" if "does not answer" in str(exc) else "BadRequest",
                                     "message": str(exc)}}, status=501 if "does not answer" in str(exc) else 400)
        except _TooMany:
            return _odata({"error": {"code": "NotImplemented", "message":
                           f"{set_name} has more than {K.DOWNLOAD_MAX:,} rows, too many to filter here. Filter it in a "
                           "Data Studio report, and read that report instead."}}, status=501)
        page = rows[skip:] if top is None else rows[skip:skip + top]
        if top is None and len(page) > K.PAGE:
            page = page[:K.PAGE]
            keep = "&".join(f"{k}={quote(qp[k])}" for k in ("$filter", "$orderby", "$select") if qp.get(k))
            nxt = f"{root}/{set_name}?$skip={skip + K.PAGE}" + (f"&{keep}" if keep else "")
        rows = page
    elif s["kind"] == "records":
        page = min(top, K.PAGE) if top is not None else K.PAGE
        got = await _records(db, org_id, reader, s["record"], skip, page)
        props = K.record_props(got["fields"])
        rows = []
        for i, r in enumerate(got["rows"]):
            row = {p["name"]: K.value(r.get(p["field"]), p["type"]) for p in props if p.get("field")}
            if any(p["name"] == "Row" for p in props):
                row["Row"] = skip + i + 1
            rows.append(row)
        left = None if top is None else top - len(rows)
        if got["more"] and (left is None or left > 0):
            nxt = f"{root}/{set_name}?$skip={skip + len(rows)}" + (f"&$top={left}" if left is not None else "") + \
                  (f"&$select={qp.get('$select')}" if select_ else "")
    else:
        a = await _answer(db, org_id, s["item"], reader, s.get("tile"))
        props = K.answer_props(a["columns"])
        rows = [{"Row": n + 1, **{p["name"]: K.value(v, p["type"]) for p, v in zip(props[1:], r)}}
                for n, r in enumerate(a["rows"])]
        rows = rows[skip:] if top is None else rows[skip:skip + top]
    if select_:
        names = {p["name"] for p in props}
        unknown = [x for x in select_ if x not in names]
        if unknown:
            return _odata({"error": {"code": "BadRequest", "message": f"{set_name} has no {', '.join(unknown)}."}}, status=400)
        keep = set(select_) | {p["name"] for p in props if p.get("key")}
        rows = [{k: v for k, v in r.items() if k in keep} for r in rows]
    out: dict[str, Any] = {"@odata.context": f"{root}/$metadata#{set_name}", "value": rows}
    if nxt:
        out["@odata.nextLink"] = nxt
    return _odata(out)
