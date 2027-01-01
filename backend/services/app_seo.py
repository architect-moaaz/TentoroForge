"""App settings → SEO: how one application appears in search and when a link
to it is shared, for its organisation's admins, with no code.

`view` says the settings and, per page, what the app will show (its title in
the app's shape, its description, whether search may list it and why not).
`save` sets them: one Blueprint version, written into the preview at once and
into the published app with its next publish (`blueprint.seo`).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class SeoRefused(ValueError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _load(output_dir: str | Path | None):
    from services.blueprint.service import BlueprintService
    if not output_dir:
        raise SeoRefused("This app has not been built yet.", 409)
    try:
        return BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError as exc:
        raise SeoRefused("This app has no Blueprint yet.", 409) from exc


def _app_root(output_dir: str | Path) -> Path | None:
    root = Path(output_dir) / "app"
    return root if root.is_dir() else None


def _why_not_listed(page: dict, row: dict, settings: dict) -> str:
    from services.blueprint.seo import _is_sign_in
    if not row.get("public"):
        return "Behind sign-in: search engines cannot open it."
    if _is_sign_in(page):
        return "A sign-in page."
    if not settings["index"]:
        return "The whole app is kept out of search."
    if not row.get("index"):
        return "Turned off for this page."
    return ""


def _record_fields(doc: dict, page: dict) -> list[str]:
    """The fields a public page's record may give its title from (none that is sensitive)."""
    if "[" not in str(page.get("route") or "") or str(page.get("access") or "") != "public":
        return []
    eid = str(((page.get("data") or {}) if isinstance(page.get("data"), dict) else {}).get("primaryEntity") or "")
    entity = next((e for e in (doc.get("data") or {}).get("entities") or []
                   if isinstance(e, dict) and eid and str(e.get("id")) == eid), None)
    return [str(f["name"]) for f in (entity or {}).get("fields") or []
            if isinstance(f, dict) and f.get("name") and not f.get("sensitive")]


def view(output_dir: str | Path) -> dict:
    from services.blueprint.seo import SCHEMA_TYPES, _live_pages, app_description, app_name, resolve, settings
    svc = _load(output_dir)
    doc = svc.doc
    s = settings(doc)
    resolved = resolve(doc)
    by_id = {r["page"]: r for r in resolved["pages"]}
    own = {str(p["page"]): p for p in s["pages"]}
    pages = []
    for page in _live_pages(doc):
        row = by_id.get(page["id"])
        if row is None:
            continue
        pages.append({
            "page": page["id"],
            "name": page.get("name") or page["id"],
            "route": row["route"],
            "public": row["public"],
            "shownTitle": row["title"],
            "listed": bool(row["index"] and s["index"]),
            "whyNot": _why_not_listed(page, row, s),
            "settings": own.get(str(page["id"]), {}),
            "recordFields": _record_fields(doc, page),
            "record": row.get("record"),
        })
    pages.sort(key=lambda p: (not p["public"], p["route"]))
    return {
        "settings": {k: v for k, v in s.items() if k != "pages"},
        "pages": pages,
        "defaults": {"name": app_name(doc), "description": app_description(doc),
                     "titleTemplate": f"%s · {app_name(doc)}" if app_name(doc) else "%s"},
        "schemaTypes": list(SCHEMA_TYPES),
    }


_URL_OR_PATH = re.compile(r"^(https?://[^\s]+|/[^\s]*)$")


def _address(value: Any, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not _URL_OR_PATH.match(text):
        raise SeoRefused(f"{what} must be an address starting https:// (or a path in the app, starting /).")
    return text


def _site(value: Any) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    u = urlparse(text)
    if u.scheme not in ("http", "https") or not u.netloc or u.path not in ("", "/") or u.query:
        raise SeoRefused("The site address is the address alone, like https://www.example.com.")
    return f"{u.scheme}://{u.netloc}"


def _words(values: Any) -> list[str]:
    out: list[str] = []
    for v in values or []:
        word = " ".join(str(v or "").split())[:60]
        if word and word not in out:
            out.append(word)
    return out[:30]


def _page(raw: dict, known: set[str], schema_types: tuple[str, ...], fields: dict[str, list[str]]) -> dict | None:
    pid = str(raw.get("page") or "")
    if pid not in known:
        raise SeoRefused(f"{pid or 'A page'} is not one of this app's pages.", 404)
    out: dict[str, Any] = {"page": pid}
    for key, limit in (("title", 120), ("description", 320)):
        text = " ".join(str(raw.get(key) or "").split())
        if len(text) > limit:
            raise SeoRefused(f"A page's {key} is at most {limit} characters.")
        if text:
            out[key] = text
    if raw.get("keywords"):
        out["keywords"] = _words(raw["keywords"])
    for key, what in (("image", "A page's picture"), ("canonical", "A page's canonical address")):
        if raw.get(key):
            out[key] = _address(raw[key], what)
    if raw.get("index") is False:
        out["index"] = False
    for key in ("recordTitle", "recordDescription", "recordImage"):
        text = str(raw.get(key) or "").strip()
        if text:
            if text not in fields.get(pid, ()):
                raise SeoRefused(f"{text!r} is not a field of the record this page shows.")
            out[key] = text
    if raw.get("schemaType"):
        if raw["schemaType"] not in schema_types:
            raise SeoRefused(f"{raw['schemaType']!r} is not a kind of page search engines read.")
        out["schemaType"] = raw["schemaType"]
    return out if len(out) > 1 else None


def _head_tag(raw: dict, n: int) -> dict:
    kind = raw.get("kind")
    if kind not in ("script", "meta", "link"):
        raise SeoRefused("A head tag is a script, a meta tag or a link tag.")
    attrs = {}
    for k, v in (raw.get("attrs") or {}).items():
        k = str(k).strip()
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9:_-]{0,60}", k) or k.lower().startswith("on"):
            raise SeoRefused(f"{k!r} cannot be an attribute of a head tag.")
        attrs[k] = str(v)[:2000]
    src = _address(raw.get("src"), "A script's address") if kind == "script" else ""
    code = str(raw.get("code") or "") if kind == "script" else ""
    if kind == "script" and not (src or code.strip()):
        raise SeoRefused("A script needs its address or its code.")
    if src.startswith("http://"):
        raise SeoRefused("A script is loaded over https.")
    if len(code) > 20000:
        raise SeoRefused("A script's code is at most 20,000 characters; give its address instead.")
    if kind == "meta" and not (attrs.get("name") or attrs.get("property")):
        raise SeoRefused("A meta tag needs its name.")
    if kind == "link" and not (attrs.get("rel") and attrs.get("href")):
        raise SeoRefused("A link tag needs its rel and href.")
    envs = [e for e in raw.get("environments") or ["production"] if e in ("production", "test")] or ["production"]
    tid = re.sub(r"[^a-z0-9-]+", "-", str(raw.get("id") or f"tag-{n}").lower()).strip("-")[:60] or f"tag-{n}"
    out: dict[str, Any] = {"id": tid, "kind": kind, "attrs": attrs, "environments": envs,
                           "enabled": raw.get("enabled") is not False}
    if src:
        out["src"] = src
    if code:
        out["code"] = code
    return out


