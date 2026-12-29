"""What people keep asking for after a build that nobody said at first (plan §11).

An "unsaid" iteration names a need: "can we export this", "send them an email
when…", "I need to see who changed it". The catalogue below is the general
shape of such needs, matched by words; it names no product or domain. One
need, many apps: that is a pattern on the requirement ladder.

A need starts as a **gate question** for apps of the kind it was seen in
("Should people be able to export lists to a spreadsheet?"). Asked in enough
apps and answered yes nearly every time, it climbs to a **default**: the
gate proposes it as a requirement the person can drop.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from services.learning.signatures import for_text


@dataclass(frozen=True)
class Need:
    key: str
    words: str          # a regex over what the person said
    question: str       # asked at the gate
    requirement: str    # proposed as a default once it climbs
    component: str


CATALOGUE: tuple[Need, ...] = (
    Need("export", r"\b(export|download|csv|excel|spreadsheet)\b",
         "Should people be able to export lists to a spreadsheet?",
         "Every list can be exported to a spreadsheet with the filters applied.", "pages"),
    Need("import", r"\b(import|upload (a|the)? ?(csv|spreadsheet|file of)|bulk upload)\b",
         "Will people bring in existing records from a spreadsheet?",
         "Records can be imported from a spreadsheet, with a check of each row before it is saved.", "data_model"),
    Need("notify", r"\b(notif\w*|email (them|me|the)|send (an? )?(email|message|reminder)|alert)\b",
         "Who should be told, and how, when something they care about changes?",
         "People are notified by email when a record they own or follow changes status.", "workflows"),
    Need("history", r"\b(history|audit|who changed|changed by|log of changes|track changes)\b",
         "Do people need to see who changed a record, and when?",
         "Every record shows who changed what, and when.", "data_model"),
    Need("search", r"\b(search|find (a|the|by)|look up)\b",
         "What will people search for, and by which fields?",
         "Lists can be searched by the fields people know a record by.", "pages"),
    Need("filter", r"\b(filter|sort by|only show|group by)\b",
         "Which ways will people want to narrow a list down?",
         "Lists can be filtered by status, owner and date.", "pages"),
    Need("attachments", r"\b(attach\w*|upload (a |the )?(file|document|photo|image)|documents?)\b",
         "Will people attach files or photos to records?",
         "Records can carry attached files and photos.", "data_model"),
    Need("comments", r"\b(comment\w*|note[s]? on|discussion|chat about)\b",
         "Will people discuss a record with each other on the record itself?",
         "Records have a comments thread for the people working on them.", "data_model"),
    Need("bulk", r"\b(bulk|select (all|several|multiple)|many at once|mass (update|edit))\b",
         "Will people act on many records at once?",
         "Lists allow acting on several selected records at once.", "pages"),
    Need("print", r"\b(print\w*|pdf)\b",
         "Does anything need to be printed or sent as a PDF?",
         "Records that are shared outside the app can be produced as a PDF.", "pages"),
    Need("dashboard", r"\b(dashboard|overview|summary|kpi|report\w*|chart)\b",
         "What should people see at a glance when they open the app?",
         "Each role opens on a summary of what needs their attention.", "pages"),
    Need("reminders", r"\b(remind\w*|overdue|deadline|due date|follow.?up)\b",
         "Are there deadlines the app should keep track of and remind people about?",
         "Records with a due date remind their owner before it passes and flag it when overdue.", "workflows"),
    Need("assign", r"\b(assign\w*|hand (it )?over|reassign|owner of)\b",
         "Who works on each record, and can it be handed to someone else?",
         "Each record has an owner, and can be reassigned.", "workflows"),
    Need("permissions", r"\b(only (managers|admins|the owner)|shouldn'?t (be able to )?see|permission|restrict)\b",
         "Is there anything some people must not see or change?",
         "What each role can see and change is stated for every record.", "data_model"),
)

_BY_KEY = {n.key: n for n in CATALOGUE}
_COMPILED = [(n, re.compile(n.words, re.I)) for n in CATALOGUE]


def of(words: str) -> Need | None:
    """The need a sentence asks for, if it is one of the catalogue's."""
    text = words or ""
    for need, rx in _COMPILED:
        if rx.search(text):
            return need
    return None


def get(key: str) -> Need | None:
    return _BY_KEY.get(key)


def signature(key: str) -> str:
    return for_text(f"unsaid need: {key}")


def said_in(texts: list[str]) -> set[str]:
    """Needs the person's own requirements already cover."""
    out = set()
    for t in texts:
        for need, rx in _COMPILED:
            if rx.search(t or ""):
                out.add(need.key)
    return out


def carrier(need: Need, rung: str) -> dict[str, Any]:
    if rung == "gate_question":
        return {"kind": "gate_question", "need": need.key, "question": need.question}
    return {"kind": "default", "need": need.key, "requirement": need.requirement}
