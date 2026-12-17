"""TAKING AN APP'S PUBLIC FACE ONTO ANOTHER WEBSITE (App settings → Embeds).

Two ways, per app and per side (Test or Production):

* An `<iframe>` of one of the app's public pages. The page is the app's own,
  served from its own address, so nothing secret is involved.
* A WordPress plugin for one of the app's data feeds (`/api/feeds/<name>`).
  A feed answers only a signed-in person or a key made in Forge
  (`services.deploy.app_keys`), so the plugin calls it from the WordPress
  server with a key the site's owner pastes into the plugin's settings. The
  key is never in the zip: this module is never given one, and the platform
  keeps none to give.

There is no script-tag embed of a feed: a feed needs a key, and a script runs
in the visitor's browser, where any key it carried could be read by anyone.

A FEED is a route the app carries at `src/app/api/feeds/<name>/route.ts`. Its
parameters are read from the route itself: the `GET /api/feeds/<name>?a=&b=`
line of its opening comment, and every `searchParams.get("…")` it makes.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).resolve().parents[2] / "templates" / "embeds" / "wordpress-feed"
VERSION = "1.0.0"
SIDES = ("test", "production")
#: Parameters a board drives itself rather than offering as a filter.
PAGING = ("q", "page", "limit", "id")


# --------------------------------------------------------------------------- #
# What the app has: public pages and feeds
# --------------------------------------------------------------------------- #


def app_dir(output_dir: str | None) -> Path | None:
    if not output_dir:
        return None
    nested = Path(output_dir) / "app"
    return nested if (nested / "src").is_dir() else Path(output_dir)


def _blueprint(output_dir: str | None) -> dict[str, Any]:
    if not output_dir:
        return {}
    try:
        doc = json.loads((Path(output_dir) / ".forge" / "blueprint" / "current.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def public_pages(output_dir: str | None) -> list[dict[str, Any]]:
    """The pages a signed-out visitor may open, from the app's definition, with
    the parts of their address a person fills in (`/jobs/[id]` → `id`)."""
    out, seen = [], set()
    for page in _blueprint(output_dir).get("pages") or []:
        if not isinstance(page, dict) or str(page.get("access") or "") != "public":
            continue
        route = str(page.get("route") or "").strip()
        if not route.startswith("/") or route in seen:
            continue
        seen.add(route)
        out.append({"id": str(page.get("id") or ""), "name": str(page.get("name") or route), "route": route,
                    "params": re.findall(r"\[\.{0,3}([A-Za-z0-9_]+)\]", route)})
    return sorted(out, key=lambda p: (bool(p["params"]), p["route"]))


_USAGE = re.compile(r"GET\s+/api/feeds/([A-Za-z0-9_-]+)\?([^\s*]+)")
_GET = re.compile(r"searchParams\.get\(\s*[\"'`]([A-Za-z0-9_]+)[\"'`]\s*\)")
_LOOP = re.compile(r"for\s*\(\s*const\s+(\w+)\s+of\s+\[([^\]]*)\][^)]*\)\s*\{[^}]*?searchParams\.get\(\s*\1\s*\)", re.DOTALL)


def _summary(source: str) -> str:
    """The first sentence of the route's opening comment."""
    m = re.match(r"\s*/\*\*?(.*?)\*/", source, re.DOTALL)
    if not m:
        return ""
    lines = [re.sub(r"^\s*\*\s?", "", ln).strip() for ln in m.group(1).splitlines()]
    text = " ".join(ln for ln in lines if ln).split("  ")[0]
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return first[:200]


def feed_params(name: str, source: str) -> list[str]:
    """A feed's query parameters, in the order its route names them."""
    found: list[str] = []

    def add(p: str) -> None:
        if p and p not in found:
            found.append(p)

    for feed, query in _USAGE.findall(source):
        if feed == name:
            for part in query.split("&"):
                add(part.split("=", 1)[0])
    for _var, items in _LOOP.findall(source):
        for p in re.findall(r"[\"'`]([A-Za-z0-9_]+)[\"'`]", items):
            add(p)
    for p in _GET.findall(source):
        add(p)
    return found


