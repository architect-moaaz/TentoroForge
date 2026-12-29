"""Personal data never reaches the learning stream.

Scrubbing happens at the source, before an event is spooled: an error message, a
person's words, a stack trace or a payload keeps its shape (what kind of thing
it was, where it happened) and loses its values (who, which email, which card).

* **keys** that name personal data or secrets (email, phone, name, password,
  token, address, …) are dropped whatever their value;
* **text** has emails, phone numbers, long digit runs, card-like numbers, IP
  addresses, bearer tokens, API keys, JWTs and URL query strings replaced by a
  placeholder, and so do **names**: two or more capitalised words in a row
  ("Amina Haddad", "Gulf Care Group") and lists of capitalised items. Build
  findings quote an app's sample rows, and those read like real people and
  organisations;
* **size** is bounded: long strings are cut, deep or wide structures trimmed.

Placeholders are stable (`<email>`, `<phone>`, …) so two errors that differ only
in whose data they carried still group into one signature.
"""
from __future__ import annotations

import re
from typing import Any

MAX_TEXT = 2000
MAX_ITEMS = 50
MAX_DEPTH = 5

_SENSITIVE_KEY = re.compile(
    r"(e-?mail|phone|mobile|^name$|first_?name|last_?name|full_?name|surname|"
    r"password|passwd|secret|token|api_?key|apikey|authorization|cookie|session|"
    r"address|street|postcode|zip|ssn|national_?id|passport|iban|card|cvv|dob|birth)",
    re.I,
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt>"),
    (re.compile(r"\b(?:sk|pk|rk|xox[abp]|ghp|gho|github_pat|AKIA)[-_A-Za-z0-9]{12,}\b"), "<secret>"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 <secret>"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<email>"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "<number>"),
    (re.compile(r"(?<![\w.])\+?\d[\d ()-]{7,}\d(?![\w.])"), "<phone>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"(https?://[^\s?#\"']+)\?[^\s#\"']*"), r"\1?<query>"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "<hex>"),
    (re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}"), "<blob>"),
    # A list of three or more capitalised items: sample values, people, places.
    (re.compile(r"\b[A-Z][\w'’.&-]*(?:\s+[\w'’.&-]+){0,4}(?:\s*,\s*[A-Z][\w'’.&-]*(?:\s+[\w'’.&-]+){0,4}){2,}"),
     "<values>"),
    # Two or more capitalised words in a row, not opening a sentence: a name.
    (re.compile(r"(?:(?<=[a-z0-9,;:(\u2014\u2013-] )|(?<=[\"'“(]))"
                r"[A-Z][A-Za-z'’.-]*(?:\s+(?:al|el|bin|ibn|de|del|van|von|da|du|of|the|and|&|[-\u2014\u2013])?\s*"
                r"[A-Z][A-Za-z'’.-]*)+"), "<name>"),
]


def scrub_text(text: Any, *, limit: int = MAX_TEXT) -> str:
    """`text` with personal values replaced, cut to `limit` characters."""
    if text is None:
        return ""
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    if len(out) > limit:
        out = out[:limit] + "…"
    return out


def scrub(value: Any, *, depth: int = 0, limit: int = MAX_TEXT) -> Any:
    """A JSON-able copy of `value` with sensitive keys gone and text scrubbed."""
    if depth > MAX_DEPTH:
        return "<deep>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (key, item) in enumerate(value.items()):
            if i >= MAX_ITEMS:
                out["<more>"] = len(value) - MAX_ITEMS
                break
            name = str(key)
            if _SENSITIVE_KEY.search(name):
                continue
            out[name] = scrub(item, depth=depth + 1, limit=limit)
        return out
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        out_list = [scrub(v, depth=depth + 1, limit=limit) for v in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            out_list.append(f"<{len(items) - MAX_ITEMS} more>")
        return out_list
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    return scrub_text(value, limit=limit)
