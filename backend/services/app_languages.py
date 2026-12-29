"""App settings → Languages: which languages an application is shown in, and its words in each.

`product.locale` is the language the interface is written in and
`product.languages` the others a person can switch it to (`languages.py`).
Until this, only Smith could change them, by asking; and only an app drawn
from a design had a table of its words in another language (`product.words`).

THE WORDS ARE EVERY TEXT THE APP SHOWS, read from the app as it is: its pages,
its frame, its sign-in screen and the platform parts it carries (each `.tsx`
under `app/src`, through the same TypeScript reading the drawn screens use,
`drawn/words.mjs`), the labels of its schema-rendered screens and menus
(`src/schemas/*.json`) and the values of its choice fields. A page written
in several languages already says its own (`t({ en, ar })`): THE PAGE'S OWN
WINS. The table fills only what a page does not say itself, so a page's words
never change under it (review of #98: an app's older table disagreed with its
pages' Arabic in 847 places). Those words are shown read-only, and a save or a
spreadsheet that sets one is told it was skipped; a page's own words change
where the page is written (ask Smith).

ONE TABLE FOR EVERY APP. `product.words[tag]` — `{text as shown: the same
text in tag}` — is projected to `public/words/<tag>.json`, and the frame's
`DrawnWords` shows each text of the page in the chosen language from it
(`@/sdk/i18n`), so a menu label or the sign-in button is translated the same
way a drawn heading is. A word that is not in the table is shown as it is.

The AI fills only words with no translation at all: what a person typed into
the table, or a page says itself, is never replaced.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Languages besides the primary one an app may be shown in.
MAX_LANGUAGES = 12
#: Words changed in one save, and the longest translation kept.
MAX_CHANGES = 10_000
MAX_TEXT = 2_000
#: The longest spreadsheet read back (characters).
MAX_SHEET = 8_000_000

_TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z]{4})?(-(?:[A-Za-z]{2}|\d{3}))?$")
#: Keys of a schema-rendered screen or menu whose values a person reads.
_SHOWN_KEYS = frozenset({"label", "title", "placeholder", "heading", "subtitle", "description", "emptyText",
                         "emptyMessage", "submitLabel", "helpText", "caption", "hint", "buttonLabel"})
#: Under `app/src`, what is not a screen: tests, server routes, generated stand-ins.
_SKIP_PARTS = frozenset({"node_modules", ".next", "__tests__", "api"})
_SCRIPT = Path(__file__).parent / "drawn" / "words.mjs"


class LanguagesRefused(ValueError):
    """What was asked cannot be done, said in words. `status` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Tags
# --------------------------------------------------------------------------- #

def tidy_tag(raw: Any) -> str:
    """A BCP-47 tag as the app writes it — `pt-BR`, `zh-Hant`, `ar` — or ""
    when it is not one."""
    text = str(raw or "").strip().replace("_", "-")
    if not _TAG.match(text):
        return ""
    parts = text.split("-")
    out = [parts[0].lower()]
    for p in parts[1:]:
        out.append(p.title() if len(p) == 4 else p.upper())
    return "-".join(out)


def _rows(tags: list[str]) -> list[dict[str, str]]:
    from services.blueprint.languages import _rtl, base
    return [{"tag": t, "dir": "rtl" if base(t) in _rtl() else "ltr"} for t in tags]


# --------------------------------------------------------------------------- #
# The Blueprint
# --------------------------------------------------------------------------- #

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_LOCK = threading.Lock()


def app_lock(output_dir: str | Path) -> threading.RLock:
    """One lock per app for every write of its languages and words: the
    settings' saves, the spreadsheet and the AI translation's merge
    (`smith/translate.py`). Each holds it from its Blueprint load to its
    commit, so none writes back a copy another changed in between. Smith's
    other changes and a kit's edits do not take it."""
    key = str(Path(output_dir).resolve())
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(key, threading.RLock())


