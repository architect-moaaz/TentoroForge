"""Data Studio — outside sources and where the organisation's data is kept
(docs/plans/2026-12-09-data-studio.md §7.1, §8).

Connecting a source is for the people the organisation allows (its owners and
admins unless it says everyone). Secrets are sealed on save and never sent
back to a page: a form shows that a password is set, not the password.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field as PField
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMemberRole
from routers.data_studio import _ctx
from services.data_studio import access as A
from services.data_studio.aiguard import ai_thread
from services.data_studio import datasets as D
from services.data_studio import items as I
from services.data_studio import sealed, sources as SRC
from services.data_studio import store
from services.features import feature_gate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orgs/{org_id}/studio", tags=["data-studio"],
                   dependencies=[Depends(feature_gate("data_studio"))])

MAX_UPLOAD = 200 * 1024 * 1024


async def _connector(org_id: uuid.UUID, user: PlatformUser, db: AsyncSession):
    c = await _ctx(org_id, user, db)
    if not A.allowed_to(c.who, c.settings, "connectors"):
        raise HTTPException(status_code=403, detail="Your organisation lets only its owners and admins connect sources.")
    return c


def _cfg(kind: str, settings: dict[str, Any], secrets: dict[str, Any], item: Any = None) -> dict[str, Any]:
    """The form as filled, with a secret left blank taken from what is kept sealed."""
    held = sealed.unseal(item.sealed) if item is not None else {}
    shown, hidden = SRC.split(kind, {**(settings or {}), **(secrets or {})})
    return {**shown, **(held or {}), **hidden}


@router.get("/sources/kinds")
async def kinds(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    await _ctx(org_id, user, db)
    return {"kinds": SRC.catalogue_of_kinds(), "addresses": SRC.egress_addresses()}


class FillIn(BaseModel):
    kind: str
    text: str = PField(min_length=1, max_length=8000)


@router.post("/sources/fill")
async def fill(org_id: uuid.UUID, body: FillIn, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"Paste what IT gave you": the form filled from it, and what is still missing."""
    from services import credits
    from services.build_usage import acting, usage_scope

    await _connector(org_id, user, db)
    await credits.gate(db, org_id=org_id, user_email=user.email, estimate=0.03, turn=True)
    try:
        SRC.adapter(body.kind)
    except SRC.SourceProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_source", project=f"studio-{org_id}", phase="change", kind="generation"):
        return await ai_thread(SRC.fill_from_text, body.kind, body.text)


class ConnIn(BaseModel):
    kind: str
    settings: dict[str, Any] = PField(default_factory=dict)
    secrets: dict[str, Any] = PField(default_factory=dict)
    source_id: uuid.UUID | None = None


async def _held(db: AsyncSession, org_id: uuid.UUID, c: Any, source_id: uuid.UUID | None) -> Any:
    if not source_id:
        return None
    item, _ = await I.get(db, org_id, source_id, c.who, "editor", kind="source")
    return item


