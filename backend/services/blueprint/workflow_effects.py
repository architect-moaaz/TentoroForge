"""What a workflow writes TOGETHER, so made-up rows can be written the same way.

Demo rows are invented one record type at a time — the seed the app boots
with (`projection.seed_rows`) and the sample data every page is judged on
while it is written (`static/jit-samples.mjs`). Neither read the workflows,
so neither knew that recording a decision also marks its claim decided.
Claimsdesk's archive said "Decided 6" over a list of claims that were not:
six Decisions pointed at claims still `Open`, `Under Review` and `Overdue`,
one claim carried both an approval and a rejection, and the page writer was
judged on a contradiction no running app could produce (2026-11-06).

A workflow already says it exactly. "Approve Claim" inserts a Decision with
`claimId: {{claim.id}}` and `outcome: "Approved"`, then updates the claim
`where id = {{claim.id}}` to `status: "Approved"` — and refuses to run when
`count(decisions where claimId = {{claim.id}}) = 0` is false. This module
reads those three facts off the steps; `settle` applies them to rows. Nothing
here guesses from field names: what is not written in a workflow is not
derived.
"""
from __future__ import annotations

import re
from typing import Any, Callable

_VAR_ID = re.compile(r"^\{\{\s*([\w.]+)\.id\s*\}\}$")
_COUNT_ZERO = re.compile(r"count\(\s*\{\{\s*(\w+)\.output\s*\}\}\s*\)\s*(?:=|==)\s*0")


def _literal(value: Any) -> bool:
    """A value the workflow fixes, not one it fills in at run time."""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return True
    return isinstance(value, str) and "{{" not in value and not value.startswith("$")


def _entities_by_table(doc: dict) -> dict[str, str]:
    from services.blueprint.projection import to_snake
    out: dict[str, str] = {}
    for e in (doc.get("data") or {}).get("entities") or []:
        name = str(e.get("name") or "")
        if not name or e.get("status") == "DEPRECATED":
            continue
        out[str(e.get("table") or to_snake(name))] = name
        out[str(e.get("id"))] = name
    return out


def _step_entity(step: dict, tables: dict[str, str]) -> str | None:
    cfg = step.get("config") or {}
    return tables.get(str(step.get("entity") or "")) or tables.get(str(cfg.get("table") or ""))


def effects(doc: dict) -> list[dict]:
    """`[{workflow, child, fk, match, parent, set, onePerParent}]` — for each
    workflow that inserts a `child` pointing (by `fk`) at a record and, in the
    same run, updates THAT record: the insert's fixed values (`match`) and
    the update's (`set`). `onePerParent` when the workflow refuses to run
    while such a child already exists."""
    tables = _entities_by_table(doc)
    out: list[dict] = []
    for wf in doc.get("workflows") or []:
        if not isinstance(wf, dict) or wf.get("status") == "DEPRECATED":
            continue
        steps = [s for s in wf.get("steps") or [] if isinstance(s, dict)]
        by_key = {str(s.get("key")): s for s in steps}

        def kind(s: dict) -> str:
            return str((s.get("config") or {}).get("actionType") or "")

        # The queries a "must be none yet" guard counts: {query key: (entity, fk, var)}.
        guarded: set[tuple[str, str, str]] = set()
        for s in steps:
            for q in _COUNT_ZERO.findall(str((s.get("config") or {}).get("expression") or "")):
                query = by_key.get(q)
                if not query or kind(query) != "db_query":
                    continue
                ent = _step_entity(query, tables)
                for fk, v in ((query.get("config") or {}).get("where") or {}).items():
                    m = _VAR_ID.match(str(v))
                    if ent and m:
                        guarded.add((ent, str(fk), m.group(1)))

        updates: dict[str, list[tuple[str, dict]]] = {}
        for s in steps:
            if kind(s) != "db_update":
                continue
            cfg = s.get("config") or {}
            m = _VAR_ID.match(str((cfg.get("where") or {}).get("id") or ""))
            ent = _step_entity(s, tables)
            fixed = {k: v for k, v in (cfg.get("values") or {}).items() if _literal(v)}
            if m and ent and fixed:
                updates.setdefault(m.group(1), []).append((ent, fixed))

        for s in steps:
            if kind(s) != "db_insert":
                continue
            cfg = s.get("config") or {}
            child = _step_entity(s, tables)
            values = cfg.get("values") or {}
            if not child:
                continue
            match = {k: v for k, v in values.items() if _literal(v)}
            for fk, v in values.items():
                m = _VAR_ID.match(str(v))
                if not m:
                    continue
                for parent, fixed in updates.get(m.group(1), []):
                    out.append({"workflow": str(wf.get("name") or ""), "child": child, "fk": str(fk),
                                "match": match, "also": {}, "parent": parent, "set": fixed,
                                "onePerParent": (child, str(fk), m.group(1)) in guarded})
    return _told_apart(out)


