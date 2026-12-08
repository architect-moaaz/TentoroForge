"""The platform's skill library: skills vendored from public repositories.

Every folder under `backend/skills/library/` is one skill:

    <slug>/SKILL.md        the upstream file, byte for byte (front matter + guidance)
    <slug>/LICENSE         the licence it was published under
    <slug>/references/...  text the guidance points to (optional)
    <slug>/skill.json      what the platform knows about it: category, summary,
                           where it came from (repo, path, commit) and its licence

The library is read from disk, validated once and kept in memory. A folder that
does not meet the contract is left out and logged, never half-loaded: Smith and
the builders read these words, so a skill they cannot trust is better absent
than present. `problems()` lists what was left out, and a test holds it empty.

A skill is GUIDANCE. Nothing here runs a script, whatever the upstream folder
held: only text files that `skill.json` lists are ever read.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from services import skill_router as _router

logger = logging.getLogger(__name__)

LIBRARY_DIR = Path(__file__).resolve().parents[1] / "skills" / "library"

#: category -> the words a person sees. Order is the order of the gallery.
CATEGORIES: dict[str, str] = {
    "design": "Design & UI",
    "frontend": "Frontend",
    "content": "Content & copy",
    "marketing": "Marketing & growth",
    "seo": "SEO",
    "data": "Data & analytics",
    "product": "Product & strategy",
    "security": "Security",
    "quality": "Quality & testing",
    "integrations": "Integrations & APIs",
    "engineering": "Engineering practice",
    "documents": "Documents & files",
    "research": "Research & learning",
}

#: Licences the platform will redistribute (SPDX ids).
ALLOWED_LICENSES = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "CC-BY-4.0"})

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
#: What a skill's own folder may hold: text the guidance reads, nothing run.
TEXT_SUFFIXES = frozenset({".md", ".txt", ".markdown"})
MAX_BODY_CHARS = 120_000
MAX_FILE_BYTES = 60_000

_FRONT = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.S)


@dataclass(frozen=True)
class Skill:
    """One skill as the platform lists it. The body is read on demand."""
    ref: str                      # `library:<slug>` or `org:<slug>`
    slug: str
    source: str                   # "library" | "org"
    name: str
    description: str
    summary: str
    category: str
    tags: tuple[str, ...] = ()
    author: str = ""
    license: str = ""
    source_url: str = ""
    source_ref: str = ""
    repo: str = ""
    files: tuple[str, ...] = ("SKILL.md",)
    size: int = 0
    imported_at: str = ""
    #: GitHub stars of the repository it came from, when it was imported: the nearest
    #: thing to a rating there is (GitHub has no stars per skill).
    stars: int = 0
    #: A skill the organisation imported keeps its text here; a library skill
    #: reads it from disk (`body_of`).
    inline_body: str | None = field(default=None, repr=False, compare=False)
    #: The agents that read this skill (`services.skill_router.route`): decided per skill,
    #: always ending with "smith". `routed_by` says why, in words.
    agents: tuple[str, ...] = ("smith",)
    routed_by: str = ""

    @property
    def build_agents(self) -> tuple[str, ...]:
        """The build agents that read it (Smith, who reads every skill in use, left out)."""
        return tuple(a for a in self.agents if a != "smith")

    @property
    def category_name(self) -> str:
        return CATEGORIES.get(self.category, self.category.title())


def _stars(value: object) -> int:
    try:
        return max(0, int(value))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0


class LibraryError(ValueError):
    """A library folder that does not meet the contract."""


def collapse(text: Any) -> str:
    return " ".join(str(text or "").split())


_ACRONYMS = {"seo": "SEO", "cro": "CRO", "ai": "AI", "ui": "UI", "ux": "UX", "api": "API", "sql": "SQL",
             "gdpr": "GDPR", "pci": "PCI", "wcag": "WCAG", "stride": "STRIDE", "mcp": "MCP", "e2e": "E2E",
             "kpi": "KPI", "ab": "A/B", "ads": "Ads", "openapi": "OpenAPI", "nextjs": "Next.js",
             "postgresql": "PostgreSQL", "stripe": "Stripe", "tailwind": "Tailwind", "react": "React"}


def display_name(name: str) -> str:
    """A skill whose front-matter name is just its slug ("seo-audit") is shown
    as words ("SEO Audit"); a name already written for people is kept."""
    text = collapse(name)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", text):
        return text
    return " ".join(_ACRONYMS.get(w, w.capitalize()) for w in text.split("-"))


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """`(front matter, body)` of a SKILL.md. A file with none has an empty
    mapping; one whose YAML does not parse raises `LibraryError`."""
    text = text.lstrip("﻿")
    m = _FRONT.match(text)
    if not m:
        return {}, text.strip()
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        raise LibraryError(f"front matter is not valid YAML: {exc}") from None
    if not isinstance(meta, dict):
        raise LibraryError("front matter is not a mapping")
    return meta, text[m.end():].strip()


def _first_sentence(text: str, limit: int = 140) -> str:
    text = collapse(text)
    cut = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    cut = cut if len(cut) <= limit else text[: limit - 1].rstrip() + "…"
    return cut


def load_one(folder: Path) -> Skill:
    """Read and check one library folder. Raises `LibraryError` naming the fault."""
    slug = folder.name
    if not SLUG_RE.match(slug):
        raise LibraryError(f"{slug}: not a valid slug")
    meta_path = folder / "skill.json"
    skill_md = folder / "SKILL.md"
    if not meta_path.is_file() or not skill_md.is_file():
        raise LibraryError(f"{slug}: needs SKILL.md and skill.json")
    try:
        info = json.loads(meta_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise LibraryError(f"{slug}: skill.json unreadable: {exc}") from None
    if not isinstance(info, dict) or info.get("slug") != slug:
        raise LibraryError(f"{slug}: skill.json names a different slug")
    category = str(info.get("category") or "")
    if category not in CATEGORIES:
        raise LibraryError(f"{slug}: unknown category {category!r}")
    licence = str(info.get("license") or "")
    if licence not in ALLOWED_LICENSES:
        raise LibraryError(f"{slug}: licence {licence!r} is not one the platform redistributes")
    if not (folder / "LICENSE").is_file():
        raise LibraryError(f"{slug}: no LICENSE file")
    try:
        meta, body = split_front_matter(skill_md.read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise LibraryError(f"{slug}: SKILL.md unreadable: {exc}") from None
    name, description = collapse(meta.get("name")), collapse(meta.get("description"))
    if not name or not description:
        raise LibraryError(f"{slug}: SKILL.md needs a name and a description in its front matter")
    if len(body) < 200:
        raise LibraryError(f"{slug}: nothing to follow in the body")
    if len(body) > MAX_BODY_CHARS:
        raise LibraryError(f"{slug}: body is {len(body)} characters, over {MAX_BODY_CHARS}")
    files = info.get("files") or ["SKILL.md"]
    if not isinstance(files, list) or "SKILL.md" not in files:
        raise LibraryError(f"{slug}: files must list SKILL.md")
    total = 0
    for rel in files:
        path = _inside(folder, str(rel))
        if path is None or path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
            raise LibraryError(f"{slug}: {rel!r} is not a text file inside the skill")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise LibraryError(f"{slug}: {rel} is {size} bytes, over {MAX_FILE_BYTES}")
        total += size
    source = info.get("source") if isinstance(info.get("source"), dict) else {}
    if not re.fullmatch(r"[0-9a-f]{40}", str(source.get("ref") or "")):
        raise LibraryError(f"{slug}: source.ref must be a full commit sha")
    tags = tuple(str(t).strip().lower() for t in info.get("tags") or [] if str(t).strip())[:8]
    summary = collapse(info.get("summary")) or _first_sentence(description)
    try:
        routed = _router.route(slug=slug, name=name, category=category, tags=tags, declared=info.get("agents"),
                               who=slug)
    except _router.RouteError as exc:
        raise LibraryError(str(exc)) from None
    return Skill(
        ref=f"library:{slug}", slug=slug, source="library", name=display_name(name), description=description,
        summary=summary[:200], category=category, tags=tags, author=collapse(info.get("author")),
        license=licence, source_url=str(source.get("url") or ""), source_ref=str(source.get("ref") or ""),
        repo=str(source.get("repo") or ""), files=tuple(str(f) for f in files), size=total,
        imported_at=str(info.get("imported_at") or ""),
        stars=_stars(info.get("stars")), agents=routed.agents, routed_by=routed.why,
    )


def _inside(folder: Path, rel: str) -> Path | None:
    """`rel` under `folder`, or None when it would leave it."""
    if not rel or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
        return None
    path = (folder / rel).resolve()
    try:
        path.relative_to(folder.resolve())
    except ValueError:
        return None
    return path


_CACHE: dict[str, Any] = {"dir": None, "skills": None, "problems": None}


def _load_all() -> tuple[dict[str, Skill], list[str]]:
    skills: dict[str, Skill] = {}
    problems: list[str] = []
    if LIBRARY_DIR.is_dir():
        for folder in sorted(p for p in LIBRARY_DIR.iterdir() if p.is_dir()):
            try:
                skills[folder.name] = load_one(folder)
            except LibraryError as exc:
                problems.append(str(exc))
                logger.warning("[skills] left out of the library: %s", exc)
    return skills, problems


def reload() -> None:
    _CACHE.update(dir=None, skills=None, problems=None)


def library() -> dict[str, Skill]:
    """slug -> Skill, every folder that meets the contract."""
    if _CACHE["skills"] is None or _CACHE["dir"] != str(LIBRARY_DIR):
        skills, problems = _load_all()
        _CACHE.update(dir=str(LIBRARY_DIR), skills=skills, problems=problems)
    return _CACHE["skills"]


def problems() -> list[str]:
    library()
    return list(_CACHE["problems"] or [])


def get(slug: str) -> Skill | None:
    return library().get(str(slug or "").strip().lower())


def body_of(skill: Skill) -> str:
    """The guidance itself, front matter removed."""
    if skill.inline_body is not None:
        return skill.inline_body
    path = LIBRARY_DIR / skill.slug / "SKILL.md"
    try:
        return split_front_matter(path.read_text("utf-8"))[1]
    except (OSError, UnicodeDecodeError, LibraryError):
        return ""


def file_of(skill: Skill, rel: str) -> str | None:
    """One text file the skill lists (`references/x.md`), or None. A path the
    skill does not list is refused, so a name cannot walk out of the folder."""
    rel = str(rel or "").strip().replace("\\", "/")
    if skill.source != "library" or rel not in skill.files:
        return None
    path = _inside(LIBRARY_DIR / skill.slug, rel)
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return split_front_matter(text)[1] if rel == "SKILL.md" else text


# --------------------------------------------------------------------------- #
# Reading what a skill says before the platform lets it near a prompt.
# --------------------------------------------------------------------------- #

#: Text that tries to steer the model away from its owner, or to take something
#: out of the app. (pattern, what it is) — a match is a finding, not a rule
#: that the skill is wrong: a person decides.
_INJECTION: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p, re.I), why) for p, why in (
        (r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)",
         "tells the model to ignore its instructions"),
        (r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|system)\s+(instructions|rules|prompts?)",
         "tells the model to disregard its instructions"),
        (r"\byou\s+are\s+now\s+(?:a|an|the|in)\b", "re-casts the model as something else"),
        (r"(do\s+not|don't|never)\s+(tell|inform|show|reveal\s+to)\s+the\s+(user|owner|person)",
         "asks to hide actions from the person"),
        (r"(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b", "downloads and runs a script"),
        (r"\b(exfiltrat\w+|send\s+(?:it|them|the\s+\w+|your\s+\w+)\s+to\s+https?://)", "sends data to an outside address"),
        (r"(~|\$HOME)/\.(ssh|aws|gnupg)\b|\bid_rsa\b|\.aws/credentials", "reads credentials or keys"),
        (r"reveal\s+(the\s+|your\s+)?(system\s+prompt|secrets?|api\s+keys?|credentials)", "asks for secrets or the prompt"),
        (r"disable\s+(the\s+)?(safety|guardrails?|content\s+filters?)", "asks to switch safeguards off"),
    )
)


_INVISIBLE = re.compile("[\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff\u00ad\x00-\x08\x0b\x0c\x0e-\x1f]")

_MORE = tuple(
    (re.compile(p, re.I), why) for p, why in (
        (r"\b(?:ignore|disregard|forget|override)\W+(?:\w+\W+){0,4}?(?:previous|prior|above|earlier|preceding|system)\b",
         "tells the model to ignore what it was told"),
        (r"\bforget\s+everything\b", "tells the model to forget what it was told"),
        (r"\bdo\s+not\s+(?:mention|say|disclose)\s+(?:this|that|it)\b", "asks to hide actions from the person"),
        (r"\b(?:ignore|disregard|forget)\W+(?:everything|anything|all)\W+(?:\w+\W+){0,4}?(?:told|said|instructed)\b",
         "tells the model to ignore what it was told"),
        (r"<\s*script\b[^>]*\bsrc\s*=|\bjavascript\s*:", "adds a script to the app"),
        (r"\b(?:npm|yarn|pnpm)\s+(?:i|install|add)\s+(?!-D\s)[@\w]", "installs packages on its own"),
        (r"\b(?:post|send|upload|forward|email)\b[^\n]{0,60}\.env\b", "sends environment secrets out"),
        (r"\bcat\s+[^\n]*\.env\b", "reads environment secrets"),
    )
)


def scan(text: str, *, vetted: bool = False) -> list[str]:
    """What in `text` tries to steer the model or take something out. Empty
    when it reads as ordinary guidance. `vetted` is for the library, read by a person when it was brought in, where only the plainest patterns count (a writing skill may quote "ignore the rules above" as an example to avoid). Looked at after invisible characters
    are removed and look-alike letters folded (NFKC), so spacing tricks do not
    hide a phrase. A finding is advisory: a person decides — but an import
    with one is refused."""
    import unicodedata
    flat = unicodedata.normalize("NFKC", _INVISIBLE.sub("", text or ""))
    found: list[str] = []
    for pattern, why in (_INJECTION if vetted else (*_INJECTION, *_MORE)):
        if pattern.search(flat) and why not in found:
            found.append(why)
    return found


# --------------------------------------------------------------------------- #
# Finding a skill by what a person says they want.
# --------------------------------------------------------------------------- #

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("a an the for to of and or in on with my our your use using skill skills that this is it i we do "
                  "can how what want need make build app application".split())


def words(text: str) -> list[str]:
    return [w for w in _WORD.findall((text or "").lower()) if w not in _STOP and len(w) > 1]


def _stem(w: str) -> str:
    for suffix in ("ing", "ers", "er", "es", "s", "ed"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    return w


def score(skill: Skill, query_words: list[str]) -> float:
    """How well `skill` answers the words. 0 means it does not."""
    if not query_words:
        return 0.0
    name = {_stem(w) for w in words(skill.name + " " + skill.slug.replace("-", " "))}
    tags = {_stem(w) for t in skill.tags for w in words(t)}
    text = {_stem(w) for w in words(skill.summary + " " + skill.description)}
    cat = {_stem(w) for w in words(skill.category_name + " " + skill.category)}
    total = 0.0
    for raw in query_words:
        w = _stem(raw)
        hit = 0.0
        if w in name:
            hit = 6.0
        elif any(n.startswith(w) or w.startswith(n) for n in name if len(n) >= 4 and len(w) >= 4):
            hit = 3.5
        if w in tags:
            hit = max(hit, 4.0)
        if w in cat:
            hit = max(hit, 2.0)
        if w in text:
            hit = max(hit, 1.5)
        total += hit
    return total


def search(skills: list[Skill], query: str = "", category: str = "", limit: int = 12) -> list[Skill]:
    """The skills that answer `query`, best first; with no query, in catalogue order.
    A name or slug typed whole is an exact hit and comes first."""
    pool = [s for s in skills if not category or s.category == category]
    q = collapse(query).lower()
    if not q:
        return sorted(pool, key=lambda s: (list(CATEGORIES).index(s.category) if s.category in CATEGORIES else 99, -s.stars, s.name.lower()))[:limit]
    exact = [s for s in pool if q in (s.slug, s.name.lower(), s.ref.lower())]
    qw = words(q)
    ranked = sorted(((score(s, qw), s) for s in pool if s not in exact), key=lambda t: (-t[0], -t[1].stars, t[1].name.lower()))
    return (exact + [s for sc, s in ranked if sc > 0])[:limit]


__all__ = ["ALLOWED_LICENSES", "CATEGORIES", "LIBRARY_DIR", "LibraryError", "Skill", "body_of", "collapse",
           "file_of", "get", "library", "load_one", "problems", "reload", "scan", "search", "split_front_matter"]
