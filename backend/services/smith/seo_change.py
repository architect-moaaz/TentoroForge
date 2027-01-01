"""How the application appears in search is Smith's to change too.

"Keep the app out of Google", "title the Products page 'All products'", "the
description of the home page is 'Fresh food, delivered'", "titles look like
'%s | Corner Shop'", "the Google verification code is abc123", "add Google
Analytics G-ABC123". The same settings App settings → SEO writes
(`services.app_seo`): one Blueprint version, projected into the app.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from services.llm_client import tell

logger = logging.getLogger(__name__)

VERBS = ("edit_seo",)

_QUOTED = r"[\"“'‘]([^\"”'’]{1,320})[\"”'’]"
_URL = r"(https?://[^\s\"'”’]+)"


def _envelope(applied: bool, *, reason: str = "", diff: str = "", paths: list[str] | None = None,
              options: list[str] | None = None, **more: Any) -> dict:
    return {"applied": applied, "reason": reason, "diff_summary": diff,
            "edited_paths": list(paths or []), "options": list(options or []), **more}


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9/]", "", str(text or "").lower())


def _page_named(doc: dict, text: str) -> dict | None:
    """The page the words name ("the Products page", "/products"), the longest name first."""
    from services.blueprint.seo import _live_pages
    pages = _live_pages(doc)
    low = text.lower()
    for p in sorted(pages, key=lambda p: -len(str(p.get("name") or ""))):
        name = str(p.get("name") or "").lower()
        if name and re.search(rf"\b{re.escape(name)}\b(?:\s+page|\s+screen)?", low):
            return p
    m = re.search(r"(?<![\w.])(/[a-z0-9\-/\[\]]*)", low)
    if m:
        return next((p for p in pages if _norm(p.get("route")) == _norm(m.group(1))), None)
    if re.search(r"\b(home|landing|front)\s*page\b", low):
        return next((p for p in pages if str(p.get("route") or "") == "/"), None)
    return None


def _analytics_tags(measurement: str) -> list[dict]:
    return [
        {"id": "google-analytics", "kind": "script", "src": f"https://www.googletagmanager.com/gtag/js?id={measurement}",
         "attrs": {}, "environments": ["production"], "enabled": True},
        {"id": "google-analytics-config", "kind": "script",
         "code": ("window.dataLayer = window.dataLayer || [];\nfunction gtag(){dataLayer.push(arguments);}\n"
                  f"gtag('js', new Date());\ngtag('config', '{measurement}');"),
         "attrs": {}, "environments": ["production"], "enabled": True},
    ]


def edit_seo(output_dir: str, *, change: str = "", reasoning: Any = None, **_: Any) -> dict:
    from services import app_seo
    from services.blueprint.seo import settings
    from services.blueprint.service import BlueprintService
    text = change or ""
    low = text.lower()
    svc = BlueprintService.load(output_dir=output_dir)
    ask = settings(svc.doc)
    pages = {str(p["page"]): dict(p) for p in ask.pop("pages")}
    said: list[str] = []
    page = _page_named(svc.doc, text)
    quoted = re.search(_QUOTED, text)
    url = re.search(_URL, text)
    out_of_search = re.search(r"\b(out of (search|google)|(don'?t|do not|stop|never) (let )?(search engines )?(index|list)|noindex|hide (it )?from (search|google))", low)
    into_search = re.search(r"\b(let (search engines|google) (index|list|find)|(index|list) it|in search results|show (it )?in (search|google))", low)

    if out_of_search or into_search:
        on = bool(into_search and not out_of_search)
        if page is not None and not re.search(r"\b(the|whole|entire) (app|site|application)\b", low):
            pages.setdefault(page["id"], {"page": page["id"]})["index"] = on
            said.append(f"{page.get('name')} is {'listed' if on else 'kept out of search'}")
        else:
            ask["index"] = on
            said.append("the live app is listed by search engines" if on else "the live app is kept out of search")
    m = re.search(r"\b(?:title|titles)\s+(?:shape|template|format|look like|should look like)\b[^\"“'‘]*" + _QUOTED, text, re.I)
    if m and "%s" in m.group(1):
        ask["titleTemplate"] = m.group(1)
        said.append(f"titles look like {m.group(1)!r}")
    elif re.search(r"\btitle", low) and quoted and page is not None:
        pages.setdefault(page["id"], {"page": page["id"]})["title"] = quoted.group(1)
        said.append(f"{page.get('name')} is titled {quoted.group(1)!r}")
    if re.search(r"\bdescription\b", low) and quoted:
        if page is not None:
            pages.setdefault(page["id"], {"page": page["id"]})["description"] = quoted.group(1)
            said.append(f"{page.get('name')}'s description is set")
        else:
            ask["description"] = quoted.group(1)
            said.append("the app's description is set")
    if re.search(r"\b(picture|image|card|preview)\b", low) and url:
        if page is not None:
            pages.setdefault(page["id"], {"page": page["id"]})["image"] = url.group(1)
            said.append(f"{page.get('name')} shows that picture when shared")
        else:
            ask["image"] = url.group(1)
            said.append("a shared link shows that picture")
    if re.search(r"\b(site|live)\s+(address|url)|\bcanonical (host|domain)", low) and url:
        ask["siteUrl"] = url.group(1)
        said.append(f"the live address is {url.group(1)}")
    for engine in ("google", "bing", "yandex"):
        vm = re.search(rf"\b{engine}\b[^.]*\bverif\w*\b[^.]*?(?:code|token|is|:)\s*[\"“'‘]?([A-Za-z0-9_\-]{{6,120}})", text, re.I)
        if vm:
            ask["verification"][engine] = vm.group(1)
            said.append(f"{engine.capitalize()} can confirm the site is yours")
    ga = re.search(r"\b(G-[A-Z0-9]{4,20})\b", text)
    if ga and re.search(r"analytics|gtag|tag manager", low):
        tags = [t for t in ask["headTags"] if not str(t.get("id", "")).startswith("google-analytics")]
        ask["headTags"] = tags + _analytics_tags(ga.group(1))
        said.append(f"Google Analytics ({ga.group(1)}) runs on the live app")
    if not said:
        return _envelope(False, reason=(
            "What should change? For example: \"keep the app out of search\", \"title the Products page 'All "
            "products'\", \"the app's description is 'Fresh food, delivered'\", \"titles look like '%s | Corner "
            "Shop'\", \"the Google verification code is abc123\", \"add Google Analytics G-ABC123\". "
            "All of it is also in App settings → SEO."),
            options=["Keep the app out of search", "Add Google Analytics", "Open App settings → SEO"])
    ask["pages"] = list(pages.values())
    try:
        out = app_seo.save(output_dir, ask, asked=change or "Smith: edit_seo")
    except app_seo.SeoRefused as exc:
        return _envelope(False, reason=str(exc))
    if out.get("said") == "Nothing changed.":
        return _envelope(True, diff="It already is: " + "; ".join(said) + ".")
    tell(reasoning, "; ".join(said).capitalize() + ".", "step")
    return _envelope(True, diff="Search and sharing: " + "; ".join(said) + ". The preview shows it now; the live app "
                     "with its next publish.", paths=out.get("edited_paths") or [])


def run(output_dir: str, verb: str, *, change: str = "", reasoning: Any = None) -> dict:
    if verb not in VERBS:
        return _envelope(False, reason=f"not an SEO verb: {verb}")
    try:
        return edit_seo(output_dir, change=change, reasoning=reasoning)
    except FileNotFoundError:
        return _envelope(False, reason="this project has no Blueprint yet.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[seo-change] %s failed", verb, exc_info=True)
        return _envelope(False, reason=f"{type(exc).__name__}: {str(exc)[:300]}")


__all__ = ["VERBS", "edit_seo", "run"]
