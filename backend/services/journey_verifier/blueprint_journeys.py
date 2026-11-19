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
* A workflow whose trigger is "submits the form" needs a form filled; the test
  presses the button that opens it and asserts no row count, because a count that
  could not change would fail the app for the test's own gap.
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


def journeys_from_blueprint(doc: dict[str, Any]) -> list[Journey]:
    """One journey per Blueprint flow, in the Blueprint's own order.

    The order matters: journeys run one after another against one database, so
    "Join an event" before "Cancel a plan" leaves the plan the second one cancels.
    """
    pages = {str(p.get("id")): p for p in doc.get("pages") or [] if isinstance(p, dict)}
    workflows = {str(w.get("id")): w for w in doc.get("workflows") or [] if isinstance(w, dict)}
    roles = {str(r.get("id")): r for r in doc.get("roles") or [] if isinstance(r, dict)}
    out: list[Journey] = []
    for flow in doc.get("flows") or []:
        if not isinstance(flow, dict) or not flow.get("steps"):
            continue
        journey = _journey(flow, pages, workflows, roles)
        if journey is not None:
            out.append(journey)
    return out


# ── one flow ─────────────────────────────────────────────────────────────────

def _journey(flow: dict, pages: dict, workflows: dict, roles: dict) -> Journey | None:
    steps: list[Step] = [Step(kind="login_as", name="Sign in", email="", password="")]
    at: str | None = None  # the route the browser is on
    for raw in flow.get("steps") or []:
        page = pages.get(str(raw.get("page")))
        if not page or not page.get("route"):
            continue
        route = str(page["route"])
        does = str(raw.get("does") or "").strip() or route

        if "[" in route:
            if route != at:  # already on this record page: nothing to open
                if at is None or "[" in at:
                    opener = _list_page_for(page, pages)
                    if opener is not None:
                        steps.append(Step(kind="visit", name=f"Open {opener['route']}", route=str(opener["route"])))
                        at = str(opener["route"])
                if at is not None and "[" not in at:
                    prefix = route.split("[", 1)[0]
                    steps.append(Step(
                        kind="click", name=does,
                        locator=Locator(css=f'a[href^="{prefix}"]'), timeout_ms=15_000,
                    ))
                    steps.append(Step(kind="wait_for_route", name=f"Reached {prefix}...", route=prefix))
                    at = route
        elif route != at:
            steps.append(Step(kind="visit", name=does, route=route))
            steps.append(Step(kind="wait_for_route", name=f"Reached {route}", route=route))
            at = route

        workflow = workflows.get(str(raw.get("workflow") or ""))
        if workflow is not None:
            steps.extend(_press(raw, page, workflow, does))

    if len(steps) <= 1:
        return None  # a flow whose pages are all missing has nothing to walk
    steps.append(Step(kind="assert_no_console_errors", name="No errors in the console"))
    role = roles.get(str(flow.get("role"))) or {}
    return Journey(
        slug=_slug(str(flow.get("name") or flow.get("id") or "flow")),
        name=str(flow.get("name") or flow.get("id")),
        actor=str(role.get("name") or "Member"),
        steps=steps,
        tags=["primary", "blueprint", f"flow:{flow.get('id')}"],
    )


def _list_page_for(record_page: dict, pages: dict) -> dict | None:
    """The page a person opens this record from: a list of the same entity."""
    entity = (record_page.get("data") or {}).get("primaryEntity")
    for page in pages.values():
        if "[" in str(page.get("route") or ""):
            continue
        if page.get("pattern") == "entity_list" and (page.get("data") or {}).get("primaryEntity") == entity:
            return page
    return None


def _press(raw: dict, page: dict, workflow: dict, does: str) -> list[Step]:
    """The button the step names, and what its workflow must have done."""
    label, per_row = _action_label(page, raw.get("section"), does)
    if label is None:
        return []  # the Blueprint names a workflow but no button we can find
    table, delta = _row_effect(workflow)
    counts = table is not None and not _needs_a_form(workflow)

    steps: list[Step] = []
    if counts:
        steps.append(Step(kind="remember_count", name=f"Count {table} before",
                          entity_filter=EntityFilter(entity=table)))
    steps.append(Step(
        kind="click", name=does,
        locator=Locator(role="button", label=label),
        optional=per_row, timeout_ms=15_000,
        # A button that runs a workflow outright may ask "are you sure?" first.
        # One that opens a form is not asking that; its dialog is the form.
        confirms=not _needs_a_form(workflow),
    ))
    if counts:
        steps.append(Step(
            kind="assert_count_change", name=f"{workflow.get('name') or 'The workflow'} changed {table} by {delta:+d}",
            entity_filter=EntityFilter(entity=table), value=delta, timeout_ms=15_000,
        ))
    return steps


def _action_label(page: dict, section_key: Any, does: str) -> tuple[str | None, bool]:
    """(label, is_on_a_list_row): the page's action the step's own words name."""
    said = does.lower()
    best: tuple[str, bool] | None = None
    sections = [s for s in page.get("sections") or [] if isinstance(s, dict)]
    sections.sort(key=lambda s: s.get("key") != section_key)  # the named section first
    for section in sections:
        for action in section.get("actions") or []:
            label = action if isinstance(action, str) else str((action or {}).get("label") or "")
            if label and label.lower() in said and (best is None or len(label) > len(best[0])):
                best = (label, section.get("shows") == "list")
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


def _needs_a_form(workflow: dict) -> bool:
    detail = str((workflow.get("trigger") or {}).get("detail") or "").lower()
    return "form" in detail


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "flow"
