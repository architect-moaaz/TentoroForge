"""Verify & fix on PART of an app: one path, or one screen, instead of everything.

`choices(doc)` is what a person can pick from: the paths (the flows the App Map draws, each of which is one journey) and the screens
(every live page with a route). `parse(message, doc)` reads a verify message that names some of them:

    Verify only the paths: Move a task; Edit a task
    Verify only the screens: /boards; /account

and says what to run: the journeys to walk (`only`, by slug) and the pages to open (`routes`). A screen also runs the paths that pass
through it, because the page check alone does not press the buttons a journey presses. A name that matches nothing is returned in
`unknown`, so the chat can say so and run nothing rather than run the wrong thing.

Read-only and deterministic: no model, nothing written.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from services.journey_verifier.blueprint_journeys import _slug

_PATHS = re.compile(r"only\s+the\s+paths?\s*[:\-]\s*(.+)", re.IGNORECASE | re.DOTALL)
_SCREENS = re.compile(r"only\s+the\s+screens?\s*[:\-]\s*(.+)", re.IGNORECASE | re.DOTALL)


@dataclass
class Scope:
    """What a narrowed verify runs."""
    only: list[str] = field(default_factory=list)       # journey slugs to walk
    routes: list[str] = field(default_factory=list)     # pages to open
    paths: list[str] = field(default_factory=list)      # the names, as the person sees them
    screens: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)    # asked for, matched nothing
    suggest: list[str] = field(default_factory=list)    # messages that would run the closest names ("Verify only the paths: X")

    @property
    def pages(self) -> bool:
        """The page check runs only when a screen was asked for: a path is proved by its journey."""
        return bool(self.routes)


def _live(rows: Any) -> list[dict]:
    return [r for r in rows or [] if isinstance(r, dict)
            and str(r.get("status") or "").upper() not in ("DEPRECATED", "SUPERSEDED", "REMOVED")]


def _flows(doc: dict) -> list[dict]:
    return [f for f in _live(doc.get("flows")) if f.get("steps")]


def choices(doc: dict) -> dict:
    """`{paths: [{slug, name, role, screens}], screens: [{id, route, name}]}`: everything a person can narrow a run to."""
    pages = {str(p.get("id")): p for p in _live(doc.get("pages")) if p.get("id") and p.get("route")}
    roles = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in _live(doc.get("roles"))}
    paths = []
    for f in _flows(doc):
        name = str(f.get("name") or f.get("id") or "")
        touched = []
        for st in f["steps"]:
            route = str((pages.get(str(st.get("page"))) or {}).get("route") or "")
            if route and route not in touched:
                touched.append(route)
        paths.append({"slug": _slug(name), "name": name, "role": roles.get(str(f.get("role") or ""), ""), "screens": touched})
    screens = [{"id": pid, "route": str(p.get("route")), "name": str(p.get("name") or p.get("route"))}
               for pid, p in pages.items()]
    return {"paths": paths, "screens": screens}


def _names(text: str) -> list[str]:
    """The names in "A; B; C." (a full stop at the end of the message is not part of the last name)."""
    return [n.strip().strip(".").strip() for n in re.split(r";|\n", text) if n.strip().strip(".").strip()]


#: "verify only", "test one flow", "verify only the paths:" ... a person who wants SOME of the app but named nothing.
#: The existing scope chips ("Verify only the critical journeys.", "Verify only the current page: /x") are not these.
_WANTS_LIST = re.compile(
    r"^\s*(?:verify|test|check)\s+only\s*[.:!?]?\s*$"
    r"|^\s*(?:verify|test|check)\s+(?:only\s+)?(?:just\s+)?(?:one|a\s+single|a\s+particular|some|single)\s+"
    r"(?:path|flow|screen|page|journey|module)s?\s*[.:!?]?\s*$"
    r"|^\s*(?:verify|test|check)\s+only\s+the\s+(?:paths?|flows?|screens?)\s*[.:\-]?\s*$"
    r"|^\s*pick\s+what\s+to\s+verify\s*[.!]?\s*$",
    re.IGNORECASE)


def wants_list(message: str) -> bool:
    """True when the message asks to verify part of the app but names nothing: the answer is the list to pick from."""
    return bool(_WANTS_LIST.match(message or ""))


def parse(message: str, doc: dict) -> Scope | None:
    """The scope a message names, or None when it names no path or screen."""
    text = message or ""
    # "Verify only the paths: A; B. Verify only the screens: /x" is one message with two parts.
    parts = re.split(r"(?i)\.?\s*verify\s+(?=only\s+the\s+(?:paths?|screens?))", text)
    wanted_paths: list[str] = []
    wanted_screens: list[str] = []
    for part in parts:
        if m := _PATHS.search(part):
            wanted_paths += _names(m.group(1))
        elif m := _SCREENS.search(part):
            wanted_screens += _names(m.group(1))
    if not wanted_paths and not wanted_screens:
        return None

    have = choices(doc)
    by_name = {}
    for p in have["paths"]:
        by_name[p["name"].lower()] = p
        by_name.setdefault(p["slug"], p)
    by_route = {s["route"]: s for s in have["screens"]}
    by_screen_name = {s["name"].lower(): s for s in have["screens"]}

    scope = Scope()
    path_names = [p["name"] for p in have["paths"]]
    screen_names = [s["name"] for s in have["screens"]] + [s["route"] for s in have["screens"]]

    def suggest(word: str, names: list[str], kind: str) -> None:
        """A typo is offered back as the closest names, never run: "Update Profil" -> "Update Profile"."""
        lower = {n.lower(): n for n in names}
        for hit in difflib.get_close_matches(word.lower(), list(lower), n=2, cutoff=0.6):
            msg = f"Verify only the {kind}: {lower[hit]}"
            if msg not in scope.suggest:
                scope.suggest.append(msg)

    for w in wanted_paths:
        p = by_name.get(w.lower()) or by_name.get(_slug(w))
        if p is None:
            scope.unknown.append(w)
            suggest(w, path_names, "paths")
        elif p["slug"] not in scope.only:
            scope.only.append(p["slug"])
            scope.paths.append(p["name"])
    for w in wanted_screens:
        s = by_route.get(w if w.startswith("/") else "/" + w) or by_screen_name.get(w.lower())
        if s is None:
            scope.unknown.append(w)
            suggest(w, screen_names, "screens")
            continue
        if s["route"] not in scope.routes:
            scope.routes.append(s["route"])
            scope.screens.append(s["name"])
        for p in have["paths"]:                     # the paths that pass through the screen are walked too
            if s["route"] in p["screens"] and p["slug"] not in scope.only:
                scope.only.append(p["slug"])
    return scope


__all__ = ["Scope", "choices", "parse", "wants_list"]
