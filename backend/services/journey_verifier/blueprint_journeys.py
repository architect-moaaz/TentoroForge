"""Journeys from the Blueprint — the flows the application was *defined* to have.

``plan.json`` is gone from an application built from a Blueprint, so the plan
extractors in ``extractor.py`` find nothing and every such app got the one
"home page opens" test. The Blueprint says far more: ``flows`` are the user
journeys ("Join an event"), each naming the role, the page and section of every
step, the button tapped, and the workflow that tap runs.

A flow becomes one Playwright journey:

* **sign in**   — as a seeded user (``extractor._sign_in_as_a_seeded_user`` fills
  in who);
* **a page**    — visit its route; a record page (``/events/[id]``) is reached the
  way a person reaches it, by opening one from the list before it;
* **a button**  — the action the step's text names, pressed by its label;
* **its effect** — when the workflow behind that button inserts or deletes a row
  and takes no form input, the table's row count must go up or down by one.

What it will not pretend to know
--------------------------------
* A button on a *list row* (``Cancel plan``, ``Publish``) exists only if some row
  has it. It is ``optional``: absent, the step is skipped and says so, rather than
  failing the app for the data the seed happened to hold.
* A workflow whose trigger is "submits the form" needs a form filled: the test
  presses the button that opens it, fills every field by its control (text gets
  words, a number a number, a date next week, a list its first real option),
  submits, and then asks for the row count like any other.
* Updates change a value, not a count; those are click-only for now.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .spec import EntityFilter, Journey, Locator, Step


def load_blueprint(output_dir: Path | str) -> dict[str, Any] | None:
    """The application's Blueprint document, or None.

    Looked for beside ``output_dir`` and one level up: the verifier is handed the
    application's ``app/`` folder, and the Blueprint lives in its parent
    (``output/<id>/.forge/blueprint/current.json``).
    """
    root = Path(output_dir)
    for base in (root, root.parent):
        path = base / ".forge" / "blueprint" / "current.json"
        if path.is_file():
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            return doc if isinstance(doc, dict) else None
    return None


#: What marks a card that opens a record on a phone screen (`templates/native` Layout `Card`).
#: A native card is a pressable, not a link, so the web's `a[href^=…]` finds nothing there.
NATIVE_RECORD_OPENER = '[data-testid="open-record"]'


def journeys_from_blueprint(doc: dict[str, Any], target: str = "web") -> list[Journey]:
    """One journey per Blueprint flow, in the Blueprint's own order.

    The order matters: journeys run one after another against one database, so
    "Join an event" before "Cancel a plan" leaves the plan the second one cancels.

    `target` is "web" or "native". The flows, roles, buttons and row counts are the
    Blueprint's, so they are the same for both; only how a record is opened differs
    (a link on the web, a tapped card on a phone screen).
    """
    pages = {str(p.get("id")): p for p in doc.get("pages") or [] if isinstance(p, dict)}
    workflows = {str(w.get("id")): w for w in doc.get("workflows") or [] if isinstance(w, dict)}
    roles = {str(r.get("id")): r for r in doc.get("roles") or [] if isinstance(r, dict)}
    out: list[Journey] = []
    for flow in doc.get("flows") or []:
        if not isinstance(flow, dict) or not flow.get("steps"):
            continue
        journey = _journey(flow, pages, workflows, roles, target)
        if journey is not None:
            out.append(journey)
    return out


# ── one flow ─────────────────────────────────────────────────────────────────

def _journey(flow: dict, pages: dict, workflows: dict, roles: dict, target: str = "web") -> Journey | None:
    # The sign-in is the first request a run makes to an app whose dev server has
    # compiled nothing yet: the login page, then wherever it lands. Fifteen seconds
    # was not enough (Gather, first attempt: "failed at Sign in"), and a journey
    # that fails there says nothing about the flow it was written to walk.
    # THREE MINUTES, not one. An app run in development mode compiles each page the first time it is
    # opened, and the page a person lands on after signing in is often the biggest one: Tasklane's
    # boards page took longer than 60 seconds, the first try failed at "Sign in" and only the retry
    # passed. A journey that fails there says nothing about the flow it was written to walk.
    steps: list[Step] = [Step(kind="login_as", name="Sign in", email="", password="",
                              timeout_ms=180_000)]
    at: str | None = None  # the route the browser is on
    opened_entity = ""     # what kind of record the journey has opened (a Board), when the Blueprint says
    ensured: set[tuple[str, str]] = set()
    for raw in flow.get("steps") or []:
        page = pages.get(str(raw.get("page")))
        if not page or not page.get("route"):
            continue
        route = str(page["route"])
        does = str(raw.get("does") or "").strip() or route

        if "[" in route:
            if route != at:  # already on this record page: nothing to open
                # A RECORD IS OPENED FROM ITS LIST, as a person does. The old rule went to the list only from nowhere or from
                # another record page, so a journey that had just filled in "New board" looked for a board to open ON THE
                # FORM, where none is listed, and failed on every size (Tasklane, 2026-11-26).
                opener = _list_page_for(page, pages)
                opened_entity = str(raw.get("carries") or ((opener or {}).get("data") or {}).get("primaryEntity") or "")
                if opener is not None and str(opener["route"]) != at:
                    steps.append(Step(kind="visit", name=f"Open {opener['route']}", route=str(opener["route"]),
                                      page=str(opener.get("id"))))
                    at = str(opener["route"])
                if at is not None and "[" not in at:
                    prefix = route.split("[", 1)[0]
                    on = opener if opener is not None and str(opener["route"]) == at else page
                    steps.append(Step(
                        kind="click", name=does,
                        locator=Locator(css=NATIVE_RECORD_OPENER if target == "native" else _record_link(prefix, pages)),
                        timeout_ms=15_000, page=str(on.get("id")),
                    ))
                    steps.append(Step(kind="wait_for_route", name=f"Reached {prefix}...", route=prefix,
                                      page=str(page.get("id"))))
                    at = route
        elif route != at:
            steps.append(Step(kind="visit", name=does, route=route, page=str(page.get("id"))))
            steps.append(Step(kind="wait_for_route", name=f"Reached {route}", route=route, page=str(page.get("id"))))
            at = route

        workflow = workflows.get(str(raw.get("workflow") or ""))
        if "[" in route and workflow is not None:
            # A STEP THAT ACTS ON A RECORD INSIDE THE ONE OPENED (edit a task, on a board) NEEDS ONE TO BE THERE. A new app has
            # no tasks; the first board of a list may be empty, and "Edit task" was looked for on a board with none (taskMate,
            # 2026-11-27). The journey opens a board that has some, and adds one through the page when none does.
            need = _acts_inside(workflow, workflows, opened_entity)
            if need is not None and (need, route) not in ensured:
                ensured.add((need, route))
                prefix = route.split("[", 1)[0]
                if target != "native":
                    for earlier in reversed(steps):
                        if earlier.kind == "click" and earlier.locator and (earlier.locator.css or "").startswith('a[href^="'):
                            earlier.prefer_rows_of, earlier.route = need, prefix
                            break
                add = _add_label(page, workflows, need)
                steps.append(Step(kind="ensure_rows", name=f"Make sure there is a {_singular(need)} to act on", route=prefix,
                                  entity_filter=EntityFilter(entity=need), page=str(page.get("id")), timeout_ms=30_000,
                                  locator=Locator(role="button", label=add) if add else None))
        if workflow is not None:
            for made in _press(raw, page, workflow, does):
                made.page = str(page.get("id"))          # every step this button makes is on this screen
                steps.append(made)

    if len(steps) <= 1:
        return None  # a flow whose pages are all missing has nothing to walk
    steps.append(Step(kind="assert_no_console_errors", name="No errors in the console"))
    role = roles.get(str(flow.get("role"))) or {}
    return Journey(
        slug=_slug(str(flow.get("name") or flow.get("id") or "flow")),
        name=str(flow.get("name") or flow.get("id")),
        actor=str(role.get("name") or "Member"),
        steps=steps,
        tags=["primary", "blueprint", f"flow:{flow.get('id')}"] + (["native"] if target == "native" else []),
    )


def _acts_inside(workflow: dict, workflows: dict, opened_entity: str) -> str | None:
    """The table of the records a workflow acts on, when they are NOT the kind of record the journey opened.

    "Edit Task" takes a Task record as input; the journey opened a Board. The table is the one the workflow updates or deletes
    (`tasks`). None when the workflow takes no such record, acts on the opened one, or the Blueprint does not say what was opened
    (then nothing is guessed and the journey is as it was)."""
    if not opened_entity:
        return None
    wants = [i for i in workflow.get("inputs") or []
             if isinstance(i, dict) and i.get("kind") == "record" and i.get("required") and i.get("entity")]
    if not wants or any(str(i.get("entity")) == opened_entity for i in wants):
        return None
    for step in workflow.get("steps") or []:
        cfg = step.get("config") or {}
        if cfg.get("actionType") in ("db_update", "db_delete") and cfg.get("table"):
            return str(cfg["table"])
    return None


def _add_label(page: dict, workflows: dict, table: str) -> str | None:
    """What the page's button that adds one of these is called ("Add task"): the label of the workflow that inserts into the table."""
    for wf in workflows.values():
        if any((s.get("config") or {}).get("actionType") == "db_insert" and (s.get("config") or {}).get("table") == table
               for s in wf.get("steps") or []):
            label, _ = _action_label(page, None, "", str(wf.get("name") or ""))
            if label:
                return label
    return None


