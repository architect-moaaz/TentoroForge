"""The same fault, recognised wherever it happens.

A signature is a short fingerprint of what went wrong with everything that
differs between two apps taken out: numbers, ids, quoted values, the names of
the app's own tables, columns, fields and files, line and column numbers, and
hashed bundle names. Two apps whose pages both read a column their database
does not have get the same signature, whatever the column is called.

The same normalising gives each pattern its **title**: the generalised words a
person reads ("column <name> does not exist"), which never carry an app's names
and so can stand at platform scope.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

# Quoted things, ids and numbers.
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'|`[^`]*`|“[^”]*”")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX = re.compile(r"\b(0x)?[0-9a-f]{8,}\b", re.I)
_NUM = re.compile(r"\b\d+(\.\d+)?\b")
_URL = re.compile(r"https?://\S+")
_PLACEHOLDER = re.compile(r"<[a-z]+>")
_MASK = re.compile(r"[•*]{3,}")
# An app's own names: `table.column`, and the word after column/relation/table/field/...
_DOTTED = re.compile(r"\b[A-Za-z_][\w$]*\.[A-Za-z_][\w$]*(\.[A-Za-z_][\w$]*)*\b")
_NAMED = re.compile(
    r"\b(column|relation|table|field|property|properties of|model|entity|index|constraint|"
    r"function|procedure|type|enum|key|route|page|module|component|variable|identifier|"
    r"argument|parameter|attribute|element|prop)\s+(?!does\b|is\b|are\b|of\b|not\b|in\b|for\b|to\b|<)"
    r"(?!(?:uuid|text|integer|int|bigint|json|jsonb|boolean|bool|date|timestamp|timestamptz|numeric|"
    r"number|string|undefined|null|object|array|function)\b)"
    r"([A-Za-z_][\w$-]*)",
    re.I,
)
#: Capitals that say what something is, kept; any other all-capital word is a name.
_KNOWN_CAPS = {
    "HTTP", "HTTPS", "JSON", "UUID", "HTML", "CSS", "API", "APIS", "SQL", "REST", "CRUD", "CSV", "PDF", "URL",
    "URLS", "NULL", "TRUE", "FALSE", "TODO", "UTC", "SMTP", "OAUTH", "SAML", "SSO", "JWT", "ID", "IDS", "UI",
    "UX", "AI", "MCP", "SDK", "DB", "PK", "FK", "ERD", "KPI", "SLA", "VAT", "GET", "POST", "PUT", "PATCH",
    "DELETE", "REQ", "PAGE", "ENTITY", "TASK", "OK", "AND", "OR", "NOT", "IN", "IS", "ON", "TS", "TSX", "JS",
    "PNG", "SVG", "XML", "YAML", "CTA", "FAQ", "OTP", "PIN", "SMS", "IP", "DNS", "TLS", "SSL", "WEB",
}
_CAPS = re.compile(r"\b[A-Z][A-Z0-9]{2,}\b")
_READING = re.compile(r"\((reading|evaluating)\s+[^)]*\)", re.I)
_PATH = re.compile(r"(?:[\w@.-]+/)+[\w@.-]+\.(?:tsx?|jsx?|mjs|cjs|py|prisma|sql|json|css)", re.I)
_SPACES = re.compile(r"\s+")

# Stack frames.
_LIBRARY = re.compile(r"node_modules|next/dist|react-dom|<anonymous>|^internal/|^node:", re.I)
_CHUNK = re.compile(r"[-.][0-9a-f]{6,}(?=\.)", re.I)


def generalise(text: Any, *, limit: int = 240) -> str:
    """Words a person reads, with every app-specific value replaced by a placeholder."""
    from services.learning.scrub import scrub_text

    out = scrub_text(str(text or ""), limit=4000)
    out = _URL.sub("<url>", out)
    out = _QUOTED.sub("<value>", out)
    out = _MASK.sub("<value>", out)
    out = _UUID.sub("<id>", out)
    out = _PATH.sub("<file>", out)
    out = _READING.sub("(reading <name>)", out)
    out = _DOTTED.sub("<name>", out)
    out = _NAMED.sub(lambda m: f"{m.group(1)} <name>", out)
    out = _CAPS.sub(lambda m: m.group(0) if m.group(0) in _KNOWN_CAPS else "<name>", out)
    out = _HEX.sub("<id>", out)
    out = _NUM.sub("<n>", out)
    out = _SPACES.sub(" ", out).strip()
    return out[:limit]


def _first_sentence(text: str) -> str:
    text = str(text or "").strip()
    for sep in ("\n", ". ", "; "):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text


def app_frames(stack: Any, *, keep: int = 3) -> list[str]:
    """The top frames that are the app's own code: `function@file` with line
    numbers and hashed chunk names gone. Library frames are skipped."""
    out: list[str] = []
    for line in str(stack or "").splitlines():
        line = line.strip()
        if not line.startswith("at "):
            continue
        body = line[3:].strip()
        if body.endswith(")") and " (" in body:
            fn, loc = body.split(" (", 1)
            loc = loc[:-1]
        else:
            fn, loc = "", body
        loc = re.sub(r"^(webpack-internal|webpack|file|https?):/+(\.?/)?", "", loc)
        loc = re.sub(r"^(?:localhost|[\w-]+(?:\.[\w-]+)+)(?::\d+)?/", "", loc)  # a host
        loc = re.sub(r"^_next/static/chunks/", "", loc)
        loc = re.sub(r":\d+(:\d+)?$", "", loc.split("?", 1)[0])
        if _LIBRARY.search(loc) or not loc:
            continue
        loc = _CHUNK.sub("", loc)
        loc = re.sub(r"\([^)]*\)/?", "", loc)  # route groups say nothing shared
        # The file's kind and place in the app, not its name: `app/<route>/page.tsx`.
        parts = loc.split("/")
        if len(parts) > 2:
            loc = "/".join([parts[0], "<route>", parts[-1]]) if parts[-1].startswith(("page.", "layout.", "route.")) \
                else "/".join([parts[0], "<file>"])
        fn = fn.split(".")[-1]
        fn = "" if re.match(r"^[A-Z]\w*$", fn) else fn  # a component's own name says nothing shared
        out.append(f"{fn}@{loc}" if fn else loc)
        if len(out) >= keep:
            break
    return out


_ANY_PLACEHOLDER = re.compile(r"<(?:value|values|name|id|n|file|url)>")


def _hash(*parts: Any) -> str:
    # Quoted or not, one value or a list: the same hole in the same sentence.
    text = " | ".join(_ANY_PLACEHOLDER.sub("_", str(p or "")).lower() for p in parts)
    return hashlib.sha1(_SPACES.sub(" ", text).encode("utf-8")).hexdigest()[:16]


def for_text(*parts: Any) -> str:
    """A signature from free text: each part generalised first."""
    return _hash(*(generalise(_first_sentence(str(p or "")), limit=160) for p in parts))


def for_runtime_error(kind: Any, message: Any, stack: Any = None) -> str:
    """Runtime errors group by kind, the generalised first line of the message,
    and the kind of file the app's top frame is in."""
    frames = app_frames(stack, keep=1)
    return _hash(str(kind or ""), generalise(_first_sentence(str(message or "")), limit=160),
                 frames[0] if frames else "")


