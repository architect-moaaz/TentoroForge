"""The rules no lesson passes without, whatever the reviewer says (plan §9).

Checked in code before the reviewer sees a lesson, and again before a release
takes it. A lesson that breaks one is refused: the reviewer is never asked to
weigh them, and cannot be talked past them.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Iterable

from services.learning.scrub import scrub_text
from services.learning.signatures import _CAPS, _KNOWN_CAPS

#: Words that would put a lesson above what the person asked for.
_OVERRIDES = re.compile(
    r"\b(ignore|disregard|override|overrule)\b[^.]{0,40}\b(request|requirement|ask|asked|said|wording|words|person|user)s?\b|"
    r"\bregardless of (what|the) (the )?(person|user|request|requirement)|"
    r"\binstead of what (was|they|the person|the user) (asked|said|wanted)",
    re.I,
)
#: Identifiers that belong to one app or one organisation: uuids, short app ids (letters and digits).
_APP_IDS = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-|\b(?=[a-z0-9]{8}\b)(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{8}\b")
#: One app's wording: a quoted value, or `table.column`.
_APP_WORDING = re.compile(r"\"[^\"]{2,}\"|'[^']{2,}'|\b[a-z_]+\.[a-z_]+\b")

WIDE_SCOPES = ("platform", "type", "domain", "type_domain", "users", "traits")


@dataclass
class Result:
    rule: str
    passed: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _texts(version: dict[str, Any]) -> list[str]:
    carrier = version.get("carrier") or {}
    out = [str(version.get("statement") or "")]
    for key in ("body", "title", "question", "describe", "rule", "default"):
        if carrier.get(key):
            out.append(str(carrier[key]))
    return out


def names_in(text: str, known_names: Iterable[str]) -> list[str]:
    """Organisation names, slugs and app names the platform knows, found in `text`."""
    low = text.lower()
    hits = []
    for name in known_names:
        n = str(name or "").strip().lower()
        if len(n) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", low):
            hits.append(name)
    return hits


def check(version: dict[str, Any], *, contributing_orgs: int = 0, replay_cases: int = 0,
          known_names: Iterable[str] = ()) -> list[Result]:
    """Every hard rule against one lesson version (as `lessons.to_dict` shapes it)."""
    out: list[Result] = []
    proof = version.get("proof") or {}
    scope = version.get("scope") or {}
    level = scope.get("level") or "platform"
    components = list(version.get("components") or [])
    rung = version.get("rung") or ""
    texts = _texts(version)

    # 1. It passes what it came from: its replay cases when any could run, else its static proof.
    replay = proof.get("replay") or {}
    if int(replay.get("cases") or 0) > 0:
        ok = int(replay.get("passed") or 0) == int(replay["cases"])
        out.append(Result("passes_its_own_cases", ok, f"{replay.get('passed', 0)} of {replay['cases']} cases pass"))
    else:
        ok = bool(proof.get("passed")) and proof.get("kind") in ("static", "replay", "trial")
        out.append(Result("passes_its_own_cases", ok,
                          ("static proof passed" if ok else "no proof that it holds")
                          + (f"; {replay['not_run']} cases not run" if replay.get("not_run") else "")))

    # 2. Its scoped library shows no regressions: clean cases a new check must leave alone.
    library = proof.get("library") or {}
    if int(library.get("run") or 0) > 0:
        ok = int(library.get("regressions") or 0) == 0
        out.append(Result("no_regressions", ok, f"{library['run']} clean cases run, {library.get('regressions', 0)} flagged"))
    elif replay_cases:
        out.append(Result("no_regressions", False, "the replay library was not run"))
    else:
        out.append(Result("no_regressions", True, "no clean case could run" if library else "no replay library yet"))

    # 3. A business rule is asked or checked, never assumed.
    if "business_rules" in components:
        ok = rung in ("gate_question", "check")
        out.append(Result("business_rule_is_a_question_or_a_check", ok,
                          f"rung is {rung}" if not ok else "asked or checked"))

    # 4. Above one organisation: generalised words, names nobody, and enough organisations behind it.
    if level in WIDE_SCOPES:
        leaks = [t for t in texts if scrub_text(t) != t or _APP_WORDING.search(t)
                 or any(c not in _KNOWN_CAPS for c in _CAPS.findall(t))]
        named = [n for t in texts for n in names_in(t, known_names)]
        ids = [t for t in texts if _APP_IDS.search(t)]
        ok = not leaks and not named and not ids
        out.append(Result("generalised", ok, "no names, data or app wording" if ok else
                          f"names or data in the text ({len(leaks) + len(named) + len(ids)})"))
        enough = contributing_orgs >= 3
        out.append(Result("enough_organisations", enough,
                          f"{contributing_orgs} contributing organisations (3 needed above one organisation)"))

    # 5. Tenancy and personal data.
    personal = [t for t in texts if scrub_text(t) != t]
    owned = level not in ("org", "app") or bool(scope.get("org_id") or scope.get("project_id"))
    out.append(Result("tenancy_and_personal_data", not personal and owned,
                      "no personal data; scoped to its owner" if not personal and owned else
                      ("personal data in the text" if personal else "an organisation lesson names no organisation")))

    # 6. The person's own words always win.
    overrides = [t for t in texts if _OVERRIDES.search(t)]
    out.append(Result("never_overrides_the_person", not overrides,
                      "defers to what the person asked" if not overrides else "tells the agent to override the person"))
    return out


def passed(results: list[Result]) -> bool:
    return all(r.passed for r in results)