def _singular(table: str) -> str:
    return re.sub(r"ies$", "y", table).rstrip("s") if table.endswith("ies") else table[:-1] if table.endswith("s") else table


def _record_link(prefix: str, pages: dict) -> str:
    """The link that opens one record: a link under the record pages' path (`/boards/`), but not the
    app's own navigation and not a sibling page that happens to share the path (`/boards/new`).

    `a[href^="/boards/"]` alone matched the menu's "New board" link first. On a phone the menu is
    folded away, so the click waited for a link nobody can see and the journey failed (Tasklane,
    mobile); on a desktop it passed only because the sidebar was in view.
    """
    siblings = sorted({str(p.get("route")) for p in pages.values()
                       if str(p.get("route") or "").startswith(prefix) and "[" not in str(p.get("route")) and str(p.get("route")) != prefix.rstrip("/")})
    nots = "".join(f':not([href="{r}"])' for r in siblings)
    return f'a[href^="{prefix}"]:not([data-nav-item]){nots}'


def _list_page_for(record_page: dict, pages: dict) -> dict | None:
    """The page a person opens this record from: a list of the same entity."""
    entity = (record_page.get("data") or {}).get("primaryEntity")
    for page in pages.values():
        if "[" in str(page.get("route") or ""):
            continue
        if page.get("pattern") == "entity_list" and (page.get("data") or {}).get("primaryEntity") == entity:
            return page
    # NOT EVERY LIST IS DECLARED AS ONE (Tasklane's "Boards Dashboard" lists the boards but is a dashboard): the page at the
    # record's parent address (`/boards` for `/boards/[id]`) is where a person opens it from. Without it the journey never
    # went to a list, found no record to open, and "Edit task" / "Move task" were looked for on the page it signed in to.
    parent = str(record_page.get("route") or "").split("[", 1)[0].rstrip("/")
    for page in pages.values():
        if parent and str(page.get("route") or "") == parent:
            return page
    return None