def for_build(node: Any, how: Any, reason: Any) -> str:
    """Build repairs, failures and review findings group by the node's family
    (`page_code`, not `page_code:PAGE-12`), what happened and the reason's shape,
    or its generalised words when it has no known shape."""
    family = str(node or "").split(":", 1)[0]
    shape = shape_of(reason) if how and str(how).startswith(("repair", "unrepaired")) else "other"
    if shape != "other":
        return _hash(family, str(how or ""), shape)
    return _hash(family, str(how or ""), generalise(_first_sentence(str(reason or "")), limit=160))


# ── build findings ─────────────────────────────────────────────────────────

#: The observer's repair brief: a fixed opening, then one "- [Check] ids: words" line per finding.
_FINDING = re.compile(r"^\s*[-*•]\s*\[([^\]]{2,60})\]\s*(.*)$")
#: An unrepaired subject names its check without the bullet: "Navigation↔Page: words".
_BARE_FINDING = re.compile(r"^\s*\[?([A-Z][\w]*↔[\w]+)\]?\s*:?\s*(.+)$", re.S)
_IDS = re.compile(r"^(?:[A-Z]{2,12}-[\w-]+[:\s,]*)+")

#: What a finding says is wrong, in shapes that hold across apps (most specific first).
_SHAPES: list[tuple[str, re.Pattern[str]]] = [
    ("is not reachable", re.compile(r"not reachable|unreachable|no (?:link|navigation|menu entry) to", re.I)),
    ("has no place to do it", re.compile(
        r"no (?:page|view|screen|route|way|corresponding|primaryTask|action|workflow|process|form)\b|"
        r"nowhere|cannot be (?:done|reached|performed)", re.I)),
    ("is never set or shown", re.compile(r"\bnever\b", re.I)),
    ("leaves out what was asked", re.compile(
        r"omit|missing|lacks?\b|leaves out|does not (?:include|show|specify|list|display|cover|capture|record|carry)|"
        r"no (?:field|column|filter|status|count|total|date)\b|only (?:specifies|lists|shows|includes)", re.I)),
    ("is duplicated", re.compile(r"duplicat|twice|more than once", re.I)),
    ("names something not defined", re.compile(
        r"unknown|undefined|not defined|not declared|does not exist|no such|invalid reference|refers to|"
        r"does not appear|not (?:found|present) (?:in|among)|no \w+ with that (?:id|name)", re.I)),
    ("contradicts another part", re.compile(r"conflict|contradict|inconsistent|mismatch|disagree", re.I)),
    ("sample data does not fit", re.compile(r"sample values?|seed|sample rows?", re.I)),
]