def _locked(fn):
    import functools

    @functools.wraps(fn)
    def run(output_dir, *args, **kwargs):
        with app_lock(output_dir):
            return fn(output_dir, *args, **kwargs)
    return run

def _load(output_dir: str | Path | None):
    from services.blueprint.service import BlueprintService
    if not output_dir:
        raise LanguagesRefused("This app has not been built yet.", 409)
    try:
        return BlueprintService.load(output_dir=str(output_dir))
    except FileNotFoundError as exc:
        raise LanguagesRefused("This app has no Blueprint yet.", 409) from exc


def _app_root(output_dir: str | Path) -> Path | None:
    root = Path(output_dir) / "app"
    return root if root.is_dir() else None


def _project(doc: dict, output_dir: str | Path, *, fonts: bool = False) -> list[str]:
    """What the app reads of its languages, written now: the preview shows
    it at once, a published app with its next publish."""
    root = _app_root(output_dir)
    if root is None:
        return []
    from services.blueprint.languages import project_languages
    files = list(project_languages(doc, root).get("files") or [])
    if fonts:
        # Only the faces the languages' scripts need: the rest of tokens.css is the design's, left as it is
        # (review of #98: this rewrote the whole file, and an older app's headings changed with a language).
        from services.blueprint.languages import project_script_fonts
        files += project_script_fonts(doc, root)
    return files


def _table(doc: dict, tag: str) -> dict[str, str]:
    """The word table for `tag`, each word under the text the page shows: one
    kept under a code (`&apos;`) from before the reader decoded them is listed,
    saved and sent under its decoded text (`languages.respelled`)."""
    from services.blueprint.languages import base, respelled
    words = (doc.get("product") or {}).get("words") or {}
    if tag in words:
        return respelled(dict(words[tag] or {}))
    return respelled(dict(next((v for k, v in words.items() if base(k) == base(tag)), None) or {}))


# --------------------------------------------------------------------------- #
# The words the app shows
# --------------------------------------------------------------------------- #

_FRAME_PARTS = ("src/components/PublicPage", "src/components/PublicNav", "src/components/Drawn", "src/components/drawn/",
                "src/components/AppNavigator", "src/components/BrandMark")


def _where(rel: str) -> str:
    """Where a file's words show, said for a person: the page's address, the
    sign-in screen, the menu and frame, or the app's built-in parts."""
    parts = rel.split("/")
    if rel.startswith("src/app/"):
        route: list[str] = []
        for p in parts[2:-1]:
            if p in ("parts", "components") or p.startswith("_"):
                break                       # a page's own pieces show on the page
            if not (p.startswith("(") and p.endswith(")")):
                route.append(p)
        if not route:
            # The home page, else the root layout and the frame's own files.
            return "Home" if parts[-1] in ("page.tsx", "view.tsx", "page.jsx") else "Menu and frame"
        if route[0] in ("login", "signup", "reset-password", "sign-in", "sign-up"):
            return "Sign-in"
        return "/" + "/".join(route)
    if rel.startswith(_FRAME_PARTS):
        return "Menu and frame"
    if rel.startswith("src/sdk/auth"):
        return "Sign-in"
    return "Built-in parts"


def _codes(root: Path | None) -> list[tuple[str, str, str]]:
    """`(where, code, kind)` for every screen file of the app's tree, and every
    other `.ts` file that marks a text to be shown later (`toShow("…")`, a
    server page's problem or a route's reason: `@/sdk/words`)."""
    out: list[tuple[str, str, str]] = []
    if root is None or not (root / "src").is_dir():
        return out
    for path in sorted((root / "src").rglob("*")):
        if path.suffix not in (".tsx", ".jsx", ".ts") or path.name.endswith(".d.ts") or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = set(rel.split("/")[:-1])
        # A route's reasons are shown too (a set-password link that expired): its `.ts` is read for what it marks.
        skip = _SKIP_PARTS - {"api"} if path.suffix == ".ts" else _SKIP_PARTS
        if parts & skip or ".test." in path.name or ".spec." in path.name:
            continue
        try:
            code = path.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if path.suffix == ".ts":
            if "toShow(" in code:
                out.append(("Messages from the server" if "api" in parts else _where(rel), code, "ts"))
        else:
            out.append((_where(rel), code, "tsx"))
    return out