def _press(raw: dict, page: dict, workflow: dict, does: str) -> list[Step]:
    """The button the step names, and what its workflow must have done."""
    label, per_row = _action_label(page, raw.get("section"), does, str(workflow.get("name") or ""))
    if label is None:
        return []  # the Blueprint names a workflow but no button we can find
    table, delta = _row_effect(workflow)
    # AN EDIT OR A MOVE ADDS AND REMOVES NO ROW: its effect is that a row is no longer what it was. Such a workflow also needs its
    # input given: a form for its fields, or a choice (the column to move to) from the menu its button opens.
    updated = _update_table(workflow) if table is None else None
    form = _needs_a_form(workflow)
    derived = not form and _data_fields(workflow) >= 2 and updated is not None        # a form nobody said was a form: skipped if none opens
    form = form or derived
    choice = not form and updated is not None and _needs_a_choice(workflow)
    counts = table is not None
    # A page that IS the form (`/boards/new`) is already open on arrival: there is no button to press first,
    # only the form to fill and submit. Pressing its own submit button on an empty form asks for errors.
    on_the_form = page.get("pattern") == "form" and form

    steps: list[Step] = []
    if counts:
        steps.append(Step(kind="remember_count", name=f"Count {table} before",
                          entity_filter=EntityFilter(entity=table)))
    elif updated:
        steps.append(Step(kind="remember_count", name=f"Note the {updated} as they are",
                          entity_filter=EntityFilter(entity=updated)))
    if not on_the_form:
        steps.append(Step(
            kind="click", name=does,
            locator=Locator(role="button", label=label),
            optional=per_row, timeout_ms=15_000, workflow=str(workflow.get("id") or "") or None,
            # A button that runs a workflow outright may ask "are you sure?" first.
            # One that opens a form (or a menu of choices) is not asking that; its dialog is the form.
            confirms=not (form or choice),
        ))
    if choice:
        steps.append(Step(kind="pick_option", name="Choose where to", timeout_ms=15_000, optional=True))
    if form:
        # The workflow runs when the form is submitted, so a person fills it and
        # submits it. The row count after is then a fair thing to ask of the app:
        # the test did what the person would, rather than pressing the opener and
        # standing in front of an open form (Gather's "New event").
        steps.append(Step(kind="fill_form", name=f"Fill in and submit the {label} form",
                          submit=True, timeout_ms=15_000, optional=derived))
    if updated and not counts:
        steps.append(Step(kind="assert_rows_changed", name=f"{workflow.get('name') or 'The workflow'} changed the saved {updated}",
                          entity_filter=EntityFilter(entity=updated), timeout_ms=15_000))
    if counts:
        steps.append(Step(
            kind="assert_count_change", name=f"{workflow.get('name') or 'The workflow'} changed {table} by {delta:+d}",
            entity_filter=EntityFilter(entity=table), value=delta, timeout_ms=15_000,
        ))
    return steps