def feeds(output_dir: str | None) -> list[dict[str, Any]]:
    """The app's data feeds: one per `src/app/api/feeds/<name>/route.ts`."""
    root = app_dir(output_dir)
    if root is None:
        return []
    out = []
    for route in sorted((root / "src" / "app" / "api" / "feeds").glob("*/route.ts")):
        name = route.parent.name
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            continue
        try:
            source = route.read_text("utf-8")
        except OSError:
            continue
        params = feed_params(name, source)
        out.append({"name": name, "path": f"/api/feeds/{name}", "summary": _summary(source), "params": params,
                    "filters": [p for p in params if p not in PAGING],
                    "search": "q" in params, "paging": "page" in params and "limit" in params,
                    "layout": default_layout(source)})
    return out


def accent(output_dir: str | None) -> str:
    """The app's own primary colour where its definition names one in hex."""
    colors = (_blueprint(output_dir).get("designSystem") or {}).get("colors") or {}
    value = str(colors.get("primary") or "") if isinstance(colors, dict) else ""
    return value if re.fullmatch(r"#[0-9a-fA-F]{3,8}", value) else "#2557d6"


# --------------------------------------------------------------------------- #
# The WordPress plugin
# --------------------------------------------------------------------------- #


class EmbedRefused(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def slugify(text: str) -> str:
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", text.lower())).strip("-")


def php(value: Any) -> str:
    """A Python value as a PHP literal. Strings go in single quotes, where only
    a backslash and a single quote mean anything."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if isinstance(value, (list, tuple)):
        return "array(" + ", ".join(php(v) for v in value) + ")"
    if isinstance(value, dict):
        return "array(" + ", ".join(f"{php(str(k))} => {php(v)}" for k, v in value.items()) + ")"
    raise TypeError(f"no PHP literal for {type(value).__name__}")


def _header(text: str) -> str:
    """A plugin header line: one line, nothing that could end the comment."""
    text = re.sub(r"<\?(?:php)?|\?>", "", str(text))
    return re.sub(r"\s+", " ", text).replace("*/", "* /").strip()[:200]


def _quoted(text: str) -> str:
    """Text that sits inside single quotes in the template."""
    return php(_header(text))[1:-1]


def default_layout(source: str = "") -> dict[str, str]:
    """What a card shows until someone changes it: a title, a description and a
    link, by the field names the feed's route writes (`title:`, `url:` …). The
    person changes it in Forge before downloading, or later in WordPress, where
    "Test connection" lists every field the feed sends."""
    def has(name: str) -> bool:
        return re.search(rf"(?<![\w.]){name}\s*:", source) is not None
    title = next((f"{{{n}}}" for n in ("title", "name", "label") if has(n)), "{id}")
    return {"title": title, "subtitle": "", "facts": "",
            "description": next((n for n in ("description", "summary") if has(n)), ""),
            "tags": next((n for n in ("tags",) if has(n)), ""), "link": "url" if has("url") else "", "footer": ""}


def _layout(given: dict[str, Any] | None, feed: dict[str, Any]) -> dict[str, str]:
    layout = dict(feed.get("layout") or default_layout())
    for k in layout:
        if given and isinstance(given.get(k), str):
            text = given[k][:2000]
            layout[k] = text if k in ("facts", "footer") else re.sub(r"\s+", " ", text).strip()
    return layout


def wordpress_plugin(*, app_name: str, short_id: str, feed: dict[str, Any], environment: str, site: str,
                     author: str = "", layout: dict[str, Any] | None = None, menus: list[str] | None = None,
                     button: str = "", accent_color: str = "#2557d6") -> tuple[str, bytes]:
    """A WordPress plugin for one feed of one app on one side, as `(filename,
    zip bytes)`. It is given no key and takes none: the site's owner pastes the
    key into the plugin's settings."""
    if environment not in SIDES:
        raise EmbedRefused("Choose Test or Production.")
    if not re.match(r"^https?://[^\s/'\"]+", site or ""):
        raise EmbedRefused("This side of the app has no address yet. Publish it there first.", 409)
    app_name = _header(app_name) or short_id
    name = str(feed["name"])
    items = name.replace("-", " ").replace("_", " ").strip().lower() or "items"
    item = items[:-1] if items.endswith("s") and len(items) > 3 else items
    slug = slugify(f"{app_name} {name}")[:60].strip("-") or f"forge-{short_id}-{name}"
    if not slug[0].isalpha():
        slug = "forge-" + slug
    if environment == "test":
        slug += "-test"
    prefix = slug.replace("-", "_")
    words = [w for w in slug.split("-") if w]
    query = ("".join(w[0] for w in words)[:6] or "ff") + "_"
    side = "Test" if environment == "test" else "Production"
    title = f"{app_name} {items}" + (" (Test)" if environment == "test" else "")
    menu = f"{app_name} {items}"
    params = [p for p in feed.get("params") or [] if re.fullmatch(r"[A-Za-z0-9_]+", p)]
    filters = [p for p in params if p not in PAGING]
    chosen_menus = [m for m in (menus if menus is not None else filters[:1]) if m in filters]
    config = {
        "app": app_name, "feed": name, "item": item, "items": items, "path": f"/api/feeds/{name}",
        "side": environment, "site": site.rstrip("/"), "params": params, "menus": chosen_menus,
        "button": _header(button)[:40] or "Open", "layout": _layout(layout, feed),
    }
    tokens = {
        "__FF_NAME__": _header(title),
        "__FF_DESCRIPTION__": _header(f"Shows {items} from {app_name} ({side}) on this site: a board "
                                      f"([{prefix}]) and a sidebar widget. The API key stays on this server."),
        "__FF_AUTHOR__": _header(author or app_name),
        "__FF_VERSION__": VERSION,
        "__FF_CONST__": prefix.upper(),
        "__FF_PREFIX__": prefix,
        "__FF_SHORTCODE__": prefix,
        "__FF_SLUG__": slug,
        "__FF_CLASS__": "Forge_Feed_" + "".join(w.capitalize() for w in words) + "_Widget",
        "__FF_QUERY__": query,
        "__FF_MENU__": _quoted(menu),
        "__FF_ACCENT__": accent_color if re.fullmatch(r"#[0-9a-fA-F]{3,8}", accent_color) else "#2557d6",
        "__FF_APP__": app_name, "__FF_ITEMS__": items, "__FF_SIDE__": side, "__FF_SITE__": config["site"],
        "__FF_PATH__": config["path"], "__FF_WIDGET__": f"{app_name}: latest {items}",
        "__FF_FILTER_HELP__": (f"Filters (fixed selection): {', '.join(p.lower() for p in filters)}, as in "
                               f"[{prefix} {filters[0].lower()}=\"…\"]." if filters else ""),
    }

    def render(text: str) -> str:
        text = text.replace("__FF_CONFIG__", "\0CONFIG\0")
        for token, value in tokens.items():
            text = text.replace(token, value)
        left = re.findall(r"__FF_[A-Z][A-Z_]*?__", text)
        if left:
            raise RuntimeError(f"plugin template tokens left unfilled: {sorted(set(left))}")
        # The config goes in last, so nothing typed into the layout is read as a token.
        return text.replace("\0CONFIG\0", php(config))

    files = {
        f"{slug}/{slug}.php": render((TEMPLATE / "plugin.php").read_text("utf-8")),
        f"{slug}/assets/{slug}.css": render((TEMPLATE / "assets" / "plugin.css").read_text("utf-8")),
        f"{slug}/readme.txt": render((TEMPLATE / "readme.txt").read_text("utf-8")),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in files.items():
            z.writestr(path, text)
    return f"{slug}.zip", buf.getvalue()
