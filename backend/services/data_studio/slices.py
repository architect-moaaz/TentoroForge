"""Which rows a person may see (spec §4.2, "Each person sees their own slice").

Nothing here re-states an app's access rules. For each record type a person's
question touches, the app itself is asked — through its door, signed in as
that person — which rows they may read; the answer is the set of ids, and the
engine reads only those rows of the copy. Organisation owners and admins built
and run the apps, so they see every row, as in phase 1.

A person with no account in an app sees none of its rows, and is told why. An
app the door cannot reach shows nothing to anyone but owners and admins —
never everything.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from services.data_studio import door

#: How long a person's slice is trusted before the app is asked again.
TTL_SECONDS = 300
_CACHE: dict[tuple, tuple[float, frozenset[str] | None, str]] = {}


@dataclass
class Slice:
    """Per record key: the ids that may be read, or None for every row."""
    ids: dict[str, frozenset[str] | None] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def for_record(self, key: str) -> frozenset[str] | None:
        return self.ids.get(key)


def everything() -> Slice:
    return Slice()


async def for_person(db: AsyncSession, *, email: str, sees_all: bool, records: list[Any],
                     projects: dict[str, Any], sources: dict[str, str]) -> Slice:
    """`records`: catalogue RecordTypes the question reads. `projects`: app
    short id → Project. `sources`: app short id → where its copy came from
    ("production" | "preview" | …), so the person is asked about on the copy's side."""
    out = Slice()
    if sees_all:
        return out
    for r in records:
        project = projects.get(r.app)
        side = sources.get(r.app) or "preview"
        if project is None or side not in door.SIDES:
            out.ids[r.key] = frozenset()
            continue
        k = (r.app, side, r.table, email.lower())
        hit = _CACHE.get(k)
        if hit and time.time() - hit[0] < TTL_SECONDS:
            out.ids[r.key] = hit[1]
            if hit[2]:
                out.notes.append(hit[2])
            continue
        note = ""
        try:
            got = await door.call(db, project, side, op="ids", email=email, entity=r.table)
            if got.get("error") == "no_account":
                ids: frozenset[str] = frozenset()
                note = f"You have no account in {project.name}, so none of its rows are shown."
            elif got.get("error"):
                ids = frozenset()
                note = got.get("message") or f"{project.name} would not say what you may see."
            else:
                ids = frozenset(str(x) for x in got.get("ids") or [])
                if not got.get("complete", True):
                    note = f"{project.name} lists more rows than Data Studio reads at once; some may be missing."
        except door.DoorShut as exc:
            ids, note = frozenset(), str(exc)
        _CACHE[k] = (time.time(), ids, note)
        out.ids[r.key] = ids
        if note:
            out.notes.append(note)
    return out


def forget(app: str | None = None) -> None:
    """Drop cached slices (all, or one app's) — after a refresh or a write."""
    for k in [k for k in _CACHE if app is None or k[0] == app]:
        _CACHE.pop(k, None)