def _action_label(page: dict, section_key: Any, does: str, workflow_name: str = "") -> tuple[str | None, bool]:
    """(label, is_on_a_list_row): the page's action the step's own words name, else the one the
    step's WORKFLOW is named for.

    A flow step is written as a sentence ("names the new board and creates it"), and the button as a
    label ("Create board"): the label is not in the sentence, so nothing was pressed and the journey
    passed without creating anything. The workflow the step runs is "Create Board": that is the label."""
    said = does.lower()
    best: tuple[str, bool] | None = None
    sections = [s for s in page.get("sections") or [] if isinstance(s, dict)]
    sections.sort(key=lambda s: s.get("key") != section_key)  # the named section first
    for section in sections:
        for action in section.get("actions") or []:
            label = action if isinstance(action, str) else str((action or {}).get("label") or "")
            if label and label.lower() in said and (best is None or len(label) > len(best[0])):
                best = (label, section.get("shows") == "list")
    if best is None and workflow_name:
        for section in sections:
            for action in section.get("actions") or []:
                label = action if isinstance(action, str) else str((action or {}).get("label") or "")
                if label and label.lower() == workflow_name.strip().lower():
                    return label, section.get("shows") == "list"
    return best if best else (None, False)


def _row_effect(workflow: dict) -> tuple[str | None, int]:
    """(table, +1/-1) for the first insert or delete the workflow performs."""
    for step in workflow.get("steps") or []:
        cfg = step.get("config") or {}
        kind, table = cfg.get("actionType"), cfg.get("table")
        if table and kind == "db_insert":
            return str(table), 1
        if table and kind == "db_delete":
            return str(table), -1
    return None, 0


def _update_table(workflow: dict) -> str | None:
    """The table the workflow UPDATES, when it adds and removes nothing: what an edit or a move is."""
    for step in workflow.get("steps") or []:
        cfg = step.get("config") or {}
        if cfg.get("actionType") == "db_update" and cfg.get("table"):
            return str(cfg["table"])
    return None


def _data_fields(workflow: dict) -> int:
    """How many values (not records) the workflow is given: what a person has to type or choose."""
    return len([i for i in workflow.get("inputs") or [] if isinstance(i, dict) and i.get("kind") == "field"])


def _needs_a_choice(workflow: dict) -> bool:
    """One choice among a few (move to Doing, Done), given to a record: a menu, not a form."""
    fields = [i for i in workflow.get("inputs") or [] if isinstance(i, dict) and i.get("kind") == "field"]
    return len(fields) == 1 and bool(fields[0].get("options")) and any(
        isinstance(i, dict) and i.get("kind") == "record" for i in workflow.get("inputs") or [])


def _needs_a_form(workflow: dict) -> bool:
    detail = str((workflow.get("trigger") or {}).get("detail") or "").lower()
    return "form" in detail


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "flow"