def clean(ask: dict, doc: dict) -> dict:
    """The Blueprint's `seo` from what was typed, refused in the owner's words where it cannot be."""
    from services.blueprint.seo import SCHEMA_TYPES, _live_pages
    known = {str(p["id"]) for p in _live_pages(doc)}
    out: dict[str, Any] = {}
    template = " ".join(str(ask.get("titleTemplate") or "").split())
    if template:
        if "%s" not in template:
            raise SeoRefused("The title shape needs %s where each page's own title goes, like \"%s · My App\".")
        out["titleTemplate"] = template[:120]
    description = " ".join(str(ask.get("description") or "").split())
    if len(description) > 320:
        raise SeoRefused("The description is at most 320 characters; search engines show about 155.")
    if description:
        out["description"] = description
    if ask.get("keywords"):
        out["keywords"] = _words(ask["keywords"])
    for key, what in (("image", "The shared picture"), ("favicon", "The tab icon")):
        if ask.get(key):
            out[key] = _address(ask[key], what)
    if ask.get("siteUrl"):
        out["siteUrl"] = _site(ask["siteUrl"])
    out["index"] = ask.get("index") is not False
    ver = ask.get("verification") or {}
    verification: dict[str, Any] = {}
    for key in ("google", "bing", "yandex"):
        text = str(ver.get(key) or "").strip()
        # A pasted whole tag gives its content.
        m = re.search(r'content\s*=\s*["\']([^"\']+)["\']', text)
        text = (m.group(1) if m else text)[:200]
        if text:
            verification[key] = text
    other = [{"name": str(o.get("name") or "").strip()[:100], "content": str(o.get("content") or "").strip()[:500]}
             for o in ver.get("other") or [] if isinstance(o, dict) and str(o.get("name") or "").strip()]
    if other:
        verification["other"] = other[:20]
    if verification:
        out["verification"] = verification
    tags = [_head_tag(t, i + 1) for i, t in enumerate(ask.get("headTags") or []) if isinstance(t, dict)]
    if len(tags) > 30:
        raise SeoRefused("An app carries at most 30 head tags.")
    if len({t["id"] for t in tags}) != len(tags):
        raise SeoRefused("Two head tags have the same name.")
    if tags:
        out["headTags"] = tags
    fields = {str(p["id"]): _record_fields(doc, p) for p in _live_pages(doc)}
    pages = [p for p in (_page(r, known, SCHEMA_TYPES, fields) for r in ask.get("pages") or [] if isinstance(r, dict)) if p]
    if pages:
        out["pages"] = pages
    return out


def save(output_dir: str | Path, ask: dict, *, asked: str = "App settings → SEO") -> dict:
    from services.blueprint.seo import project_seo
    from services.blueprint.service import BlueprintInvalid
    svc = _load(output_dir)
    new = clean(ask, svc.doc)
    if new == (svc.doc.get("seo") or {}) or (not svc.doc.get("seo") and new == {"index": True}):
        return {"said": "Nothing changed.", "edited_paths": [], **view(output_dir)}
    before = svc.snapshot()
    svc.doc["seo"] = new
    try:
        svc.validate()
    except BlueprintInvalid as exc:
        raise SeoRefused(f"These settings do not fit the Blueprint: {exc}") from exc
    said = "Search and sharing settings saved" + ("" if new["index"] else "; the live app is kept out of search") + "."
    svc.commit(user_request=asked, smith_interpretation=said, before=before, affected=[])
    root = _app_root(output_dir)
    files = list(project_seo(svc.doc, root).get("files") or []) if root is not None else []
    return {"said": said, "edited_paths": files, **view(output_dir)}


__all__ = ["SeoRefused", "clean", "save", "view"]