def findings(reason: Any) -> list[tuple[str, str]]:
    """The observer's findings in a repair brief: (check, words) for each, ids taken off."""
    out: list[tuple[str, str]] = []
    for line in str(reason or "").splitlines():
        m = _FINDING.match(line)
        if m:
            out.append((m.group(1).strip(), _IDS.sub("", m.group(2).strip())))
    if not out:
        m = _BARE_FINDING.match(str(reason or ""))
        if m:
            out.append((m.group(1).strip(), _IDS.sub("", m.group(2).strip())))
    return out


def shape_of(text: Any) -> str:
    for name, pattern in _SHAPES:
        if pattern.search(str(text or "")):
            return name
    return "other"


def for_finding(node: Any, check: str, text: Any) -> str:
    """A finding groups by the node's family, the check that found it, and its shape;
    findings of no known shape group by their generalised words."""
    family = str(node or "").split(":", 1)[0]
    shape = shape_of(text)
    if shape == "other":
        return _hash(family, check, generalise(_first_sentence(str(text or "")), limit=120))
    return _hash(family, check, shape)


def title_for(kind: str, payload: dict[str, Any], node: Any = None) -> str:
    """The pattern's title: what went wrong, generalised."""
    if kind == "iteration" and payload.get("need"):
        from services.learning import needs

        need = needs.get(str(payload["need"]))
        return f"Asked for after the build: {need.question[:-1].lower() if need else payload['need']}"
    family = str(node or "").split(":", 1)[0]
    check, shape = payload.get("check"), payload.get("shape")
    if shape and shape != "other":
        lead = ": ".join(x for x in (family, check) if x)
        return f"{lead}: {shape}" if lead else shape
    words = (payload.get("message") or payload.get("reason") or payload.get("critic")
             or payload.get("error") or payload.get("why") or "")
    text = generalise(_first_sentence(str(words)), limit=140)
    if not text:
        text = kind
    return f"{family}: {text}" if family and not kind.startswith("runtime.") else text
