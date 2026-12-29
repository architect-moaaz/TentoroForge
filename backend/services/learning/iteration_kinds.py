"""Why a person asked for a change after the app was built.

Four kinds, and only two of them count against Forge:

* ``misread``      — they asked for it and got something else ("I said managers
                     approve, not admins"). Counts.
* ``unsaid``       — they expected it and never asked ("where do customers
                     cancel?"). Counts.
* ``taste``        — the look or the wording ("too much colour"). Does not count:
                     it is a preference, learned for the person and organisation.
* ``changed_mind`` — new scope ("also add invoicing"). Does not count, and
                     teaches nothing.

This is the first sorting: plain rules over the person's words, good enough to
take a baseline and to hand-check. The model-based sorter that replaces it, and
asks the person when it is unsure, comes later; it keeps these four names.

A message that matches no rule is ``unsorted``. It is reported, never guessed.
"""
from __future__ import annotations

import re
from typing import Literal

Kind = Literal["misread", "unsaid", "taste", "changed_mind", "unsorted"]

COUNTED: frozenset[str] = frozenset({"misread", "unsaid"})

# Order matters: a sentence that says what it expected ("I said …") is a misread
# even when it also mentions a colour; new scope is only new scope when nothing
# says the build got it wrong.
_MISREAD = re.compile(
    r"\b(i (said|asked|meant|wanted)|not what i|that'?s not|isn'?t what|"
    r"should (be|have been|say|show)|supposed to|instead of|wrong|incorrect|"
    r"meant to|no,? (i|it|the|that)|doesn'?t match|you (changed|removed|broke))\b",
    re.I,
)
_BROKEN = re.compile(
    r"\b(doesn'?t work|does not work|not working|broken|does nothing|nothing happens|"
    r"error|crash(es|ed)?|fails?|failed|can'?t (save|see|open|find|click|sign)|"
    r"cannot (save|see|open|find|click|sign)|missing|disappeared|blank|empty page|"
    r"stuck|still|enforces? nothing|doesn'?t enforce|shows? (empty|nothing|no \w+)|"
    r"(is|are|was) empty|no items|not (saved|showing|shown|updating|loading))\b",
    re.I,
)
_UNSAID = re.compile(
    r"\b(where (do|can|is|are)|how (do|can) (i|we|they|users|customers)|"
    r"there'?s no (way|option|button|page)|no way to|there is no|should be able to|"
    r"needs? (a|an|to be able)|can'?t (cancel|delete|edit|undo|go back|filter|search|export))\b",
    re.I,
)
_TASTE = re.compile(
    r"\b(colou?rs?|font|bigger|smaller|spacing|padding|darker|lighter|bolder|"
    r"too (busy|much|bright|dark|small|big|plain)|looks?|style|theme|icon|"
    r"rename|call (it|them)|wording|label|text should read|say \"|align|margin|"
    r"make it (look|more|less|a|an|feel)|prettier|nicer|modern|sexy|cleaner)\b",
    re.I,
)
_NEW_SCOPE = re.compile(
    r"\b(also add|add (a|an|another|new|the ability)|new (page|screen|feature|report|field|section)|"
    r"can you (also|add)|i('d| would) like (to add|a new)|let'?s add|another (page|screen|feature)|"
    r"integrate with|support for)\b",
    re.I,
)


_CONTROL = re.compile(
    r"^\s*(approve( the)?( requirements| it| plan)?|build( the whole)?( app| it)?( again)?( anyway)?|"
    r"re-?build( it)?|carry on( with the \w+)?|continue|go ahead|proceed|yes( please)?|ok(ay)?|"
    r"publish( it)?|deploy( it)?|retry|try again|start|next|done|thanks?( you)?)\W*$",
    re.I,
)


def is_control(text: str) -> bool:
    """A command that moves the build along ("Approve requirements", "Build app"),
    not a change to the app."""
    return bool(_CONTROL.match(text or ""))


def sort_iteration(text: str) -> Kind:
    """The kind of change one person's message asks for."""
    words = (text or "").strip()
    if not words:
        return "unsorted"
    if _MISREAD.search(words) or _BROKEN.search(words):
        return "misread"
    if _UNSAID.search(words):
        return "unsaid"
    if _TASTE.search(words):
        return "taste"
    if _NEW_SCOPE.search(words):
        return "changed_mind"
    return "unsorted"


_COMPLAINT = re.compile(
    r"\b(still|again|same (issue|problem|error)|didn'?t (work|fix|change)|"
    r"not (fixed|working)|doesn'?t work|nothing changed|no change|you didn'?t|"
    r"it'?s not|isn'?t fixed)\b",
    re.I,
)


def is_complaint(text: str) -> bool:
    """Does this message say the last change did not do what was asked?"""
    return bool(_COMPLAINT.search(text or ""))
