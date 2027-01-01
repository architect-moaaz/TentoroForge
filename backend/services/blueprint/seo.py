"""How an application appears in search and when a link to it is shared.

The Blueprint's `seo` (App settings → SEO, or Smith when asked) says the
title shape, the description, the shared picture, whether the live app may be
indexed, the search engines' ownership proofs, the tags put on every page, and
per page its own title, description, picture, canonical address and kind.
Nothing here is a build agent's: a rebuild never writes over what a person
chose.

What the app reads is RESOLVED HERE, once, into `src/contracts/seo.json`:
every page's title already in its template, its description, whether it may
be indexed (public, not a sign-in page, not turned off), and the route as the
regex the runtime matches a path against. The runtime (`src/lib/seo.tsx`)
only looks a path up; it decides nothing the person could not see here.

A PAGE BEHIND SIGN-IN IS NEVER INDEXED, whatever it says: a crawler cannot
open it, and its title would name what the app keeps. THE TEST VERSION IS
NEVER INDEXED either (`FORGE_ENVIRONMENT`), and carries a head tag only where
the owner said the test version too.

Records' own titles (a job's title on its page) and records in the sitemap
are not part of this yet: a page with a record in its address takes its
page's title.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: The platform's runtime for it, from the foundation template, kept current.
RUNTIME = "src/lib/seo.tsx"
#: What `RUNTIME` reads, resolved from the Blueprint.
CONTRACT = "src/contracts/seo.json"
ROBOTS = "src/app/robots.ts"
SITEMAP = "src/app/sitemap.ts"
LAYOUT = "src/app/layout.tsx"
#: The platform's own robots and sitemap routes say so on their first line:
#: an application's own file of the same name is left as it is.
MARKER = "@generated forge:seo"

TITLE_MAX = 120
DESCRIPTION_MAX = 320
SCHEMA_TYPES = ("WebPage", "AboutPage", "ContactPage", "FAQPage", "CollectionPage", "ItemPage",
                "Product", "Article", "JobPosting", "Event", "Organization", "LocalBusiness")


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def app_name(doc: dict) -> str:
    app = doc.get("application") if isinstance(doc.get("application"), dict) else {}
    prod = doc.get("product") if isinstance(doc.get("product"), dict) else {}
    return _clean(app.get("name") or prod.get("name") or "", 120)


def app_description(doc: dict) -> str:
    """The product's own words about itself, when the owner wrote none for search.

    NEVER `application.description`: that is what the person asked Forge to build ("Build X: one
    application with six portals, from this Figma design: <link>"), and it went out as every
    page's description to search engines (found on a real build, 2027-01-01). With none of the
    product's own, the layout's description stands, and search engines read the page."""
    prod = doc.get("product") if isinstance(doc.get("product"), dict) else {}
    for value in (prod.get("tagline"), prod.get("description"), prod.get("summary"), prod.get("valueProposition")):
        if isinstance(value, str) and value.strip():
            return _clean(value, DESCRIPTION_MAX)
    return ""


def settings(doc: dict) -> dict:
    """The Blueprint's `seo`, with every default the schema gives filled in."""
    raw = doc.get("seo") if isinstance(doc.get("seo"), dict) else {}
    ver = raw.get("verification") if isinstance(raw.get("verification"), dict) else {}
    return {
        "titleTemplate": raw.get("titleTemplate") or "",
        "description": raw.get("description") or "",
        "keywords": [k for k in raw.get("keywords") or [] if isinstance(k, str)],
        "image": raw.get("image") or "",
        "favicon": raw.get("favicon") or "",
        "siteUrl": raw.get("siteUrl") or "",
        "index": raw.get("index") is not False,
        "verification": {"google": ver.get("google") or "", "bing": ver.get("bing") or "",
                         "yandex": ver.get("yandex") or "",
                         "other": [o for o in ver.get("other") or [] if isinstance(o, dict)]},
        "headTags": [t for t in raw.get("headTags") or [] if isinstance(t, dict)],
        "pages": [p for p in raw.get("pages") or [] if isinstance(p, dict) and p.get("page")],
    }


def _route_regex(route: str) -> str:
    from services.blueprint.projection import _route_regex as rx
    return rx(route)


def _live_pages(doc: dict) -> list[dict]:
    from services.blueprint.app_target import web_pages_enabled
    if not web_pages_enabled(doc):
        return []
    return [p for p in doc.get("pages") or [] if isinstance(p, dict) and p.get("id")
            and str(p.get("status") or "") not in ("DEPRECATED", "SUPERSEDED")]


def _is_public(page: dict) -> bool:
    return str(page.get("access") or "authenticated") == "public"


def _is_sign_in(page: dict) -> bool:
    route = str(page.get("route") or "")
    return str(page.get("pattern") or "") == "auth" or route.rstrip("/") in (
        "/login", "/signup", "/verify-email", "/forgot-password", "/reset-password", "/set-password")


_NAME_LIKE = ("title", "name", "fullname", "displayname", "label", "headline", "subject", "code", "reference")
_DESCRIPTION_LIKE = ("description", "summary", "excerpt", "about", "bio", "overview", "details")
_IMAGE_LIKE = ("image", "imageurl", "photo", "photourl", "picture", "cover", "coverimage", "thumbnail", "logo", "logourl")


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _record_of(doc: dict, page: dict, mine: dict) -> dict | None:
    """For a public page with a record in its address: the record type and the fields its title,
    description and picture come from — the owner's choice, else the name-like fields."""
    data = page.get("data") if isinstance(page.get("data"), dict) else {}
    eid = str(data.get("primaryEntity") or "")
    entity = next((e for e in (doc.get("data") or {}).get("entities") or []
                   if isinstance(e, dict) and eid and str(e.get("id")) == eid), None)
    if entity is None:
        return None
    fields = {_norm(f.get("name")): str(f.get("name")) for f in entity.get("fields") or []
              if isinstance(f, dict) and f.get("name") and not f.get("sensitive")}

    def pick(chosen: Any, likes: tuple[str, ...]) -> str:
        if chosen and _norm(chosen) in fields:
            return fields[_norm(chosen)]
        return "" if chosen else next((fields[k] for k in likes if k in fields), "")

    out = {"entity": str(entity.get("name") or entity.get("table") or ""),
           "title": pick(mine.get("recordTitle"), _NAME_LIKE),
           "description": pick(mine.get("recordDescription"), _DESCRIPTION_LIKE),
           "image": pick(mine.get("recordImage"), _IMAGE_LIKE)}
    return out if out["entity"] and (out["title"] or out["description"] or out["image"]) else None


def titled(template: str, title: str, name: str) -> str:
    """A page's title in the application's shape: `%s · <name>` unless the owner chose another;
    the name alone where the page is called what the app is."""
    if not title or title == name:
        return name or title
    shape = template if "%s" in (template or "") else (f"%s · {name}" if name else "%s")
    return _clean(shape.replace("%s", title), TITLE_MAX)


def _specificity(route: str) -> tuple[int, int]:
    """Exact routes before ones with a record in them, longer before shorter."""
    segs = [s for s in route.strip("/").split("/") if s]
    return (sum(1 for s in segs if s.startswith("[")), -len(segs))


def resolve(doc: dict) -> dict:
    """What the app's runtime reads: the application's defaults and every page, decided."""
    s = settings(doc)
    name = app_name(doc)
    description = _clean(s["description"], DESCRIPTION_MAX) or app_description(doc)
    own = {str(p["page"]): p for p in s["pages"]}
    pages: list[dict] = []
    for page in _live_pages(doc):
        route = "/" + str(page.get("route") or "/").strip("/")
        mine = own.get(str(page["id"]), {})
        public = _is_public(page)
        indexed = public and not _is_sign_in(page) and mine.get("index") is not False
        row: dict[str, Any] = {
            "page": page["id"],
            "route": route,
            "pattern": _route_regex(route),
            "title": titled(s["titleTemplate"], _clean(mine.get("title") or page.get("name") or "", TITLE_MAX), name),
            "public": public,
            "index": indexed,
        }
        for key, limit in (("description", DESCRIPTION_MAX), ("image", 2000), ("canonical", 2000)):
            if mine.get(key):
                row[key] = _clean(mine[key], limit)
        if mine.get("keywords"):
            row["keywords"] = [_clean(k, 60) for k in mine["keywords"] if isinstance(k, str)][:30]
        if mine.get("schemaType") in SCHEMA_TYPES:
            row["schemaType"] = mine["schemaType"]
        # A RECORD'S OWN TITLE on a public page with a record in its address: a job's page is
        # titled by the job. Never behind sign-in: the layout reads it as a signed-out visitor would.
        if public and "[" in route:
            record = _record_of(doc, page, mine)
            if record:
                row["record"] = record
        pages.append(row)
    pages.sort(key=lambda r: _specificity(r["route"]))
    tags = []
    for t in s["headTags"]:
        if t.get("enabled") is False or t.get("kind") not in ("script", "meta", "link"):
            continue
        attrs = {str(k): str(v) for k, v in (t.get("attrs") or {}).items()
                 if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9:_-]*", str(k)) and not str(k).lower().startswith("on")}
        tags.append({"id": str(t.get("id") or ""), "kind": t["kind"], "src": t.get("src") or "",
                     "code": t.get("code") or "", "attrs": attrs,
                     "environments": [e for e in t.get("environments") or ["production"] if e in ("production", "test")]
                     or ["production"]})
    ver = s["verification"]
    return {
        "name": name,
        "titleTemplate": s["titleTemplate"],
        "description": description,
        "keywords": [_clean(k, 60) for k in s["keywords"]][:30],
        "image": s["image"],
        "favicon": s["favicon"],
        "siteUrl": s["siteUrl"].rstrip("/"),
        "index": s["index"],
        "verification": {
            "google": ver["google"], "bing": ver["bing"], "yandex": ver["yandex"],
            "other": [{"name": _clean(o.get("name"), 100), "content": _clean(o.get("content"), 500)}
                      for o in ver["other"] if o.get("name")],
        },
        "headTags": tags,
        "pages": pages,
    }


# ── Writing it into the app ─────────────────────────────────────────────────


def _foundation() -> Path:
    return Path(__file__).resolve().parents[2] / "templates" / "app-foundation"


_IMPORT = 'import { seoMetadata, SeoTags } from "@/lib/seo";\n'
_GENERATE = (
    "\n// HOW EACH PAGE APPEARS IN SEARCH AND WHEN A LINK TO IT IS SHARED (App settings → SEO):\n"
    "// its title, description, picture and whether it may be indexed, from `lib/seo`.\n"
    "export async function generateMetadata(): Promise<Metadata> {\n"
    "  return seoMetadata(BASE_METADATA);\n"
    "}\n"
)
_TAGS = "\n        <SeoTags />"
_METADATA_DECL = re.compile(r"^export const metadata(\s*:\s*Metadata)?\s*=\s*\{", re.M)


def place_in_layout(app_root: str | Path) -> bool:
    """The root layout asks `lib/seo` for each page's metadata and puts the
    owner's head tags on the page, as a newly built layout does. A layout of
    another shape (its own `generateMetadata`, no static `metadata`) is left
    as it is. True when it changed."""
    layout = Path(app_root) / LAYOUT
    try:
        before = layout.read_text("utf-8")
    except OSError:
        return False
    text = before
    if "generateMetadata" not in text:
        m = _METADATA_DECL.search(text)
        if not m:
            return False
        text = text[: m.start()] + "const BASE_METADATA: Metadata = {" + text[m.end():]
        text = text.rstrip("\n") + "\n" + _GENERATE
        if not re.search(r"import\s+(type\s+)?\{[^}]*\bMetadata\b[^}]*\}\s+from\s+[\"']next[\"']", text):
            text = 'import type { Metadata } from "next";\n' + text
    if "seoMetadata" in text and "<SeoTags />" not in text:
        anchor = next((a for a in ("<NavProgress />", "<ViewerTime />", "<TestRibbon />") if a in text), "")
        if anchor:
            at = text.index(anchor) + len(anchor)
            text = text[:at] + _TAGS + text[at:]
        else:
            for m in re.finditer(r"<body\b[^>]*>", text):
                line = text[text.rfind("\n", 0, m.start()) + 1: m.start()].lstrip()
                if line.startswith(("//", "*", "/*", "{/*")):
                    continue
                text = text[: m.end()] + _TAGS + text[m.end():]
                break
    if "seoMetadata" in text and _IMPORT.strip() not in text:
        text = _IMPORT + text
    if text == before:
        return False
    layout.write_text(text, "utf-8")
    return True


#: The middleware hands the layout the page's path (`x-forge-path`): Next
#: gives a layout no path of its own. Older middleware passed the request on bare.
_ONWARD_DEF = (
    "// THE PAGE'S ADDRESS, FOR ITS TITLE. The root layout's `generateMetadata` reads it\n"
    "// (`lib/seo`): Next gives a layout no path of its own.\n"
    "const onward = (req: { headers: Headers; nextUrl: { pathname: string } }) => {\n"
    "  const headers = new Headers(req.headers);\n"
    '  headers.set("x-forge-path", req.nextUrl.pathname);\n'
    "  return NextResponse.next({ request: { headers } });\n"
    "};\n"
)
_PUBLIC_PASS_OLD = "    if (isPublic(path)) return NextResponse.next();\n"
_PUBLIC_PASS = "    if (isPublic(path)) return onward(req);\n"
_LAST_PASS_OLD = "    return NextResponse.next();\n  },\n"
_LAST_PASS = "    return onward(req);\n  },\n"
_EXPORT = "export default withAuth("


def place_in_middleware(app_root: str | Path) -> bool:
    """An app whose middleware predates `x-forge-path` passes it on, where its
    middleware is the shape `project_middleware` writes. True when it changed."""
    mw = Path(app_root) / "src" / "middleware.ts"
    try:
        before = mw.read_text("utf-8")
    except OSError:
        return False
    if "x-forge-path" in before or _EXPORT not in before or _PUBLIC_PASS_OLD not in before \
            or _LAST_PASS_OLD not in before:
        return False
    text = before.replace(_EXPORT, _ONWARD_DEF + "\n" + _EXPORT, 1)
    text = text.replace(_PUBLIC_PASS_OLD, _PUBLIC_PASS, 1)
    at = text.rindex(_LAST_PASS_OLD)
    text = text[:at] + _LAST_PASS + text[at + len(_LAST_PASS_OLD):]
    mw.write_text(text, "utf-8")
    return True


def _copy(rel: str, root: Path, *, only_ours: bool = False) -> bool:
    src = _foundation() / rel
    dst = root / rel
    if not src.is_file():
        return False
    body = src.read_bytes()
    if dst.is_file():
        if dst.read_bytes() == body:
            return False
        if only_ours and MARKER.encode() not in dst.read_bytes()[:400]:
            return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(body)
    return True


def project_seo(doc: dict, app_root: str | Path) -> dict[str, Any]:
    """Write what the app reads of its SEO: the resolved settings, the runtime
    that reads them, the robots and sitemap routes (where the app has no file
    of its own for them), and the layout and middleware lines that use them."""
    root = Path(app_root)
    if not (root / "src").is_dir():
        return {"files": []}
    files: list[str] = []
    contract = root / CONTRACT
    text = json.dumps(resolve(doc), ensure_ascii=False, indent=2) + "\n"
    try:
        same = contract.read_text("utf-8") == text
    except OSError:
        same = False
    if not same:
        contract.parent.mkdir(parents=True, exist_ok=True)
        contract.write_text(text, "utf-8")
        files.append(CONTRACT)
    if _copy(RUNTIME, root):
        files.append(RUNTIME)
    # A file in `public/` and a route of the same name are refused by Next together.
    for rel, static in ((ROBOTS, "robots.txt"), (SITEMAP, "sitemap.xml")):
        if (root / "public" / static).exists():
            continue
        if _copy(rel, root, only_ours=True):
            files.append(rel)
    if place_in_layout(root):
        files.append(LAYOUT)
    if place_in_middleware(root):
        files.append("src/middleware.ts")
    return {"files": files}


def refresh_before_publish(app_root: str | Path) -> list[str]:
    """At publish, for an app built before this or one whose settings changed
    while it was not projected: from its Blueprint, unless it is kept by hand."""
    root = Path(app_root)
    from services.learning.events import kept_by_hand
    if kept_by_hand(root.parent) or kept_by_hand(root):
        return []
    for blueprint in (root.parent / ".forge" / "blueprint" / "current.json", root / ".forge" / "blueprint" / "current.json"):
        try:
            doc = json.loads(blueprint.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        try:
            return list(project_seo(doc, root).get("files") or [])
        except Exception:  # noqa: BLE001 — titles as they were are not a failed publish
            logger.warning("[seo] could not project the SEO of %s", root, exc_info=True)
            return []
    return []


__all__ = ["CONTRACT", "MARKER", "RUNTIME", "SCHEMA_TYPES", "app_description", "app_name", "place_in_layout",
           "place_in_middleware", "project_seo", "refresh_before_publish", "resolve", "settings", "titled"]
