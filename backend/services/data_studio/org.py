"""An organisation's apps, as Data Studio sees them: their Blueprints (for the
catalogue) and the database each one's records are copied from.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.data_studio import catalogue as C

logger = logging.getLogger(__name__)


def _blueprint(output_dir: str | None) -> dict | None:
    if not output_dir:
        return None
    p = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


async def projects(db: AsyncSession, org_id: uuid.UUID) -> list[Any]:
    from models.project import Project, ProjectStatus

    rows = (await db.execute(select(Project).where(Project.org_id == org_id,
                                                   Project.status != ProjectStatus.archived))).scalars().all()
    return [p for p in rows if p.output_dir]


async def catalogue_for(db: AsyncSession, org_id: uuid.UUID, *, as_copied: bool = True) -> tuple[C.Catalogue, list[Any]]:
    """The organisation's catalogue: every app that has a Blueprint, and every
    outside source's ticked tables — by default only the fields its copy holds
    (`as_copied`), since a report can only read what was copied. The copy itself
    plans from the whole design (`as_copied=False`), so a column added later is
    picked up by the next refresh."""
    cat, found = await apps_catalogue(db, org_id)
    from models.data_studio import StudioItem
    from services.data_studio import datasets

    items = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "source",
                                                       StudioItem.deleted_at.is_(None)))).scalars().all()
    for item in items:
        app, links = datasets.records_of(item)
        if app is not None:
            cat.apps.append(app)
            cat.links.extend(links)
    # a feed that writes a dataset puts it on the map too
    feeds = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "feed",
                                                       StudioItem.deleted_at.is_(None)))).scalars().all()
    for f in feeds:
        b = f.body or {}
        if (b.get("to") or {}).get("kind") == "dataset" and b.get("output_fields"):
            from services.data_studio import sources
            sid = "feed_" + str(f.id).replace("-", "")[:8]
            slug = sources.slug((b["to"] or {}).get("name") or "output")
            cat.apps.append(C.App(short_id=sid, name=f.name, output_dir="", kind="source", records=[C.RecordType(
                key=f"{sid}.{slug}", app=sid, app_name=f.name, entity_id=slug, name=(b["to"] or {}).get("name") or f.name,
                table=slug, description=f"Made by the feed “{f.name}”.", label_field="",
                fields=[C.Field(name=x["name"], column=x["name"], label=x.get("label") or C.words(x["name"]), kind=x.get("kind", "text"))
                        for x in b["output_fields"]])]))
    terms = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "term",
                                                       StudioItem.deleted_at.is_(None)))).scalars().all()
    from services.data_studio import terms as T
    cat.terms = T.for_catalogue(list(terms))           # agreed only: a proposal changes no number until it is accepted
    if as_copied:
        from services.data_studio import store
        only_what_was_copied(cat, store.manifest(org_id))
        # links the organisation confirmed between two apps (what the copy plans from never has them: they are not columns)
        said_yes = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "match",
                                                              StudioItem.deleted_at.is_(None)))).scalars().all()
        cat.add_matches([{"id": str(m.id), **(m.body or {})} for m in said_yes if (m.body or {}).get("status") == "yes"])
        # combined records (plan 2026-12-23 part A): several kinds of record from different apps read as one
        from services.data_studio import combined
        made = (await db.execute(select(StudioItem).where(StudioItem.org_id == org_id, StudioItem.kind == "combined",
                                                          StudioItem.deleted_at.is_(None)))).scalars().all()
        for item in made:
            app = combined.record_of(item, cat)
            if app is not None:
                cat.apps.append(app)
    return cat, found


def only_what_was_copied(cat: C.Catalogue, manifest: dict[str, Any]) -> C.Catalogue:
    """Drop the fields a record type's copy does not hold.

    An app's design can name a field its database never got (a label field, a
    column renamed since). Offered in the builder, or joined to as a link's
    label, it failed with "not in the copy yet" — and a refresh could not help,
    because the database has no such column (forge-v3, 2026-12-09). Sensitive
    fields stay: they are never copied, and are shown locked. A record type
    not copied yet keeps its whole design."""
    gone: set[tuple[str, str]] = set()
    for a in cat.apps:
        tables = (((manifest.get("apps") or {}).get(a.short_id) or {}).get("tables") or {})
        for r in a.records:
            copied = (tables.get(r.table) or {}).get("fields")
            if not isinstance(copied, list):
                continue
            keep = set(copied)
            for f in r.fields:
                if not f.sensitive and f.name not in keep:
                    gone.add((r.key, f.name))
            r.fields = [f for f in r.fields if f.sensitive or f.name in keep]
            if r.label_field and r.label_field not in keep:
                r.label_field = ""
    if gone:
        cat.links = [l for l in cat.links if (l.source, l.field) not in gone]
    return cat


async def apps_catalogue(db: AsyncSession, org_id: uuid.UUID) -> tuple[C.Catalogue, list[Any]]:
    """The apps' part of the catalogue, from their Blueprints."""
    found = await projects(db, org_id)

    def read() -> C.Catalogue:
        entries = []
        for p in found:
            doc = _blueprint(p.output_dir)
            if doc:
                entries.append((p.short_id, p.name, p.output_dir, doc))
        return C.build(entries)

    return await asyncio.to_thread(read), found


def _app_dir(output_dir: str) -> Path:
    nested = Path(output_dir) / "app"
    return nested if (nested / "package.json").exists() else Path(output_dir)


async def where_to_copy_from(db: AsyncSession, found: list[Any]) -> dict[str, tuple[str, str]]:
    """App short id → (database url, "production" | "preview").

    A published app is copied from its Production database (its Neon project,
    the way publishing reaches it). An app never published has only the
    database it runs on here, labelled "preview" so its demo rows are never
    mistaken for real ones."""
    from models.deployment import Deployment
    from services.blueprint.assembly import app_database_url

    out: dict[str, tuple[str, str]] = {}
    for p in found:
        dep = (await db.execute(
            select(Deployment).where(Deployment.project_id == p.id, Deployment.environment == "production",
                                     Deployment.status == "succeeded", Deployment.neon_project_id.isnot(None))
            .order_by(Deployment.created_at.desc()).limit(1))).scalar_one_or_none()
        if dep is not None:
            try:
                from services.deploy.neon_client import NeonClient
                url = await NeonClient().get_connection_uri(dep.neon_project_id, pooled=False)
                out[p.short_id] = (url, "production")
                continue
            except Exception as exc:  # noqa: BLE001 — said on the app's line, never a guess at another database
                logger.warning("[studio] %s: Production database not reachable: %s", p.short_id, exc)
                out[p.short_id] = ("", "production")
                continue
        url = app_database_url(_app_dir(p.output_dir))
        out[p.short_id] = (url, "preview") if url else ("", "none")
    return out
