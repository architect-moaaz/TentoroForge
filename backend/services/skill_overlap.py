"""When two skills are about the same thing.

A skill is written guidance. Two skills on the same subject ("SEO audit" and "technical SEO", two
Stripe guides, two ways to name things) can say different things, and an agent handed both follows
neither well. An app, and an organisation's "every app" list, should not hold two skills that
overlap like that: the person is told which ones clash and removes one or more.

How it is decided (no model, so it is the same answer every time and costs nothing):

* Each skill becomes a bag of the words that say what it is about: its name (weight 3), tags (2), and
  summary/description (1). Words that run through the whole library ("design", "best", "guide") say
  nothing about one skill and are dropped; rare words count for more (inverse document frequency).
* Two skills overlap when the cosine of their bags is at least `THRESHOLD` AND they share at least
  `MIN_SHARED` of those distinctive words. Both conditions keep a coincidence of one word from
  blocking anyone.
* The same skill never overlaps itself; two skills with the same name always do.

The threshold is set against the real library: about 15% of the skills have one overlapping partner
(the pairs it finds are reviewed in `tests/fixtures/skill_overlaps.json`). A change here shows up as a
diff of that file.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Sequence

from services import skill_library as lib
from services.skill_library import Skill

#: Cosine similarity at which two skills count as being about the same thing.
THRESHOLD = 0.5
#: Distinctive words two skills must share, however similar the rest looks.
MIN_SHARED = 2
#: A word in more than this share of the library says nothing about any one skill.
GENERIC_SHARE = 0.15

_WEIGHTS = (3, 2, 1)  # name, tags, summary/description


@dataclass(frozen=True)
class Clash:
    """`other` says too much of what the skill in question says."""
    ref: str
    name: str
    score: float
    shared: tuple[str, ...]

    @property
    def why(self) -> str:
        words = ", ".join(self.shared[:4])
        return f"{self.name} covers the same ground ({words})" if words else f"{self.name} covers the same ground"


_index_cache: tuple[int, "_Index"] | None = None


class _Index:
    """Document frequencies of the library: which words are generic and which are rare."""

    def __init__(self, skills: Sequence[Skill]) -> None:
        self.n = max(1, len(skills))
        df: Counter[str] = Counter()
        for s in skills:
            df.update(self._bag(s).keys())
        self.df = df
        self._vectors: dict[tuple, dict[str, float]] = {}

    @staticmethod
    def _bag(s: Skill) -> Counter[str]:
        bag: Counter[str] = Counter()
        for w in lib.words(s.name + " " + s.slug.replace("-", " ")):
            bag[lib._stem(w)] += _WEIGHTS[0]
        for t in s.tags:
            for w in lib.words(t):
                bag[lib._stem(w)] += _WEIGHTS[1]
        for w in lib.words((s.summary or "") + " " + (s.description or "")):
            bag[lib._stem(w)] += _WEIGHTS[2]
        return bag

    def vector(self, s: Skill) -> dict[str, float]:
        key = (s.ref, s.name, s.summary, s.description, s.tags)
        hit = self._vectors.get(key)
        if hit is not None:
            return hit
        out: dict[str, float] = {}
        for w, c in self._bag(s).items():
            d = self.df.get(w, 0)
            if d / self.n >= GENERIC_SHARE:
                continue
            out[w] = c * math.log((self.n + 1) / (d + 0.5))
        if len(self._vectors) < 2000:
            self._vectors[key] = out
        return out


def _index() -> _Index:
    global _index_cache
    skills = lib.library()          # a new dict object after lib.reload(), so the identity is the cache key
    if _index_cache is None or _index_cache[0] != id(skills):
        _index_cache = (id(skills), _Index(list(skills.values())))
    return _index_cache[1]


def reset() -> None:
    """Forget the cached library statistics (after the library is reloaded)."""
    global _index_cache
    _index_cache = None


def _norm_name(s: Skill) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.name.lower())


def compare(a: Skill, b: Skill) -> Clash | None:
    """How `b` clashes with `a`, or None when they can sit together."""
    if a.ref == b.ref:
        return None
    if _norm_name(a) and _norm_name(a) == _norm_name(b):
        return Clash(b.ref, b.name, 1.0, tuple(w for w in lib.words(b.name))[:4])
    idx = _index()
    va, vb = idx.vector(a), idx.vector(b)
    shared = [w for w in va if w in vb]
    if len(shared) < MIN_SHARED:
        return None
    dot = sum(va[w] * vb[w] for w in shared)
    norm = math.sqrt(sum(x * x for x in va.values())) * math.sqrt(sum(x * x for x in vb.values()))
    if not norm:
        return None
    score = dot / norm
    if score < THRESHOLD:
        return None
    shared.sort(key=lambda w: -(va[w] * vb[w]))
    return Clash(b.ref, b.name, round(score, 3), tuple(shared))


def clashes_with(skill: Skill, others: Iterable[Skill]) -> list[Clash]:
    """The skills in `others` that overlap `skill`, most alike first."""
    found = [c for o in others if (c := compare(skill, o)) is not None]
    return sorted(found, key=lambda c: (-c.score, c.name.lower()))


def pairs(skills: Sequence[Skill]) -> list[tuple[Skill, Skill, Clash]]:
    """Every overlapping pair in `skills` (each pair once, in the order given)."""
    out = []
    for i, a in enumerate(skills):
        for b in skills[i + 1:]:
            c = compare(a, b)
            if c is not None:
                out.append((a, b, c))
    return out


def keep_first(ordered: Sequence[Skill]) -> tuple[list[Skill], list[tuple[Skill, Skill]]]:
    """Walk `ordered` (highest priority first). A skill that overlaps one already kept is held back.
    `(kept, [(held, because_of_kept)])`."""
    kept: list[Skill] = []
    held: list[tuple[Skill, Skill]] = []
    for s in ordered:
        blocker = next((k for k in kept if compare(s, k) is not None), None)
        if blocker is None:
            kept.append(s)
        else:
            held.append((s, blocker))
    return kept, held


def message(skill_name: str, clashes: Sequence[Clash]) -> str:
    """The words the person reads when `skill_name` cannot be added as it is."""
    names = [c.name for c in clashes]
    if len(names) == 1:
        who = f"“{names[0]}”"
        return (f"“{skill_name}” covers the same ground as {who}, which is already in use. Two skills on one subject can "
                f"disagree, so remove {who} (or choose not to add “{skill_name}”).")
    listed = ", ".join(f"“{n}”" for n in names[:-1]) + f" and “{names[-1]}”"
    return (f"“{skill_name}” covers the same ground as {listed}, which are already in use. Two skills on one subject can "
            f"disagree, so remove the ones you do not want to follow (one or more) before adding it.")


__all__ = ["Clash", "GENERIC_SHARE", "MIN_SHARED", "THRESHOLD", "clashes_with", "compare", "keep_first", "message",
           "pairs", "reset"]