def _blueprint_codes(doc: dict) -> list[tuple[str, str, str]]:
    """The coded pages as the Blueprint holds them, for an app with no tree yet."""
    out: list[tuple[str, str, str]] = []
    for row in doc.get("pageCode") or []:
        if isinstance(row, dict) and not row.get("deleted"):
            where = str(row.get("route") or row.get("page") or "Screens")
            out += [(where, str(row[k]), "tsx" if k == "view" else "ts") for k in ("view", "load") if row.get(k)]
    return out


def _read(codes: list[tuple[str, str, str]]) -> list[tuple[str, list[str], list[dict]]]:
    if not codes:
        return []
    items = [{"id": str(i), "code": c, "kind": k} for i, (_w, c, k) in enumerate(codes)]
    try:
        done = subprocess.run(["node", str(_SCRIPT), "--said"], input=json.dumps(items), capture_output=True,
                              text=True, check=True, cwd=str(_SCRIPT.parent), timeout=180)
        got = json.loads(done.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        # The reader not running is said as it is, not a server error: words, the sheet and the AI all need it.
        raise LanguagesRefused(_unread(exc), 503) from exc
    return [(codes[int(i)][0], list(v.get("words") or []), list(v.get("said") or []))
            for i, v in got.items() if isinstance(v, dict)]


def _unread(exc: Exception) -> str:
    """Why the words reader did not answer, in a sentence: Node's own error line when it has one."""
    said = ""
    if isinstance(exc, subprocess.CalledProcessError):
        said = next((ln.strip() for ln in (exc.stderr or "").splitlines() if "Error" in ln), "")
    elif isinstance(exc, subprocess.TimeoutExpired):
        said = "it took longer than 3 minutes"
    elif isinstance(exc, FileNotFoundError):
        said = "Node.js is not installed where Forge runs"
    else:
        said = type(exc).__name__
    return f"The app's words could not be read: the words reader did not run ({said[:300]})."


def _schema_words(root: Path | None) -> list[tuple[str, str]]:
    """`(where, text)` from the schema-rendered screens and the menu."""
    if root is None:
        return []
    out: list[tuple[str, str]] = []

    def walk(node: Any, where: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in _SHOWN_KEYS and isinstance(v, str):
                    out.append((where, v))
                else:
                    walk(v, where)
        elif isinstance(node, list):
            for v in node:
                walk(v, where)

    for path in sorted((root / "src" / "schemas").glob("*.json")) if (root / "src" / "schemas").is_dir() else []:
        try:
            body = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        walk(body, "Menu and frame" if path.stem in ("shell", "nav-flow", "navigation") else f"/{path.stem}")
    return out


def _menu_words(doc: dict) -> list[str]:
    """The public menu's names (`projection.public_nav`, written to `src/contracts/public-nav.ts`
    as data the frame shows): from the Blueprint, as the projection names them."""
    try:
        from services.blueprint.projection import public_nav
        return [str(i.get("label") or "") for i in public_nav(doc).get("items") or []]
    except Exception:  # noqa: BLE001 — a Blueprint the menu cannot be read from lists the rest
        logger.warning("[languages] the public menu's names could not be read", exc_info=True)
        return []


def _choice_words(doc: dict) -> list[str]:
    data = doc.get("data") or {}
    out: list[str] = []
    for entity in (data.get("entities") if isinstance(data, dict) else data) or []:
        for field in (entity or {}).get("fields") or []:
            out += [v for v in (field or {}).get("enumValues") or [] if isinstance(v, str)]
    return out


_SCANNED: dict[str, tuple[tuple, dict]] = {}
_SCAN_LOCK = threading.Lock()


def _fingerprint(doc: dict, root: Path | None) -> tuple:
    newest, count = 0.0, 0
    if root is not None and (root / "src").is_dir():
        for path in (root / "src").rglob("*"):
            if path.suffix in (".tsx", ".jsx", ".json", ".ts"):
                count += 1
                try:
                    newest = max(newest, path.stat().st_mtime)
                except OSError:
                    pass
    seen = {k: doc.get(k) for k in ("data", "drawnViews", "pageCode")}
    # The primary language decides which of a t()'s texts is the app's own, and a new reader reads differently.
    seen["locale"] = (doc.get("product") or {}).get("locale")
    return (newest, count, hashlib.sha1(json.dumps(seen, sort_keys=True, default=str).encode()).hexdigest(), _reader())


def _reader() -> str:
    try:
        return hashlib.sha1(str(_SCRIPT).encode() + _SCRIPT.read_bytes() + Path(__file__).read_bytes()).hexdigest()
    except OSError:
        return ""


def _kept(output_dir: str | Path) -> Path:
    """Where the last read of an app's words is kept between restarts: beside its Blueprint. Reading every word
    of a large app takes seconds (some 18,000 words, about 12 s), and it was kept only in each worker's memory,
    so every worker paid it again after every restart (review of #98). Under `.forge/cache/`, which a download of
    the project leaves out (`self_host.exported`): it is the platform's to rebuild, not the app's."""
    return Path(output_dir) / ".forge" / "cache" / "languages-words-read.json"


def _from_disk(output_dir: str | Path, mark: tuple) -> dict | None:
    try:
        kept = json.loads(_kept(output_dir).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(kept, dict) or kept.get("mark") != list(mark):
        return None
    return {"words": kept.get("words") or {}, "said": kept.get("said") or {}, "plain": frozenset(kept.get("plain") or [])}


def _to_disk(output_dir: str | Path, mark: tuple, out: dict) -> None:
    path = _kept(output_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({"mark": list(mark), "words": out["words"], "said": out["said"],
                                   "plain": sorted(out["plain"])}, ensure_ascii=False), "utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("[languages] the read of %s's words was not kept on disk", output_dir, exc_info=True)


def scan(output_dir: str | Path, doc: dict) -> dict:
    """`{"words": {text: [where…]}, "said": {base language: {text: translation}},
    "plain": {text…}}` — every text the app shows in its own language, what its
    pages say in the others, and which texts are also shown somewhere as they
    are (not through a page's own `t({...})`). Read again only when the app's
    files or Blueprint changed."""
    from services.blueprint.languages import base, languages
    from services.drawn.words import squeeze

    root = _app_root(output_dir)
    key = str(Path(output_dir).resolve())
    mark = _fingerprint(doc, root)
    with _SCAN_LOCK:
        hit = _SCANNED.get(key)
        if hit and hit[0] == mark:
            return hit[1]
    kept = _from_disk(output_dir, mark)
    if kept is not None:
        with _SCAN_LOCK:
            _SCANNED[key] = (mark, kept)
        return kept
    primary = base(languages(doc)[0])
    words: dict[str, list[str]] = {}
    said: dict[str, dict[str, str]] = {}
    plain: set[str] = set()

    def add(text: Any, where: str, *, as_is: bool = True) -> None:
        t = squeeze(text)
        if not t or not re.search(r"[^\W\d_]", t):
            return
        if as_is:
            plain.add(t)
        places = words.setdefault(t, [])
        if where not in places and len(places) < 4:
            places.append(where)

    codes = _codes(root)
    if not codes:
        # No tree to read: the drawn design's words (`drawn/words.py`), and the coded pages as written.
        from services.drawn import words as drawn
        if any(isinstance(v, dict) for v in doc.get("drawnViews") or []):
            for w in drawn.shown_words(doc):
                add(w, "Screens")
        codes = _blueprint_codes(doc)
    for where, found, objects in _read(codes):
        for w in found:
            add(w, where)
        for obj in objects:
            own = next((v for k, v in obj.items() if base(k) == primary), None)
            if not own:
                continue
            add(own, where, as_is=False)
            for k, v in obj.items():
                if base(k) != primary and v:
                    said.setdefault(base(k), {}).setdefault(squeeze(own), v)
    for where, text in _schema_words(root):
        add(text, where)
    for text in _choice_words(doc):
        add(text, "Choices")
    for text in _menu_words(doc):
        add(text, "Menu and frame")
    out = {"words": dict(sorted(words.items(), key=lambda kv: kv[0].lower())), "said": said,
           "plain": frozenset(plain)}
    with _SCAN_LOCK:
        _SCANNED[key] = (mark, out)
    _to_disk(output_dir, mark, out)
    return out


def page_owned(seen: dict, tag: str) -> dict[str, str]:
    """`{text: the page's own translation}` for the words that are ONLY ever
    shown through a page's own `t({...})` — the page's own wins there, and the
    table changes nothing. A word one page translates itself and another shows
    as it is ("Save" in a `t()` and on a plain button) is not: the table is
    what translates it where it is plain (review of #98)."""
    from services.blueprint.languages import base
    plain = seen.get("plain") or frozenset()
    return {w: v for w, v in (seen["said"].get(base(tag)) or {}).items() if w not in plain}


def untranslated(output_dir: str | Path, doc: dict, tag: str) -> list[str]:
    """The words the app shows that have no translation into `tag` — none in
    the table, and not said by the page itself wherever they show."""
    seen = scan(output_dir, doc)
    have = _table(doc, tag)
    own = page_owned(seen, tag)
    return [w for w in seen["words"] if w not in have and w not in own]


# --------------------------------------------------------------------------- #
# What the settings show and change
# --------------------------------------------------------------------------- #

def view(output_dir: str | Path) -> dict:
    """The languages, primary first, each with how many words it lacks."""
    from services.blueprint.languages import languages
    svc = _load(output_dir)
    tags = languages(svc.doc)
    rows = _rows(tags)
    try:
        seen = scan(output_dir, svc.doc)
        total = len(seen["words"])
        missing = {t: len(untranslated(output_dir, svc.doc, t)) for t in tags[1:]}
        problem = ""
    except Exception as exc:  # noqa: BLE001 — the languages are still shown
        logger.warning("[languages] the app's words could not be read for %s", output_dir, exc_info=True)
        problem = str(exc) if isinstance(exc, LanguagesRefused) else f"The app's words could not be read ({type(exc).__name__})."
        total, missing = 0, {}
    return {"primary": rows[0], "languages": rows[1:], "max": MAX_LANGUAGES,
            "words": {"total": total, "missing": missing}, "problem": problem,
            "job": job(output_dir)}


@_locked
def set_languages(output_dir: str | Path, primary: str, others: list[str], *, asked: str = "App settings → Languages") -> dict:
    """The language the app is written in and the ones it can be switched to:
    one version, projected."""
    from services.blueprint.languages import base
    from services.blueprint.service import BlueprintInvalid
    first = tidy_tag(primary)
    if not first:
        raise LanguagesRefused(f"{primary!r} is not a language tag (like en, ar, fr or pt-BR).")
    rest: list[str] = []
    for raw in others or []:
        tag = tidy_tag(raw)
        if not tag:
            raise LanguagesRefused(f"{raw!r} is not a language tag (like en, ar, fr or pt-BR).")
        if base(tag) == base(first) or tag in rest:
            continue
        if any(base(t) == base(tag) for t in rest):
            raise LanguagesRefused(f"{tag} and another variety of the same language are both listed; an app is "
                                   "shown in one variety of each language.")
        rest.append(tag)
    if len(rest) > MAX_LANGUAGES:
        raise LanguagesRefused(f"An app can be shown in at most {MAX_LANGUAGES} languages besides its own.")
    svc = _load(output_dir)
    prod = svc.doc.setdefault("product", {})
    was_first, was_rest = str(prod.get("locale") or "en"), list(prod.get("languages") or [])
    if first == was_first and rest == was_rest:
        return {"said": "Nothing changed.", "edited_paths": [], **view(output_dir)}
    before = svc.snapshot()
    prod["locale"], prod["languages"] = first, rest
    try:
        svc.validate()
    except BlueprintInvalid as exc:
        raise LanguagesRefused(f"These languages do not fit the Blueprint: {exc}") from exc
    said = f"Written in {first}" + (f"; can also be shown in {', '.join(rest)}." if rest else "; one language.")
    svc.commit(user_request=asked, smith_interpretation=said, before=before, affected=[])
    files = _project(svc.doc, output_dir, fonts=True)
    root = _app_root(output_dir)
    for gone in set(was_rest) - set(rest):
        if root is not None and (root / "public" / "words" / f"{gone}.json").is_file():
            (root / "public" / "words" / f"{gone}.json").unlink()
            files.append(f"public/words/{gone}.json")
    return {"said": said, "edited_paths": files, **view(output_dir)}


def _other(svc: Any, tag: str) -> str:
    from services.blueprint.languages import base, languages
    shown = languages(svc.doc)
    hit = next((t for t in shown[1:] if t == tag), None) or next((t for t in shown[1:] if base(t) == base(tag)), None)
    if hit is None:
        raise LanguagesRefused(f"{tag} is not one of the languages this app can be switched to"
                               + (f" ({', '.join(shown[1:])})." if shown[1:] else "; it is shown in one language."), 404)
    return hit


def words(output_dir: str | Path, tag: str) -> dict:
    """Every word the app shows, with its translation into `tag`: the table's
    (`text`) and the page's own (`page`). `shared`: some pages say it in their
    own words and others show it as it is, so the table's is what those show."""
    from services.blueprint.languages import base, languages
    svc = _load(output_dir)
    tag = _other(svc, tag)
    seen = scan(output_dir, svc.doc)
    table = _table(svc.doc, tag)
    said = seen["said"].get(base(tag)) or {}
    owned = page_owned(seen, tag)
    rows = [{"source": w, "where": where, "text": table.get(w, ""), "page": said.get(w, ""),
             **({"shared": True} if w in said and w not in owned else {})}
            for w, where in seen["words"].items()]
    # A translation kept for a word the app no longer shows stays in the table, said apart.
    kept = [{"source": w, "where": [], "text": t, "page": "", "gone": True}
            for w, t in sorted(table.items()) if w not in seen["words"]]
    missing = sum(1 for r in rows if not r["text"] and (not r["page"] or r.get("shared")))
    return {"tag": tag, "primary": languages(svc.doc)[0], "rows": rows + kept, "total": len(rows), "missing": missing}


@_locked
def set_words(output_dir: str | Path, tag: str, changes: dict[str, str], *, asked: str = "App settings → Languages") -> dict:
    """Translations into `tag`, as typed: a text sets one, "" removes it.
    One version for the lot, projected."""
    from services.drawn.words import squeeze
    if not isinstance(changes, dict) or not changes:
        raise LanguagesRefused("Nothing to save.")
    if len(changes) > MAX_CHANGES:
        raise LanguagesRefused(f"At most {MAX_CHANGES} words can be saved at once.")
    svc = _load(output_dir)
    tag = _other(svc, tag)
    table = _table(svc.doc, tag)
    own = page_owned(scan(output_dir, svc.doc), tag)
    from services.blueprint.languages import keeps_places
    set_n = removed = skipped = misplaced = 0
    for raw, text in changes.items():
        source = squeeze(raw)
        if not source:
            continue
        text = squeeze(text)
        if len(text) > MAX_TEXT:
            raise LanguagesRefused(f"A translation is longer than {MAX_TEXT} characters: {source[:40]!r}.")
        if text and not keeps_places(source, text):
            # "If {email} has …" said without `{email}` would not be shown (`<Sentence>`): not saved.
            misplaced += 1
            continue
        if text and source in own:
            # The page says this itself, and the page's own wins: saved, it would change nothing shown.
            if text != own[source]:
                skipped += 1
            continue
        if text:
            if table.get(source) != text:
                table[source] = text
                set_n += 1
        elif source in table:
            del table[source]
            removed += 1
    left = (f" {skipped} word{'s' if skipped != 1 else ''} the page translates itself {'were' if skipped != 1 else 'was'} "
            "skipped: change those by asking Smith to edit the page.") if skipped else ""
    if misplaced:
        left += (f" {misplaced} translation{'s' if misplaced != 1 else ''} {'were' if misplaced != 1 else 'was'} not saved: "
                 "a translation keeps each {…} of its sentence as it is, where the value goes in its own language.")
    if not set_n and not removed:
        return {"said": ("Nothing changed." + left).strip(), "saved": 0, "removed": 0, "skipped": skipped, "version": None}
    before = svc.snapshot()
    all_words = svc.doc.setdefault("product", {}).setdefault("words", {})
    for k in [k for k in all_words if k != tag and k.split("-")[0].lower() == tag.split("-")[0].lower()]:
        del all_words[k]    # one table per language, under the tag the app uses
    all_words[tag] = dict(sorted(table.items()))
    svc.validate()
    said = f"{set_n} {tag} translation{'s' if set_n != 1 else ''} saved" + (f", {removed} removed" if removed else "") + "."
    record = svc.commit(user_request=asked, smith_interpretation=said, before=before, affected=[])
    _project(svc.doc, output_dir)
    return {"said": said + left, "saved": set_n, "removed": removed, "skipped": skipped,
            "version": int(record["version"])}


# --------------------------------------------------------------------------- #
# The spreadsheet
# --------------------------------------------------------------------------- #

def sheet(output_dir: str | Path) -> tuple[str, str]:
    """`(file name, CSV)` — one row per word, one column per language, the
    places it shows last. Opens in Excel and Google Sheets (UTF-8 with a BOM)."""
    from services.blueprint.languages import base, languages
    svc = _load(output_dir)
    tags = languages(svc.doc)
    seen = scan(output_dir, svc.doc)
    tables = {t: _table(svc.doc, t) for t in tags[1:]}
    own = {t: page_owned(seen, t) for t in tags[1:]}
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow([*tags, "Where it shows"])
    for w, where in seen["words"].items():
        out.writerow([w, *[own[t].get(w) or tables[t].get(w) or "" for t in tags[1:]], "; ".join(where)])
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", str((svc.doc.get("application") or {}).get("name") or "app")).strip("-") or "app"
    return f"{name}-words.csv", "\ufeff" + buf.getvalue()


@_locked
def read_sheet(output_dir: str | Path, text: str, *, asked: str = "App settings → Languages (spreadsheet)") -> dict:
    """A spreadsheet as `sheet` writes it, read back: each filled cell that
    differs becomes the word's translation. Empty cells change nothing, rows
    for words the app does not show are skipped, and every language is one
    version."""
    from services.blueprint.languages import base, languages
    from services.drawn.words import squeeze
    if len(text or "") > MAX_SHEET:
        raise LanguagesRefused("The spreadsheet is too large to read.", 413)
    svc = _load(output_dir)
    tags = languages(svc.doc)
    rows = list(csv.reader(io.StringIO((text or "").lstrip("\ufeff"))))
    if not rows:
        raise LanguagesRefused("The spreadsheet is empty.")
    head = [tidy_tag(h) or str(h).strip() for h in rows[0]]
    try:
        src = next(i for i, h in enumerate(head) if h and base(h) == base(tags[0]))
    except StopIteration:
        raise LanguagesRefused(f"The first row must name the languages, with a column for {tags[0]}, the language "
                               "the app is written in — as the downloaded spreadsheet has.") from None
    cols = {i: next((t for t in tags[1:] if base(t) == base(h)), None) for i, h in enumerate(head) if i != src}
    cols = {i: t for i, t in cols.items() if t}
    if not cols:
        raise LanguagesRefused("No column names a language this app can be switched to (" + ", ".join(tags[1:]) + ").")
    known = set(scan(output_dir, svc.doc)["words"])
    changes: dict[str, dict[str, str]] = {t: {} for t in cols.values()}
    skipped = 0
    for row in rows[1:]:
        if src >= len(row) or not squeeze(row[src]):
            continue
        source = squeeze(row[src])
        if source not in known:
            skipped += 1
            continue
        for i, t in cols.items():
            cell = squeeze(row[i]) if i < len(row) else ""
            if cell:
                changes[t][source] = cell
    saved = pages = 0
    for t, ch in changes.items():
        table = _table(svc.doc, t)
        ch = {k: v for k, v in ch.items() if table.get(k) != v}
        if ch:
            out = set_words(output_dir, t, ch, asked=asked)
            saved += out["saved"]
            pages += out.get("skipped") or 0
    return {"said": f"{saved} translation{'s' if saved != 1 else ''} read from the spreadsheet"
                    + (f"; {skipped} row{'s' if skipped != 1 else ''} for words the app does not show were skipped" if skipped else "")
                    + (f"; {pages} word{'s' if pages != 1 else ''} the page translates itself {'were' if pages != 1 else 'was'} "
                       "skipped (ask Smith to edit the page)" if pages else "")
                    + ".", "saved": saved, "skipped": skipped, "pageOwn": pages, "languages": sorted(set(cols.values()))}


# --------------------------------------------------------------------------- #
# Translated by the AI, in the background
# --------------------------------------------------------------------------- #

_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def job(output_dir: str | Path) -> dict | None:
    with _JOBS_LOCK:
        j = _JOBS.get(str(Path(output_dir).resolve()))
        return dict(j) if j else None


def start_translation(output_dir: str | Path, tag: str = "", *, by: str = "", client: Any = None,
                      wait: bool = False) -> dict:
    """The words with no translation, translated by the AI into `tag` (every
    other language when empty), in the background. One at a time per app."""
    from services.blueprint.languages import languages
    svc = _load(output_dir)
    tags = [_other(svc, tag)] if tag else languages(svc.doc)[1:]
    if not tags:
        raise LanguagesRefused("The app is shown in one language. Add another language first.")
    counts = {t: len(untranslated(output_dir, svc.doc, t)) for t in tags}
    if not any(counts.values()):
        raise LanguagesRefused("Every word already has a translation into " + ", ".join(tags) + ".")
    key = str(Path(output_dir).resolve())
    with _JOBS_LOCK:
        if (_JOBS.get(key) or {}).get("state") == "running":
            raise LanguagesRefused("A translation is already running for this app.", 409)
        _JOBS[key] = {"state": "running", "languages": tags, "words": sum(counts.values()), "counts": counts,
                      "started": time.time(), "by": by, "said": ""}

    def run() -> None:
        from services.smith.translate import translate_words
        said: list[str] = []
        problems: list[str] = []
        for t in tags:
            if not counts[t]:
                continue
            try:
                out = translate_words(str(output_dir), t, client=client)
            except Exception as exc:  # noqa: BLE001 — said in the settings, not raised into a thread
                logger.warning("[languages] translation into %s failed for %s", t, output_dir, exc_info=True)
                problems.append(f"{t}: {type(exc).__name__}: {str(exc)[:200]}")
                continue
            if out.get("applied"):
                said.append(str(out.get("said") or ""))
            if out.get("finding"):
                problems.append(f"{t}: {out['finding']}")
        with _JOBS_LOCK:
            _JOBS[key].update(state="done" if said else "failed", said=" ".join(said) or "; ".join(problems),
                              problem="; ".join(problems), ended=time.time())

    worker = threading.Thread(target=run, name=f"translate-{Path(output_dir).name}", daemon=True)
    worker.start()
    if wait:
        worker.join()
    return job(output_dir) or {}


__all__ = ["LanguagesRefused", "MAX_LANGUAGES", "app_lock", "page_owned", "tidy_tag", "scan", "untranslated", "view", "set_languages",
           "words", "set_words", "sheet", "read_sheet", "job", "start_translation"]