def _told_apart(found: list[dict]) -> list[dict]:
    """Narrow each effect to what tells its child from a sibling's.

    Approve and Reject both insert a Decision for a claim; what tells them
    apart is `outcome`, not the `payoutAmount: 0` only Reject fixes. So a
    child is matched on the fields every sibling insert fixes and they fix
    DIFFERENTLY, and the rest of its own fixed values are what settling also
    writes onto it (a rejected decision pays nothing). Where nothing tells the
    siblings apart — both write the same `DecisionRecorded` history entry —
    the child says nothing about which update ran, and is dropped."""
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for e in found:
        groups.setdefault((e["child"], e["fk"], e["parent"]), []).append(e)
    out: list[dict] = []
    for group in groups.values():
        # ONE PER PARENT IS THE RELATION'S, NOT ONE WORKFLOW'S. Approve refuses
        # while ANY decision exists for the claim — its query does not filter
        # by outcome — so a claim with two decisions is one no approval could
        # follow. Reject forgot the guard; the rows keep to the stricter rule.
        if any(e["onePerParent"] for e in group):
            group = [{**e, "onePerParent": True} for e in group]
        if len({repr(sorted(e["set"].items())) for e in group}) == 1:
            out.extend(group)
            continue
        shared = set.intersection(*(set(e["match"]) for e in group))
        apart = {f for f in shared if len({repr(e["match"][f]) for e in group}) > 1}
        if not apart:
            continue
        for e in group:
            out.append({**e, "match": {f: e["match"][f] for f in apart},
                        "also": {f: v for f, v in e["match"].items() if f not in apart}})
    return out


def settle(rows: dict[str, list[dict]], found: list[dict], *,
           parent_of: Callable[[str, Any], int | None],
           point_at: Callable[[str, int], Any]) -> dict[str, set[int]]:
    """Make made-up rows agree with what their workflows write together.

    `rows` is keyed by entity name. `parent_of(parent, value)` turns a foreign
    key into the parent row's index, and `point_at(parent, index)` back — the
    seed writes `ref:claims[2]`, the sample data `sample-claim-3`, and this is
    the same rule for both.

    THE PARENTS' STATES ARE THE SPREAD. The data model wrote its claims as
    Open, Under Review, Overdue, Approved and Rejected on purpose; the
    decisions are what follow from that, not a reason to rewrite it. So a
    child goes to a parent already in the state its workflow leaves, and a
    child with no such parent left is dropped — its run is one no row shows.
    Converting free parents instead decided six of seven claims and left the
    queue empty (Claimsdesk, 2026-11-06). Only when NO parent is in that
    state is one converted, so the record type still appears at all.

    Returns `{child entity: indices to drop}`; the caller removes them, since
    the seed must renumber what points at them.
    """
    dropped: dict[str, set[int]] = {}
    for eff in found:
        every = rows.get(eff["child"]) or []
        children = [r for r in every if all(str(r.get(k)) == str(v) for k, v in eff["match"].items())]
        parents = rows.get(eff["parent"]) or []
        if not children or not parents:
            continue
        in_state = [i for i, p in enumerate(parents)
                    if all(str(p.get(k)) == str(v) for k, v in eff["set"].items())]
        gone: list[dict] = []
        if eff.get("onePerParent"):
            held = {parent_of(eff["parent"], r.get(eff["fk"]))
                    for r in every if r not in children}
            ready = [i for i in in_state if i not in held]
            pool = ready if in_state else [i for i in range(len(parents)) if i not in held][:1]
            for child in children:
                if pool:
                    i = pool.pop(0)
                    child[eff["fk"]] = point_at(eff["parent"], i)
                    held.add(i)
                else:
                    gone.append(child)
        else:
            homes = in_state or [i for i in range(len(parents))][:1]
            for k, child in enumerate(children):
                child[eff["fk"]] = point_at(eff["parent"], homes[k % len(homes)])
        for child in children:
            if child in gone:
                continue
            child.update(eff.get("also") or {})
            i = parent_of(eff["parent"], child.get(eff["fk"]))
            if i is not None and 0 <= i < len(parents):
                parents[i].update(eff["set"])
        if gone:
            dropped.setdefault(eff["child"], set()).update(
                k for k, r in enumerate(every) if any(r is g for g in gone))
    return dropped
