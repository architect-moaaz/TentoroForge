"""What products like this one tend to look like — reference, never rules.

The design-system author chose a palette, faces and a style from nothing but
the description, and nearly every application came back with the same few
safe defaults. A curated catalogue of product types with the styles, palettes
and type pairings that suit them is vendored here already (`backend/skills/
ui-ux-pro-max`, MIT), but only the old pipeline read it, behind a flag.

This hands the design-system author the catalogue's rows for the product
types whose own keywords this application's words share. The rows are
offered as what such products tend to do, beside the Blueprint's order of
colour (the person's named colours, then a reference picture, then the
domain): they inform the choice, they never make it, and nothing here
checks the result against them.
"""
from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "skills" / "ui-ux-pro-max" / "data"

#: Product types offered, and rows of each kind per type.
TYPES = 2
ROWS = 3

_WORD = re.compile(r"[a-z][a-z0-9-]{2,}")
#: Words too common in product descriptions to say what kind of product it is.
_COMMON = frozenset({
    "app", "application", "the", "and", "for", "with", "that", "this", "their", "them", "they",
    "can", "will", "who", "from", "into", "each", "all", "manage", "management", "track", "tracking",
    "users", "user", "people", "system", "platform", "tool", "software", "data", "online", "web",
})


@lru_cache(maxsize=None)
def _rows(name: str) -> tuple[dict[str, str], ...]:
    path = DATA / name
    if not path.is_file():
        return ()
    with path.open(newline="", encoding="utf-8") as f:
        return tuple(dict(r) for r in csv.DictReader(f))


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _COMMON}


def _mine(doc: dict) -> set[str]:
    app = doc.get("application") or {}
    ref = doc.get("domainReference") or {}
    return _words(" ".join(str(x or "") for x in (
        app.get("name"), app.get("domain"), app.get("description"), ref.get("domain"), ref.get("subdomain"))))


def _ranked(rows: tuple[dict[str, str], ...], columns: tuple[str, ...], mine: set[str]) -> list[tuple[float, dict]]:
    """Rows by the words they share with `mine`, each word weighted by how
    rare it is among the rows (a word most rows carry says little)."""
    bags = [set().union(*(_words(r.get(c, "")) for c in columns)) for r in rows]
    df: dict[str, int] = {}
    for bag in bags:
        for w in bag:
            df[w] = df.get(w, 0) + 1
    scored = [(sum(1.0 / df[w] for w in mine & bag), i) for i, bag in enumerate(bags)]
    scored = [(s, i) for s, i in scored if s > 0]
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [(s, rows[i]) for s, i in scored]


def product_types(doc: dict) -> list[dict[str, str]]:
    """The catalogue's product types nearest this application's own words
    (its name, domain and description); a second only when it is nearly as
    near as the first; none when nothing is shared."""
    ranked = _ranked(_rows("products.csv"), ("Product Type", "Keywords"), _mine(doc))
    if not ranked:
        return []
    top = ranked[0][0]
    return [row for score, row in ranked[:TYPES] if score >= 0.75 * top]


def _for(name: str, column: str, types: list[str]) -> list[dict[str, str]]:
    wanted = [t.lower() for t in types]
    out = [r for r in _rows(name) if any(t in (r.get(column) or "").lower() for t in wanted)]
    return out[:ROWS]


def _line(row: dict[str, str], keys: tuple[str, ...]) -> str:
    return "; ".join(f"{k}: {row[k].strip()}" for k in keys if (row.get(k) or "").strip())


def reference_block(doc: dict) -> str:
    """The rows for this application's nearest product types, as reference;
    "" when the catalogue has nothing near it."""
    types = product_types(doc)
    if not types:
        return ""
    names = [t.get("Product Type", "") for t in types if t.get("Product Type")]
    lines = ["WHAT PRODUCTS LIKE THIS ONE TEND TO LOOK LIKE — reference from a curated catalogue "
             f"(nearest product types: {', '.join(names)}). It informs your choice and never makes it: "
             "the person's named colours and a reference picture still come first, and a product "
             "that should stand apart from its field may depart from all of it on purpose."]
    for t in types:
        lines.append("- " + _line(t, ("Product Type", "Primary Style Recommendation", "Secondary Styles",
                                      "Dashboard Style (if applicable)", "Color Palette Focus", "Key Considerations")))
    palettes = _for("colors.csv", "Product Type", names)
    if palettes:
        lines.append("Palettes such products use:")
        lines += ["- " + _line(r, ("Product Type", "Primary", "Secondary", "Accent", "Background", "Foreground", "Notes"))
                  for r in palettes]
    faces = [row for _, row in _ranked(_rows("typography.csv"), ("Best For", "Mood/Style Keywords"),
                                       _mine(doc) | _words(" ".join(names)))[:ROWS]]
    if faces:
        lines.append("Type pairings such products use:")
        lines += ["- " + _line(r, ("Font Pairing Name", "Heading Font", "Body Font", "Mood/Style Keywords"))
                  for r in faces]
    return "\n".join(lines)[:4000]


__all__ = ["product_types", "reference_block"]