@router.post("/sources/test")
async def test_connection(org_id: uuid.UUID, body: ConnIn, user: PlatformUser = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _connector(org_id, user, db)
    item = await _held(db, org_id, c, body.source_id)
    try:
        await asyncio.to_thread(SRC.adapter(body.kind).test, _cfg(body.kind, body.settings, body.secrets, item))
    except SRC.SourceProblem as exc:
        return {"ok": False, "message": str(exc), "addresses": SRC.egress_addresses()}
    return {"ok": True, "message": "Connected."}


@router.post("/sources/look")
async def look(org_id: uuid.UUID, body: ConnIn, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """What is there — described in words, each with a suggestion: read live or bring in a copy."""
    from services.build_usage import acting, usage_scope

    c = await _connector(org_id, user, db)
    item = await _held(db, org_id, c, body.source_id)
    a = SRC.adapter(body.kind)
    try:
        tables = await asyncio.to_thread(a.look, _cfg(body.kind, body.settings, body.secrets, item))
    except SRC.SourceProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with acting(user=user.email, org=str(org_id)), \
            usage_scope(agent="data_studio_source", project=f"studio-{org_id}", phase="change", kind="generation"):
        words = await ai_thread(SRC.describe_tables, tables)
    out = []
    for t in tables:
        mode, why = SRC.suggest_mode(t, body.kind)
        out.append({"name": t.name, "slug": SRC.slug(t.name), "rows": t.rows, "size": t.size, "columns": t.columns,
                    "description": words.get(t.name, ""), "mode": mode if (mode != "live" or a.live) else "copy",
                    "why": why, "live_ok": bool(a.live and t.live_ok)})
    return {"tables": out}


class TableIn(BaseModel):
    name: str
    use: bool = True
    mode: str = "copy"
    description: str = ""
    label: str | None = None
    fields: list[dict[str, Any]] | None = None
    columns: list[dict[str, Any]] = PField(default_factory=list)


class SourceIn(BaseModel):
    name: str = PField(min_length=1, max_length=255)
    kind: str
    settings: dict[str, Any] = PField(default_factory=dict)
    secrets: dict[str, Any] = PField(default_factory=dict)
    tables: list[TableIn] = PField(default_factory=list)


def _fields_from_columns(cols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from services.data_studio.catalogue import words
    kind = lambda t: ("number" if any(x in t.lower() for x in ("int", "num", "dec", "float", "double", "real", "money"))  # noqa: E731
                      else "date" if t.lower() == "date" else "time" if "time" in t.lower()
                      else "flag" if "bool" in t.lower() else "text")
    return [{"name": SRC.slug(c["name"]), "column": c["name"], "label": words(c["name"]), "kind": kind(str(c.get("type") or ""))}
            for c in cols if c.get("name") and c["name"] != "id"]


def _tables(kind: str, tables: list[TableIn], before: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    a = SRC.adapter(kind)
    old = {t["name"]: t for t in before or []}
    out = []
    for t in tables:
        prev = old.get(t.name, {})
        mode = t.mode if t.mode in ("copy", "live") else "copy"
        if mode == "live" and not a.live:
            mode = "copy"
        out.append({**prev, "name": t.name, "slug": prev.get("slug") or SRC.slug(t.name), "use": t.use, "mode": mode,
                    "description": t.description or prev.get("description", ""), "label": t.label or prev.get("label"),
                    "fields": t.fields or prev.get("fields") or _fields_from_columns(t.columns)})
    return out


def _source_view(item: Any, have: str) -> dict[str, Any]:
    body = item.body or {}
    kept = sealed.unseal(item.sealed) or {}
    return {**I.summary(item, have), "kind": "source", "source_kind": body.get("kind"), "settings": body.get("settings") or {},
            "secrets_set": sorted(k for k, v in kept.items() if v), "tables": body.get("tables") or [],
            "last_run": body.get("last_run"), "uploaded": body.get("uploaded") or []}


@router.post("/sources", status_code=201)
async def create_source(org_id: uuid.UUID, body: SourceIn, user: PlatformUser = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _connector(org_id, user, db)
    try:
        SRC.adapter(body.kind)
        shown, hidden = SRC.split(body.kind, {**body.settings, **body.secrets})
        seal = sealed.seal(hidden) if hidden else None
    except SRC.SourceProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sealed.NoMasterSecret as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    item = await I.create(db, org_id, c.who, "source", body.name,
                          {"kind": body.kind, "settings": shown, "tables": _tables(body.kind, body.tables)})
    item.sealed = seal
    await db.commit()
    if any(t.use for t in body.tables) and body.kind != "file":
        asyncio.get_running_loop().create_task(_refresh_in_background(org_id, item.id))
    return _source_view(item, "owner")


class SourcePatch(BaseModel):
    name: str | None = None
    settings: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = None
    tables: list[TableIn] | None = None


@router.put("/sources/{source_id}")
async def update_source(org_id: uuid.UUID, source_id: uuid.UUID, body: SourcePatch,
                        user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _connector(org_id, user, db)
    item, have = await I.get(db, org_id, source_id, c.who, "editor", kind="source")
    b = copy.deepcopy(item.body or {})
    kind = b.get("kind")
    if body.settings is not None or body.secrets:
        shown, hidden = SRC.split(kind, {**(body.settings or b.get("settings") or {}), **(body.secrets or {})})
        b["settings"] = shown
        if hidden:
            try:
                item.sealed = sealed.seal({**(sealed.unseal(item.sealed) or {}), **hidden})
            except sealed.NoMasterSecret as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
    if body.tables is not None:
        b["tables"] = _tables(kind, body.tables, b.get("tables"))
    await I.save(db, item, c.who, name=body.name, body=b)
    await db.commit()
    return _source_view(item, have)


@router.get("/sources/{source_id}")
async def get_source(org_id: uuid.UUID, source_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, source_id, c.who, kind="source")
    return _source_view(item, have)


@router.post("/sources/{source_id}/upload")
async def upload(org_id: uuid.UUID, source_id: uuid.UUID, file: UploadFile = File(...),
                 user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """An uploaded file: its tables are found, ticked and copied; a file already uploaded is not taken twice."""
    from services.data_studio.sources import fingerprint

    c = await _connector(org_id, user, db)
    item, have = await I.get(db, org_id, source_id, c.who, "editor", kind="source")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="That file is over 200 MB; connect its folder or bucket instead.")
    b = copy.deepcopy(item.body or {})
    if fingerprint(data) in (b.get("seen") or []):
        return {**_source_view(item, have), "note": "That exact file was uploaded before, so it was not taken again."}
    try:
        found, aside = await asyncio.to_thread(D.upload, org_id, item, file.filename or "upload.csv", data)
    except SRC.SourceProblem as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    tables = {t["name"]: t for t in b.get("tables") or []}
    for name, t in found.items():
        prev = tables.get(name, {})
        tables[name] = {**prev, "name": name, "slug": prev.get("slug") or SRC.slug(name), "use": True, "mode": "copy",
                        "rows": t["rows"], "fields": prev.get("fields") or t["fields"]}
    b["tables"] = list(tables.values())
    b["uploaded"] = (b.get("uploaded") or []) + [{"name": file.filename, "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                                   "tables": list(found)}]
    b["seen"] = (b.get("seen") or []) + [fingerprint(data)]
    await I.save(db, item, c.who, body=b)
    await db.commit()
    report = await _refresh(db, org_id, item, c.who.user_id, extra_aside=aside)
    return {**_source_view(item, have), "run": report}


async def _refresh(db: AsyncSession, org_id: uuid.UUID, item: Any, by: Any, extra_aside: list | None = None) -> dict[str, Any]:
    """Copy the source's ticked tables now; record the run, its set-aside rows and any new columns."""
    from models.data_studio import StudioRun, StudioSetAside
    from services.data_studio import slices

    run = StudioRun(org_id=org_id, item_id=item.id, kind="refresh", side="store", started_by=by)
    db.add(run)
    await db.flush()
    report = await asyncio.to_thread(D.copy, org_id, item)
    aside = list(extra_aside or []) + report["set_aside"]
    for a in aside[:5000]:
        db.add(StudioSetAside(run_id=run.id, row=a.get("row") or {}, reason=a.get("reason") or "Set aside."))
    run.rows_in = sum(int(t.get("rows") or 0) for t in report["tables"].values())
    run.rows_set_aside = len(aside)
    errors = [f"{k}: {t['error']}" for k, t in report["tables"].items() if t.get("error")]
    run.status = "failed" if errors and len(errors) == len(report["tables"]) else "done"
    pending = report["pending"]
    run.message = ("; ".join(errors) if errors else
                   f"{run.rows_in:,} rows in" + (f", {len(aside)} set aside" if aside else "")
                   + ("; new columns waiting: " + ", ".join(f"{c} ({t})" for t, cs in pending.items() for c in cs) if pending else ""))
    run.detail = {"tables": report["tables"], "pending": pending}
    run.ended_at = dt.datetime.now(dt.timezone.utc)
    b = copy.deepcopy(item.body or {})
    b["seen"] = report["seen"]
    b["last_run"] = {"id": str(run.id), "at": run.ended_at.isoformat(), "message": run.message, "status": run.status}
    for t in b.get("tables") or []:
        if t["slug"] in report["tables"] and report["tables"][t["slug"]].get("rows") is not None:
            t["rows"] = report["tables"][t["slug"]]["rows"]
        if t["slug"] in pending:
            t["pending"] = pending[t["slug"]]
    item.body = b
    slices.forget()
    await db.commit()
    return {"id": str(run.id), "status": run.status, "message": run.message, "set_aside": len(aside), "pending": pending}


async def _refresh_in_background(org_id: uuid.UUID, item_id: uuid.UUID) -> None:
    from database import async_session
    from models.data_studio import StudioItem

    try:
        async with async_session() as db:
            item = await db.get(StudioItem, item_id)
            if item is not None and item.deleted_at is None:
                await _refresh(db, org_id, item, item.owner_id)
    except Exception:  # noqa: BLE001 — said on the source's last run
        logger.exception("[studio] source %s refresh failed", item_id)


@router.post("/sources/{source_id}/refresh")
async def refresh_source(org_id: uuid.UUID, source_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, source_id, c.who, "editor", kind="source")
    return await _refresh(db, org_id, item, c.who.user_id)


class ColumnsIn(BaseModel):
    table: str
    add: list[str] = PField(default_factory=list)


@router.post("/sources/{source_id}/columns")
async def accept_columns(org_id: uuid.UUID, source_id: uuid.UUID, body: ColumnsIn,
                         user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"This week's file has a new column 'Region' — add it?" Yes for the ones named; the rest stay waiting."""
    from services.data_studio.catalogue import words

    c = await _connector(org_id, user, db)
    item, have = await I.get(db, org_id, source_id, c.who, "editor", kind="source")
    b = copy.deepcopy(item.body or {})
    for t in b.get("tables") or []:
        if t["slug"] == body.table:
            for col in body.add:
                if col in (t.get("pending") or []):
                    t.setdefault("fields", []).append({"name": SRC.slug(col), "column": col, "label": words(col), "kind": "text"})
            t["pending"] = [p for p in t.get("pending") or [] if p not in body.add]
    await I.save(db, item, c.who, body=b)
    await db.commit()
    return _source_view(item, have)


class RulesIn(BaseModel):
    rules: list[dict[str, Any]] = PField(default_factory=list)


@router.put("/sources/{source_id}/tables/{slug}/rules")
async def row_rules(org_id: uuid.UUID, source_id: uuid.UUID, slug: str, body: RulesIn,
                    user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """"People in the Riyadh team see Region = Riyadh" — owners of the source set them."""
    c = await _ctx(org_id, user, db)
    item, have = await I.get(db, org_id, source_id, c.who, "owner", kind="source")
    b = copy.deepcopy(item.body or {})
    for t in b.get("tables") or []:
        if t["slug"] == slug:
            t["row_rules"] = [{"principal_kind": r.get("principal_kind"), "principal_id": str(r.get("principal_id")),
                               "where": r.get("where") or []} for r in body.rules
                              if r.get("principal_kind") in A.PRINCIPALS and r.get("principal_id")][:50]
    await I.save(db, item, c.who, body=b)
    await db.commit()
    return _source_view(item, have)


@router.get("/runs/{run_id}/set-aside")
async def set_aside(org_id: uuid.UUID, run_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    """The "Needs a look" pile of one run."""
    from models.data_studio import StudioRun, StudioSetAside

    c = await _ctx(org_id, user, db)
    run = await db.get(StudioRun, run_id)
    if run is None or run.org_id != org_id:
        raise HTTPException(status_code=404, detail="No such run.")
    if run.item_id:
        await I.get(db, org_id, run.item_id, c.who, "editor")
    rows = (await db.execute(select(StudioSetAside).where(StudioSetAside.run_id == run_id).limit(1000))).scalars().all()
    return [{"id": str(r.id), "row": r.row, "reason": r.reason, "resolved": r.resolved_at is not None} for r in rows]


@router.get("/items/{item_id}/runs")
async def runs(org_id: uuid.UUID, item_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    from models.data_studio import StudioRun

    c = await _ctx(org_id, user, db)
    item, _ = await I.get(db, org_id, item_id, c.who)
    rows = (await db.execute(select(StudioRun).where(StudioRun.item_id == item.id)
                             .order_by(StudioRun.started_at.desc()).limit(50))).scalars().all()
    return [{"id": str(r.id), "kind": r.kind, "status": r.status, "side": r.side, "dry_run": r.dry_run,
             "message": r.message, "rows_in": r.rows_in, "rows_new": r.rows_new, "rows_changed": r.rows_changed,
             "rows_removed": r.rows_removed, "rows_set_aside": r.rows_set_aside,
             "started_at": r.started_at.isoformat() if r.started_at else None,
             "ended_at": r.ended_at.isoformat() if r.ended_at else None,
             "undone": r.undone_at is not None} for r in rows]


# ── where the organisation's data is kept ──────────────────────────────────

@router.get("/store")
async def get_store(org_id: uuid.UUID, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    c = await _ctx(org_id, user, db)
    loc = store.location(org_id)
    return {"kind": loc.get("kind", "forge"), "bucket": loc.get("bucket"), "prefix": loc.get("prefix"),
            "region": loc.get("region"), "can_change": c.who.is_admin,
            "policy": _policy(loc.get("bucket") or "<your-bucket>", loc.get("prefix") or "")}


def _policy(bucket: str, prefix: str) -> dict[str, Any]:
    """The permission policy to hand to IT for an S3 bucket."""
    path = f"arn:aws:s3:::{bucket}/{prefix.strip('/') + '/' if prefix.strip('/') else ''}*"
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], "Resource": [path]},
        {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": [f"arn:aws:s3:::{bucket}"]}]}


class StoreIn(BaseModel):
    kind: str
    bucket: str
    prefix: str = ""
    region: str = "us-east-1"
    access_key_id: str
    secret_access_key: str


@router.put("/store")
async def put_store(org_id: uuid.UUID, body: StoreIn, user: PlatformUser = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Move the organisation's copies into its own bucket: tested with a write, a
    read and a delete first; Forge's own copies are removed after."""
    c = await _ctx(org_id, user, db, OrgMemberRole.admin)
    if body.kind not in ("s3", "gcs"):
        raise HTTPException(status_code=422, detail="Your own Amazon S3 or Google Cloud Storage bucket.")
    try:
        loc = {"kind": body.kind, "bucket": body.bucket.strip(), "prefix": body.prefix.strip("/"),
               "region": body.region or "us-east-1",
               "endpoint": "https://storage.googleapis.com" if body.kind == "gcs" else None,
               "sealed": sealed.seal({"access_key_id": body.access_key_id, "secret_access_key": body.secret_access_key})}
    except sealed.NoMasterSecret as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        moved = await asyncio.to_thread(store.move_to_bucket, org_id, loc)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=str(SRC._network_words(exc, f"The bucket {body.bucket}"))) from exc
    await I.event(db, org_id, None, c.who.email, "store_moved", {"kind": body.kind, "bucket": body.bucket, **moved})
    await db.commit()
    return {"kind": body.kind, "bucket": body.bucket, **moved}
