"""The UI engineer — pages written as React, checked by the compiler.

Two agents:

* ``ui_director`` — one call for the whole application, before any page. It
  decides what the product should feel like and the conventions every page
  follows (header rhythm, where filters and the primary action live, how
  empty and error states read, density). Writes `composition.vision` and
  `composition.conventions`.
* ``ui_engineer`` — one call per page. It writes the page as two modules,
  `load.ts` (server: what the page shows, read through the typed SDK) and
  `view.tsx` (client: the screen, from the app's UI kit and the component
  library). Writes `pageCode`.

WHAT IT MAY SAY IS WHAT THE APPLICATION HAS. The SDK (`app_sdk`) types every
entity, workflow input and page route from the Blueprint, and each page is
type-checked against it before it is accepted: a field the entity lacks, a
form that leaves a workflow input out, a link to a route that does not exist,
a component prop that is not there — each is a compiler error, returned to
the author verbatim to fix. The compiler runs here, in the author's own
worker, so pages are checked in parallel and never queue behind the writer.

A page whose code never compiles keeps its `pageLayouts` tree — every page
has one — so a refused page is plainer, never missing.
"""
from __future__ import annotations

from services.proc_compat import tool
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

from services.blueprint.app_sdk import (
    code_page_files, project_app_sdk, sdk_reference,
)
from services.blueprint.design_theory import COLOUR_IN_USE, PERCEPTION, USABILITY
from services.blueprint.repeated_sections import drop_repeated_sections
from services.blueprint.tsc_gate import tsc_slot
from services.build_usage import carrying
from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

#: How many times one call's code goes back to its author with the compiler's
#: errors before the call gives up (and the node's own retry takes over).
COMPILE_ROUNDS = 3

#: The kit a view composes from, relative to the backend. Read, not listed, so
#: the prompt names exactly what the scaffold ships.
_UI_KIT = Path(__file__).resolve().parents[2] / "templates/app-foundation/src/components/ui"
_SDK_TEMPLATE = Path(__file__).resolve().parents[2] / "templates/app-foundation/src/sdk"

#: WHAT A PAGE MAY SAY BACK ABOUT ITS OWN DESIGN. The writer is the one agent
#: that sees the page as a page, and it could only implement what the
#: direction and the plan decided: it had no way to say "not here", no way to
#: leave something out, and nowhere to put a colour the palette lacked. These
#: three make each of those a move it can make, on the record.
_PAGE_JUDGEMENT: dict[str, Any] = {
    "departures": {
        "type": "array",
        "description": (
            "Each place you did NOT follow the direction or the planned sections, with why, in "
            "terms of this page's job. The direction is this application's default and you may "
            "depart from it where the page is better for it — say so here, every time."),
        "items": {
            "type": "object", "additionalProperties": False, "required": ["from", "why"],
            "properties": {"from": {"type": "string", "description": "What you did not follow."},
                           "why": {"type": "string", "description": "Why this page is better for it."}},
        },
    },
    "removed": {
        "type": "array",
        "description": (
            "What you deliberately left out, each with why it earns nothing HERE. Taking "
            "something away is the commonest way to improve a crowded screen. Never something "
            "this page's contract requires — a control that runs a workflow, a field a person "
            "must fill, a section the page exists to show."),
        "items": {
            "type": "object", "additionalProperties": False, "required": ["what", "why"],
            "properties": {"what": {"type": "string", "description": "The control, field or section."},
                           "why": {"type": "string", "description": "Why it earns nothing on this page."}},
        },
    },
    "needsColours": {
        "type": "array",
        "description": (
            "Colours this page needs that no role and no kit entry gives it. You still never "
            "write a hex in the markup: declare it here and reach it as "
            "`bg-[var(--kit-<name>)]`, so it is themeable like every other colour."),
        "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "value", "why"],
            "properties": {"name": {"type": "string", "description": (
                "camelCase. The property is written under its kebab: declare `tableStripe` and "
                "write `bg-[var(--kit-table-stripe)]`.")},
                           "value": {"type": "string", "description": "A `#rrggbb`."},
                           "why": {"type": "string", "description": "The job it does."}},
        },
    },
}

PAGE_CODE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["rationale", "load", "view"],
    "properties": {
        "rationale": {"type": "string",
                      "description": "Two or three sentences: the layout you chose and why, for this page's users."},
        "load": {"type": "string", "description": "The full contents of load.ts."},
        "view": {"type": "string", "description": "The full contents of view.tsx."},
        **_PAGE_JUDGEMENT,
    },
}

#: The reply when the page already has code — a change Smith was asked for, a
#: compile error to fix, a reviewer's send-back. EDITS, NOT THE PAGE AGAIN.
#: Every round used to return both files whole: a request to make three
#: fields linked dropdowns came back as 16,438 characters three times over
#: (live, 2026-09-28 — one round to add the change, one to fix a missing
#: first line, one for the reviewer), 60-80s a round, and output is what a
#: run pays for. An edit quotes the text it replaces, so the rest of the page
#: is untouched by construction rather than by the writer's restraint.
PAGE_EDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["rationale", "edits", "load", "view", "needs"],
    "properties": {
        "rationale": {"type": "string", "description": "One or two sentences: what you changed and why."},
        "edits": {
            "type": "array",
            "description": "The changes, applied in order to the current files.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["file", "find", "replace"],
                "properties": {
                    "file": {"type": "string", "enum": ["load", "view"]},
                    "find": {"type": "string", "description": (
                        "Text copied exactly from the current file, whitespace included, long "
                        "enough to occur exactly once.")},
                    "replace": {"type": "string", "description": "What it becomes."},
                },
            },
        },
        "load": {"type": "string", "description": (
            "Empty — unless load.ts is being rewritten whole, then its full contents.")},
        "view": {"type": "string", "description": (
            "Empty — unless view.tsx is being rewritten whole, then its full contents.")},
        "needs": {
            "type": "array",
            "description": (
                "Each change to records the brief asks for that none of the application's "
                "workflows makes, in a few words (\"delete a Worker\"). Empty when every change "
                "runs a listed workflow. When it is not empty, nothing is written: the missing "
                "workflow is added first and the page is changed after."),
            "items": {"type": "string"},
        },
        **_PAGE_JUDGEMENT,
    },
}


class NeedsWorkflow(RuntimeError):
    """The change asks for records to change in a way no workflow does. Carries
    what is needed, in the writer's words, so the workflow is added first."""

    def __init__(self, needs: list[str]):
        self.needs = [str(n).strip() for n in needs if str(n).strip()]
        super().__init__("needs a workflow that does not exist yet: " + "; ".join(self.needs))


class EditsDidNotApply(ValueError):
    """An edit's `find` is not in the file exactly once; nothing was applied."""


def edit_schema(parts: Iterable[str] = ()) -> dict[str, Any]:
    """The edit reply, able to name a split screen's parts (`part:<key>`)."""
    keys = list(parts)
    if not keys:
        return PAGE_EDIT_SCHEMA
    schema = json.loads(json.dumps(PAGE_EDIT_SCHEMA))
    schema["properties"]["edits"]["items"]["properties"]["file"]["enum"] = (
        ["load", "view"] + [f"part:{k}" for k in keys])
    return schema


def _judgement(reply: dict) -> dict:
    """What the page said about its own design, kept on its Blueprint row.

    Dropped silently before: the writer could say it and nothing stored it,
    so a departure could not be argued with and a removal could not be told
    apart from a loss.
    """
    def rows(key: str, fields: tuple[str, ...]) -> list[dict]:
        out = []
        for row in (reply.get(key) or []):
            if not isinstance(row, dict):
                continue
            got = {f: str(row.get(f) or "").strip() for f in fields}
            if all(got.values()):
                out.append(got)
        return out

    return {"departures": rows("departures", ("from", "why")),
            "removed": rows("removed", ("what", "why")),
            "needsColours": [c for c in rows("needsColours", ("name", "value", "why"))
                             if re.fullmatch(r"#[0-9a-fA-F]{6}", c["value"])]}


def _file_label(key: str) -> str:
    return "load.ts" if key == "load" else "view.tsx" if key == "view" else f"parts/{key[5:]}.tsx"


def apply_edits(current: dict, edits: list[dict]) -> dict[str, str]:
    """``{"load": …, "view": …, "part:<key>": …}`` with each edit applied in
    order, or raise `EditsDidNotApply` naming every edit that could not be —
    all or nothing, so a half-applied change is never compiled as if it were
    the page. A split screen's parts are edited as `part:<key>`."""
    files = {"load": str(current.get("load") or ""), "view": str(current.get("view") or "")}
    files.update({f"part:{k}": str(v or "") for k, v in (current.get("parts") or {}).items()})
    problems: list[str] = []
    for i, e in enumerate(edits, 1):
        key = str(e.get("file") or "view")
        if key not in files:
            key = "load" if key == "load" else "view"
        name = _file_label(key)
        find, replace = str(e.get("find") or ""), str(e.get("replace") or "")
        if not find:
            problems.append(f"edit {i} ({name}): `find` is empty — quote the text it replaces.")
            continue
        n = files[key].count(find)
        if n != 1:
            head = find.strip().splitlines()[0][:80] if find.strip() else find[:80]
            problems.append(
                f"edit {i} ({name}): `find` occurs {n} times" + (" — copy it exactly from the current code"
                                                                  if n == 0 else " — include more of the "
                                                                  "surrounding lines so it is unique")
                + f" (it begins `{head}`).")
            continue
        files[key] = files[key].replace(find, replace, 1)
    if problems:
        raise EditsDidNotApply("\n".join(problems))
    return files


def _use_client_first(view: str) -> str:
    """The first line a view must have, put there rather than asked for — a
    round of the model to add one fixed line is a round of the whole page."""
    if view.strip() and not view.lstrip().startswith(('"use client"', "'use client'")):
        return '"use client";\n' + view
    return view


#: What the writer decides BEFORE it writes, in a call of its own.
#:
#: Thinking and code come out of one budget (`max_tokens` caps both, and this
#: model takes no separate thinking budget), so on a page the Blueprint leaves
#: open — no entity, no workflows, a direction full of interacting conditions —
#: deliberation takes a share nobody chose. The same Calculator page, same
#: prompt, same 64,000: once it left room and wrote 3,200 tokens of code; once
#: it started writing and was cut off mid-string; twice it never began.
#:
#: So the deciding is asked for on its own, in a budget that cannot swallow
#: the page, and its answer is handed to the writer as input. What was
#: variance becomes two bounded steps.
PAGE_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["state", "sections", "behaviours"],
    "properties": {
        "state": {"type": "string",
                  "description": "The state this page holds and how it changes, in a sentence or two. "
                                 "'None — it renders what load.ts fetched' is a complete answer."},
        "sections": {"type": "array", "items": {"type": "string"},
                     "description": "The parts of the page, top to bottom, each named in a few words."},
        "behaviours": {"type": "array", "items": {"type": "string"},
                       "description": "One line per rule the code must satisfy, in the order you will write "
                                      "them. Say how, not that: 'divide by zero sets display to Error and "
                                      "leaves the expression', not 'handle errors'."},
    },
}

#: The plan is a page's decisions, not its code: a few hundred tokens of
#: answer. The budget is what stops the deciding running away, so it is small
#: on purpose — and it is spent whether or not the writing goes well.
PLAN_MAX_TOKENS = 8000

#: What a page costs to WRITE, once the deciding is done.
#:
#: Measured over every page this system has written: the largest — a record
#: workspace with fifteen facts and ten workflows — is 18,984 characters, and
#: the median page is 12,400. As a JSON reply that is ~8,000 output tokens,
#: which is what the Calculator's page came to when it was finally written.
#: 24,000 is three times the median and still leaves room to think; 64,000 is
#: room to think INSTEAD of writing, which is what it was used for.
WRITE_MAX_TOKENS = 24000
#: The effort the WRITE call runs at once a plan is in hand. `low` was chosen
#: on one calculator page (2026-09-21) for cost and time; whether it costs
#: design quality is an A/B question, and this is the knob it turns.
WRITE_EFFORT = "low"

#: The page rhythm's vocabulary: each decision, its options, and what the
#: page author does with each. One place, read by the direction agent's
#: schema, its brief, the page prompt and the fallback.
RHYTHM_OPTIONS: dict[str, dict[str, str]] = {
    "header": {
        "eyebrow-title": "a small eyebrow line (where you are) over the title, the one primary action on the right",
        "title-only": "a large title with a one-line description under it; the primary action on the line below, left",
        "band": "a full-width band at the top in `bg-brand-gradient` holding the title and the primary action; content starts under it",
        "compact": "one line: title on the left, actions inline on the right, a hairline under it — no eyebrow, no description",
    },
    "lead": {
        "dark-card": "one card in `bg-inverse text-inverse-foreground`",
        "gradient-band": "one band in `bg-brand-gradient`, full width, its facts in large type",
        "outlined-panel": "one panel on `bg-card` with a 2px `border-primary` left edge — no dark fill",
        "type-only": "no container: the fact in `font-heading` display size (text-4xl) with its label above it and its action beside it",
    },
    "lists": {
        "table": "a table inside a card: columns, a header row, sortable where it matters",
        "cards": "a responsive grid of cards, one per record, the label as the card title and two or three facts under it",
        "rows": "borderless rows separated by `divide-y`, each a flex line — label left, facts and status right — no card around the list",
    },
    "figures": {
        "tiles": "a grid of tiles on `bg-card`, each a label and a big number",
        "strip": "one horizontal strip on `bg-muted`: the figures side by side, separated by `divide-x`, no tiles",
        "inline": "the figures inline under the page title as `label · value` pairs in `text-muted-foreground` — no tiles, no strip. "
              "A DASHBOARD IS THE EXCEPTION: its KPI widgets are the page, drawn as tiles (`<WidgetView />`, with their change "
              "against the period before), whatever this says for other pages",
    },
    "sections": {
        "cards": "each section a card on `bg-card` with a `CardHeader`",
        "open": "no cards: a section is an `h2` in `font-heading` with a hairline under it and its content on the page ground",
        "dense": "tight panels with 12px padding and `bg-muted/40`, separated by `space-y-2` — for a screen worked all day",
    },
}

#: What a Blueprint gets when its direction states no rhythm — the anatomy
#: every app had before this existed, so nothing regresses.
RHYTHM_DEFAULT: dict[str, str] = {"header": "eyebrow-title", "lead": "dark-card", "lists": "table",
                                  "figures": "tiles", "sections": "cards"}


def derive_rhythm(doc: dict) -> dict[str, str]:
    """The rhythm the pages follow: the direction's own when it states one;
    otherwise read off the design (density, personality) so that even a build
    whose direction step was skipped does not get the default anatomy."""
    comp = doc.get("composition") or {}
    stated = comp.get("rhythm") if isinstance(comp.get("rhythm"), dict) else {}
    out = dict(RHYTHM_DEFAULT)
    design = doc.get("designSystem") or {}
    density = str(design.get("informationDensity") or "comfortable")
    personality = str(design.get("visualPersonality") or "").lower()
    if density == "compact":
        out.update(header="compact", figures="strip", sections="dense", lead="outlined-panel")
    elif any(w in personality for w in ("warm", "editorial", "playful", "friendly", "consumer")):
        out.update(header="band", lead="gradient-band", lists="cards", sections="open", figures="inline")
    elif any(w in personality for w in ("stark", "minimal", "utility", "quiet")):
        out.update(header="title-only", lead="type-only", lists="rows", sections="open")
    for key, options in RHYTHM_OPTIONS.items():
        if str(stated.get(key) or "") in options:
            out[key] = str(stated[key])
    return out


def _rhythm(doc: dict) -> str:
    """The rhythm as the page author reads it: each decision with what to do."""
    r = derive_rhythm(doc)
    return "\n".join(f"- {key}: `{r[key]}` — {RHYTHM_OPTIONS[key][r[key]]}" for key in RHYTHM_OPTIONS)


DIRECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["vision", "conventions", "rhythm"],
    "properties": {
        "rhythm": {
            "type": "object", "additionalProperties": False, "required": list(RHYTHM_OPTIONS),
            "properties": {key: {"type": "string", "enum": list(opts)} for key, opts in RHYTHM_OPTIONS.items()},
        },
        "vision": {"type": "string"},
        "conventions": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["topic", "rule"],
                      "properties": {"topic": {"type": "string"}, "rule": {"type": "string"}}},
        },
    },
}


# ---------------------------------------------------------------------------
# What the engineer is told
# ---------------------------------------------------------------------------

def _app_kit_block(doc: dict) -> str:
    """THIS application's own parts, above the house kit — because they come
    first. The kit engineer wrote them from the same direction and rhythm this
    page is held to, so a page that builds its own panel beside them is a page
    that disagrees with every other page of the product."""
    from services.blueprint.component_kit import kit_declarations, kit_vocabulary

    vocabulary = kit_vocabulary(doc)
    if not vocabulary:
        return ""
    shapes = kit_declarations(doc)
    return (
        "# This product's own parts — compose from these first\n"
        "Written once for THIS application, from the same direction and rhythm you are held\n"
        "to, and used by every other page. They carry the product's colours, depth and\n"
        "spacing already, so reach for one before building the same thing again: a page that\n"
        "draws its own panel beside these is the page that does not match the rest.\n"
        "Where none fits, write your own markup in the token classes as usual.\n"
        f"```ts\n{vocabulary}\n```\n"
        + (
            # THE SHAPES, NOT ONLY THE NAMES. You cannot open these files or
            # change them, so a field you guess at is a compile error you
            # cannot fix — and a cast that silences it is a crash.
            "Their shapes — exactly what each one takes and returns. A field that is not\n"
            "written here does not exist, and you cannot add it: these files are not yours to\n"
            "edit. Derive what you need from the fields that ARE here, in the page, and never\n"
            "cast an error away.\n"
            f"```ts\n{shapes}\n```\n" if shapes else "")
    )


def _kit_exports() -> str:
    lines = []
    for f in sorted(_UI_KIT.glob("*.tsx")):
        src = f.read_text(encoding="utf-8")
        names: list[str] = []
        for block in re.findall(r"export\s*\{([^}]+)\}", src):
            names += [n.strip() for n in block.split(",") if n.strip() and "Variants" not in n]
        if names:
            lines.append(f'  import {{ {", ".join(names)} }} from "@/components/ui/{f.stem}";')
    return "\n".join(lines)


SDK_GUIDE = """\
// ---- @/sdk/server — load.ts only. Every read runs as the signed-in user. ----
interface PageContext { params: Record<string, string>; searchParams: Record<string, string | undefined>; user: SessionUser | null }
interface SessionUser { id: string; name: string | null; email: string | null; role: string | null }
type Where<E> = Partial<{ [field of E]: string | number | boolean }>          // equality filters
interface ListOptions<E> { where?: Where<E>; search?: string; sort?: field of E; order?: "asc" | "desc"; limit?: number /* ≤200, default 50 */; page?: number }
interface Page<T> { rows: T[]; total: number; page: number; limit: number }
interface SeriesPoint { label: string; value: number }

currentUser(): Promise<SessionUser | null>
list(entity, opts?: ListOptions): Promise<Row[]>
listPage(entity, opts?: ListOptions): Promise<Page<Row>>
record(entity, id: string | undefined): Promise<Row | null>
recordsById(entity, ids: (string | null | undefined)[]): Promise<Record<id, Row>>   // the rows foreign keys point at — show a related record by NAME
near(entity, locationField, from: GeoPoint | null, { where?, radiusKm?, limit? }?): Promise<(Row & { distanceKm: number | null })[]>   // closest first
whereAmI(ctx): Promise<GeoPoint | null>     // the reader: ?near= (set by <NearMe />), else their account's location
distanceKm(a, b): number | null;  formatDistance(km): string   // "0.4 mi" — also from "@/sdk/client"
count(entity, where?): Promise<number>   // a foreign key in where may be { in: "Entity", where: {...} }: rows whose key points at a matching record
total(entity, fn: "sum" | "avg" | "min" | "max", numericField, where?): Promise<number>   // same where
series(entity, { groupBy: field; bucket?: "day" | "week" | "month"; fn?: "count" | "sum" | "avg" | "min" | "max"; field?: numericField }): Promise<SeriesPoint[]>
query(entity, { measures: { [key]: { fn: "count" } | { fn: "count_distinct" | "min" | "max", field } | { fn: "sum" | "avg", field: numericField } };
                dimensions?: [field | { field, bucket?: "day" | "week" | "month" | "quarter" | "year" }
                              | { field: numericField, ranges: { label?, from?, to? }[] }, …at most 2];
                where?; range?: { from?: iso; to?: iso }; timeField?; window?: "today" | "week" | "month" | "last_7_days" | "last_30_days" | "year";
                sort?: { by, order? }; limit? }): Promise<QueryRow[]>   // `window` keeps the rows to that period on timeField
   Measures by dimensions, one GROUP BY: query("Order", { measures: { revenue: { fn: "sum", field: "total" } },
   dimensions: [{ field: "placedAt", bucket: "month" }, "region"] }) → [{ placedAt: "2026-01", region: "EU", revenue: 1840 }, …].
   A bucketed date reads "2026-03-02" / "2026-03" / "2026-Q1" / "2026"; a foreign-key dimension also carries `<field>Label`.
   A number grouped into `ranges` (from ≤ value < to) reads as each band's label, bands in the order given — age groups,
   price bands; a value in no band is left out.
can(action, subject, ctx.user): Promise<boolean>     canSee({ page, section } | module, ctx.user): Promise<boolean>
   What the signed-in person may do, from the permission matrix — asked before reading what only
   some roles are shown.
myAccount(): Promise<Row | null>
   The signed-in person's own record — the account entity's row, whose id IS their login's id
   (`$user.id` in a workflow). Null when signed out or when the application has no account entity.
runWidget(widgets.x, { range?, where? }): Promise<WidgetData>      // WidgetData = { rows: QueryRow[]; value: number | null; previous?: number | null; delta?: number | null }
                                                                    // a metric read with `range` carries `delta` vs the period before (0.12 = up 12%); <WidgetView /> shows it
   Reads one of the page's declared widgets exactly as the Blueprint defines it. `value` is the number of a
   metric or gauge. `where` narrows it (a record page passes its own id: { customerId: params.id }).
similar(entity, { image?: ctx.searchParams.image, text?: ctx.searchParams.q, limit? }): Promise<{ rows: (Row & { similarity })[]; error: string | null }>
   Only for an entity whose type says "Findable by likeness". Rows closest first to the picture (or the
   words — they share one space). No image and no text is no rows. `error` is set when the service that
   compares pictures is not connected: show it. Show the order, not `similarity` — it is relative.
   `entity` is the entity's name as a string literal: list("Case", …). Rows are typed (Entities["Case"]).
   Dates arrive as ISO strings, numbers as numbers, optional fields as null.

// ---- @/sdk/client — view.tsx ----
useWorkflow(workflows.x, { successMessage?, redirectTo?, silent? })
   → { run(input): Promise<{ ok: boolean; result: Record<string, unknown>; error: string | null }>, pending: boolean, error: string | null }
   result.id is the id of the first record the run created (open it with href(pages.x, { id: result.id }));
   result.records maps each insert step's key to the id it created; result.status is "completed", or
   "paused" when the run waits on a person's task (the record exists; its id is still in result.id).
   On success the page's data refreshes (or it navigates to redirectTo) and a toast is shown.
   When the workflow's own rules refuse the input, `ok` is false and `error` is the workflow's
   sentence, shown as an error toast — `successMessage` is only ever shown for a real success.

useRuleHints(model, values, { id?, previous? }?) → { required(field), hidden(field), readonly(field), message(field), errors, pending }
   What the app's BUSINESS RULES say about the values being typed, asked of the rules themselves. A
   form that shows, hides or requires a field because of a rule asks here —
   `const rules = useRuleHints("<Model>", { <field>: <value as typed> })`, then
   `rules.required("<field>")` and `rules.message("<field>")` — and NEVER writes the rule's
   number or values into the page: the person changes rules in the Business Rules tab and the
   screen must follow at once. A form that EDITS an existing record passes its `id` (and the record
   as loaded as `previous`), so rules about a change are asked as a change, not as a new record.
   The save checks every rule anyway; this is only what the form shows.

<SignInForm submitLabel? className? look? submitIcon? words? beforeSubmit? />   // an `auth` login page: every way
   in this app offers (password, a link by email, the organisation's provider), signs in, sends each role home.
   `look`: AuthLook = { field?, label?, input?, button?, secondary?, note? } — this application's classes for the
   form's parts; each one given REPLACES the default, so write it whole (size, corner, border, focus, hover).
   `submitIcon` an icon after the action's words; `words` = { email?, password?, emailPlaceholder?,
   passwordPlaceholder? } in the product's own words; `beforeSubmit` something real above the action.
<SignUpForm submitLabel? className? columns?={1 | 2} look? submitIcon? words? beforeSubmit? />   // an `auth`
   signup page: the person's details + login,
   creates both, signs in, and sends them where a new account goes first. `signupFields` lists what it asks.
   `useSignIn()` / `useSignUp()` give the same with your own inputs, if the design needs them.

<WorkflowForm workflow={workflows.x} fields={{ …one entry per input… }} initial?={partial input}
              submitLabel? cancelHref? redirectTo? successMessage? columns?={1 | 2} onDone?={(r) => …} />
   The form marks the workflow's required inputs itself (an asterisk, and the browser holds an
   empty one back), shows the workflow's refusal, and clears after a create that stays on the
   page — do not add your own asterisks, required markers or reset logic.
   Each entry is either { value: … } (fixed — the record's id, a decided value; renders nothing)
   or a field: { label, kind?, options?, placeholder?, help? }, where kind follows the input's type:
     string   → "text" (default) | "textarea" | "email" | "date" | "time" | "datetime" | "select" | "password" | "url" | "tel"
                (a time of day is "time" — a picker whose value is 24-hour HH:MM — never text with a format hint)
     enum     → "select" with options (one per value, human labels)
     number   → "number" (min?, max?, step?)
     boolean  → "checkbox" | "switch"
     string[] → "tags" | "multiselect"
     an image field → "image" (picks, uploads, and sends the stored file's id)
   A record input (an id of another entity) is { label, kind: "select", options } with the
   options loaded in load.ts. Every REQUIRED input must have an entry — the compiler checks.

<WorkflowButton workflow={workflows.x} input={{ … }} variant?="primary" | "secondary" | "outline" | "ghost" | "danger"
                size?="sm" | "md" confirm?="Delete this case?" redirectTo? successMessage?>Label</WorkflowButton>

useCan() → { role, ready, can(action, subject), canSee({ page, section } | module), mayRun(workflows.x) }
<Can action? subject? see? run? otherwise?>…</Can>
   What the signed-in person may do, from the application's permission matrix — the same answer its
   server gives. <WorkflowForm /> and <WorkflowButton /> already leave themselves out for a role that
   may not run their process; any other control for an action (a link to an edit screen, a row's menu)
   asks `can("<action>", "<Entity>")`. Never compare the role's name in the page: who may do what is
   changed in the application's settings, and the page must follow without being rewritten.

A form input for an image field is kind: "image" (a picker that uploads); for any other stored file
(a document, a PDF) kind: "file", with accept?=".pdf,.docx" — never a text box for either. Show a stored
file with <a href={fileUrl(row.x)}>, an image with <Picture src={row.x} alt={row.name} className="h-40 w-full object-cover" />
(from "@/sdk"): the stored picture, or a designed stand-in in the app's own colours when the field is
empty. Never a bare <img> for an image field — seeded records carry no pictures, and a bare <img> is a
broken box with its alt text on every card.

<ImageSearch label?="Find products that look like this" />
   The search box for similar(): an upload that sets ?image= to the picked picture (and clears it).

// ---- @/sdk/i18n — view.tsx, only in an application shown in more than one language ----
const t = useT();  t({ en: "Orders", hi: "ऑर्डर" })
   The text in the language the person chose in the frame's switch; each key a language of the
   application. The frame holds the only switch — a page never draws one of its own.
<LanguageSwitch className? />
   That switch, for the sign-in and sign-up pages only: they have no frame.
<Sentence text="{name} replied to you {when}" name={row.name} when={ago} />
   A sentence with a value in it, written WHOLE with a {place} for each value: never text around
   {row.name}, whose pieces no translation can put in another language's order. Each value is
   shown in its place; a value that is itself a fixed text is a <Sentence text="…" /> too.
toShow("That code has expired.")
   A text the page shows later — an error put into state, a message kept for a toast — marked
   where it is written, so it is listed with the app's other words and shown translated.

// ---- @/sdk/camera — view.tsx, only on a page that uses the camera ----
<CameraCapture onCapture={(dataUrl) => …} label?="Take photo" facing?="environment" | "user" className? />
   The live camera: a viewfinder and a shutter. onCapture gets the frame as an image data URL — what a
   workflow's image input takes. Where the device has no camera or the person declines it, it offers a
   picture from the device instead, so the page needs no second path. There is no flash control.
   Each is ONE frame (4:5 unless className sizes it) with its own controls on it — the shutter, "Scan
   again" — so set it where the viewfinder goes and draw no shutter or frame of your own.
<BarcodeScanner onScan={({ value, format, image }) => …} label? className? />
   Reads a barcode or QR code from the live camera, continuously, and calls onScan once with the value,
   its format ("EAN-13", "UPC-A", "QR", "CODE-128", …) and `image`, the frame it was read from (an image
   data URL) — pass it on where a workflow can identify from a picture; "Scan again" starts over. Where there is no camera it
   says why — keep a typed entry beside it for that case.
   A page that takes a picture or reads a code uses these: never a placeholder frame standing in for a
   camera, and never a file picker labelled as one.

<WidgetView widget={widgets.x} data={props.x} height?={260} currency?="GBP" action?={<Link …/>} title?={false}
            onSelect?={(s) => router.push(href(pages.list, {}, { status: s.category }))} />
   Draws a declared widget as its card: a KPI tile, a gauge, a chart with a table toggle, or a list.
   The card shows the widget's own label and description as its title. Say a chart's name ONCE:
   either let the card title it, or head it yourself (a section heading) and pass title={false} —
   never both.

// ---- @/sdk — anywhere ----
Entity types (Case, User, …), `workflows`, `pages`, `href(page, params?, query?)`,
`fileUrl(row.photo)` — the src for an image field (a stored file's id), or null when it is empty;
`<Picture src={row.photo} alt={row.name} className=… />` — that picture, or a designed stand-in when empty,
e.g. href(pages.caseRecord, { id }) or href(pages.allCases, {}, { q: "late", status: "OPEN" }).
"""


LIBRARY_PALETTE = """\
import { Chart, MetricTile, Sparkline, Gauge, Kanban, Timeline, ActivityFeed, Calendar,
         DataGrid, DescriptionList, PersonCard, ApprovalStepper, Stepper, KeyValueList,
         MoneyDisplay, Tag, Progress as ProgressRing } from "@tentoroforge/library";

Every one of these renders on its own with plain props; pass resolved data, never
`{{binding}}` strings. Verified shapes:

  <Chart chartType="bar" | "line" | "area" | "pie" | "donut" | "funnel" | "radar" | "scatter" | "heatmap" | "treemap"
                   | "sunburst" | "graph" | "map"
         data={rows} xKey="placedAt" series={[{ name: "Revenue", dataKey: "revenue" }]}
         colorKey?="region" yKey? valueKey? sizeKey? labelKey? format?="number" | "currency" | "percent" | "duration"
         currency?="GBP" encoding?={{ stacked?, horizontal?, sorted?: "asc" | "desc", topN?, valueLabels? }}
         height={260} onSelect?={(s: ChartSelection) => …} />
      ECharts, themed from the app's tokens; colours come from a validated palette — do not pass them.
      Rows are QueryRow[] from `query()` (or SeriesPoint[] with xKey="label", dataKey "value").
      colorKey splits long-format rows into one series per value (a line per status); heatmap takes
      xKey + yKey + valueKey; scatter takes xKey + yKey (two measures), sizeKey for bubbles;
      sunburst nests xKey under colorKey like treemap; graph links xKey → yKey, valueKey the link's
      weight; map colours the country named (or ISO-coded) in xKey by valueKey.
      One value axis only — never plot two measures of different scale on one chart.
  <MetricTile label="Open cases" value={42} format="number" | "currency" | "percent"
              delta={{ value: 0.12, direction: "up" }} trend={[3, 5, 4, 7]} />
      delta.value is a FRACTION (0.12 = 12%). Omit delta when you have no comparison.
  <Sparkline data={[3, 5, 4, 7]} width={120} height={32} />
  <Gauge value={72} min={0} max={100} label="SLA met" unit="%" />
  <Kanban data={rows} groupBy="status" columnOrder={["OPEN", "IN_PROGRESS", "RESOLVED"]}
          cardTitle="title" cardDescription="requesterName" cardBadge="priority"
          cardHref="/cases/{{id}}" />      (cardHref is the one place `{{field}}` is allowed)
  <Timeline entries={[{ title, timestamp, description }]} />
  <ActivityFeed title="Activity" entries={[{ actorName, action, target, timestamp }]} />
  <Calendar events={rows} dateField="dueDate" titleField="title" view="month" | "week" | "agenda" />
  <DataGrid columns={[{ key: "title", label: "Title", sortable: true }]} rows={rows} rowKey="id" />
  <DescriptionList items={[{ label: "Guest", value: "Emma Clarke" }]} orientation="horizontal" />
      value is TEXT (a string or number) — it is printed, so a JSX value renders as
      "[object Object]". For a badge, a link or formatted markup in a value, write your
      own <dl> grid instead. The same holds for KeyValueList.
  <PersonCard name="Maya Patel" role="Case manager" email="maya@hotel.test" />
  <ApprovalStepper steps={[{ id: "a", label: "Submitted", status: "complete" | "current" | "pending" | "rejected" }]} />
  <KeyValueList items={[{ label: "Folio", value: "RSV-88037" }]} />      (value is text)
  <MoneyDisplay value={1240.5} currency="GBP" />
  <Tag label="Urgent" variant="default" | "primary" | "success" | "warning" | "danger" />

The library's props are typed loosely; the shapes above are the contract. Nothing else the
library exports is for a page (its other names are the engine's); what these do not cover,
you write yourself."""


DESIGN_PRINCIPLES = """\
What a finished page looks like:

- AN `auth` PAGE IS THE WHOLE SCREEN, and the one exception to the frame below:
  nothing wraps it, so it carries the product itself — beside or above the form.
  The page hands the view one full-height cell: fill it (`min-h-full`, or
  `min-h-dvh`). It is the first screen anyone sees, so it is DESIGNED, not framed:
  follow the brief's `signIn` — the design's own layout, words and trust marks.
  Its headline is the brand's one statement, set in `text-hero` (the size above
  display, kept for this and a landing hero), heavy and tight, with room around
  it; an eyebrow in `text-label` above it; the brand side given depth (the kit's
  brand surface when it has one, `bg-brand-gradient` otherwise).
  A `login` page places <SignInForm /> and links to the signup page; a `signup`
  page places <SignUpForm /> (it already asks for the person's own details and
  the login) and links to sign in. Both from "@/sdk/client". Never hand-roll the
  sign-in or the signup request, and never ask again for what the form asks — but
  THE FORM'S LOOK IS YOURS: pass the kit's `authLook` as `look` (or your own
  classes in the same shape), a `submitIcon`, the product's own `words`. Generous
  inputs, a confident action. Never a control the platform does not run, and
  never one the form already carries: its "Forgot password?" link and its
  two-step code (with "Trust this browser") are in it, so add no second "remember
  me" and no reset link of your own. Its `load` returns `{}` or
  what the page shows beside the form.
- THE FRAME IS NOT YOURS. The application wraps every page in its own frame —
  the sidebar for signed-in pages, the top bar for public ones — with the
  app's name or logo, the menu, and sign-in. Never draw a sidebar, a top
  navigation bar, an app-name or logo header, a menu of the app's pages, or a
  footer. A page that does looks different from its neighbours, and the app
  shows two menus. Your page is the content area: start with its own header.
  Links to related pages belong in the content (a back link, a "view all").
  The frame also sets the page's width and outer padding — do not wrap the
  page in a max-width container or add outer page padding; fill the width you
  are given (a narrow form may sit in a card of its own width inside it).

- ONE JOB, OBVIOUS. The page header says where you are and shows the one primary
  action for the page, built as the rhythm's `header` says. Secondary actions are
  outline or ghost buttons, never a row of equal primaries.
- THE ACCENT MARKS WHAT TO DO NOW — once per screen. The one action this screen is
  for (Submit claim, Book appointment, Send request) is the accent:
  <WorkflowButton variant="accent">, <WorkflowForm submitVariant="accent">, or your
  own `bg-accent text-accent-foreground` button. The active status or the selected filter
  chip is its tint: bg-accent-subtle text-accent-subtle-foreground. Everything
  else stays in the primary and the neutrals; an accent on every row is no accent.
- THE CONTENT PLAN IS THE PAGE. When the brief carries `content`, every fact in it
  is on the page, in its prominence: `lead` leads the screen, `key` facts sit with
  the title, `supporting` further down, `reassurance` beside the main action. Each
  comes with its `read` — do it in load.ts (in parallel) and show the value in
  words, labelled as the plan labels it. `process` facts are copy you write from
  `writeProcessCopyFrom`: plain sentences for the reader, true to those rules and
  steps. Add nothing the data cannot produce. And EACH FACT ONCE: where the brief's
  `sameFacts` says a fact is also a widget or a section, it is one drawing, not three.
- LEAD WITH WHAT MATTERS NOW. Before the list, decide what this person came to see
  first — the appointment that is next, the request waiting on them, the step
  not yet done — and give it its own place at the top, built as the rhythm's
  `lead` says (a dark card is `bg-inverse text-inverse-foreground`, supporting
  text `text-inverse-foreground/70`), with its facts in words ("Due in 1 day
  6 hrs · Mon 18:00") and its action. Then the rest, grouped by what the reader
  does with it (e.g. Active · Upcoming · Past), built as the rhythm's `lists`
  and `sections` say.
- PLACES ARE DISTANCES. A `location` is never shown as numbers or a map pin of
  someone's home: show how far it is (formatDistance → "0.4 mi"), rank lists with
  near(…, await whereAmI(ctx)), offer <NearMe /> beside the search on a list of
  nearby things, and in a form it is { label, kind: "location" } — the person
  shares an approximate position with a button.
- LIVE TRACKING is the one exception to "places are distances", and only while a
  job runs. When someone follows a person on the move — a delivery partner, a
  rider, a courier, a technician on the way — the job is ONE record (the order,
  the ride, the visit) and its id is the trip:
    the follower's screen: `<LiveTrackingMap entity="Order" trip={order.id} pickup={…} dropoff={…} />`
    the mover's screen for that job: `<ShareLocation entity="Order" trip={order.id} />` (a Start / End button)
  both from "@/sdk/tracking"; `entity` is the record's kind exactly as the data
  model names it. `pickup` and `dropoff` are the record's `location` values
  ({ lat, lng }); pass them as they are. The server decides who may follow (whoever
  may open the record) and who may share (the person the record names as being on
  the move), so a screen never checks that itself. Never build your own map pin,
  stream, timer or position fetch for a person — the component listens, moves
  the dot, says "Waiting for the driver…", greys it when the signal is lost and
  stops when the job ends. Show it only while the job is under way (accepted,
  on the way, picked up) and never after it is delivered, cancelled or done; a
  finished job shows a distance or nothing. Outside an active job or a duty
  shift (below) a person's position is still never shown.
- A FLEET ON ONE MAP is the other exception: when the request has drivers who go
  ONLINE and wait for work, and an admin or dispatcher who sees them all, each
  driver is their own record (a Driver entity), not a job.
    the admin's screen: `<FleetMap entity="Driver" kinds={filter} onSelect={(id) => open(id)} />`
    while the driver is online: `<FleetBeacon entity="Driver" trip={driver.id} />`
  both from "@/sdk/tracking". The driver's ONE online switch is the "Go online"
  WORKFLOW (and "Go offline" beside it); the beacon has no button of its own: it
  sends the phone's position by itself while it is on the screen, so show it only
  when the driver's status is online. Never add a second "Go online" control.
  `trip` is the driver's OWN record id. The map shows
  only the drivers that viewer may open, moving by themselves, coloured by the
  record's vehicle type, and drops anyone who goes offline or goes quiet; the
  server refuses a driver who is not approved or is offline, so do not check
  that on the screen. Put the switch only on the driver's own home screen, show
  "Go online" as disabled with the reason when the account is not approved, and
  pass `kinds` from the filter the admin picks ("Bike", "Auto", "Sedan", "SUV").
  Clicking a pin opens that driver's page. Never poll for positions, never draw
  your own pins, and never save the position as fields on the driver.
- ZONES (GEOFENCES) — when the request wants to know that a person or a vehicle ARRIVED at, LEFT or STAYED in a place
  (a delivery partner at the restaurant or the customer's door, a rider near the pick-up, a technician on site, a
  vehicle leaving a yard, staff at work), the zones and their screens already exist; never draw your own circle, test a
  distance, or read a position yourself. All from "@/sdk/geofence":
    the map of zones: `<GeofenceMap />`
    where an admin draws or reshapes one: `<GeofenceEditor onSaved={…} />` / `<GeofenceEditor zone={zone} />`
    what is happening now: `<GeofenceMonitor entity="Order" />`
    one record's history: `<GeofenceEventTimeline entity="Order" id={order.id} />`
    how a zone behaves and what it does: `<GeofenceSettings zone={zone} />` (zone from `useZones()`)
  Put the editor, the settings and the map on an admin screen; the monitor on the dispatcher's; the timeline on the
  record's own page. The server says who may change zones, so a screen never checks a role for it. A crossing is only
  where a phone SAYS it is: NEVER make an arrival complete an order, take a payment or mark someone present by itself —
  those need a confirmation that is not GPS (the customer's code, a manager's tap, a scan), and the settings screen asks
  for it. Say so in the copy ("Arrived — enter the code to finish"), not "Delivered".
- NAMES, NEVER IDS. A reader never sees an id or a shortened one ("Order #a1b2…"). A
  foreign key is shown as the record it points at — its name, its owner, its
  picture: load them with recordsById(Entity, rows.map(r => r.customerId)) in load.ts
  and show `customers[r.customerId]?.name`. A row that names a thing says which one.
- SAY WHAT HAPPENS NEXT. Before an action with consequences (a complaint, a payment,
  a cancellation) say plainly what it does and what follows — a short numbered
  "What happens next", or one reassuring line drawn from the app's own rules and
  steps. Copy is written for the person, in the domain's words.
- HIERARCHY BEFORE DECORATION. Size, weight and spacing carry the structure; colour
  is for meaning (status, priority, money in/out). Use tabular-nums for figures.
- THE GRADIENT HAS THREE HOMES, AND NO OTHERS. `bg-brand-gradient` (its text is
  already set) may paint the one leading card instead of bg-inverse, the sign-in
  page's brand panel, and a hero band at the top of a home or dashboard — one of
  these per screen at most, and where a photograph is given it goes UNDER the
  photo as its scrim (`bg-brand-gradient` on the container, the <img> at
  `opacity-80 mix-blend-multiply` or a `bg-gradient-to-t from-gradient-start/80`
  overlay). Never behind body text, tables, forms or lists; never `from-blue-500`.
  A number tile or a chart card stays on bg-card.
- PHOTOGRAPHS, WHERE THEY EARN THEIR PLACE. When the look names a photograph for a
  job, use it for that job and nothing else: `object-cover` in a container of
  fixed height (the brand panel, a 40-56 px-tall hero band on `md`, the empty
  state's picture), with `alt` as given and the credit in one small muted line —
  `Photo by <a href=link>Name</a> on Unsplash` — beside or under it. A page never
  loads a picture the look does not name, and never one from another host.
- REAL CONTENT, REAL STATES. Every list has an empty state that says what to do next
  (and offers the action). Every record page handles a missing optional field with
  a quiet em dash, not "null". Long text truncates with a title attribute.
- A NEWCOMER HAS NOTHING YET. The person who signed up a minute ago has no
  records, may belong to no group, and any field typed `| null` may be empty.
  `load` returns `null` only for a record named in the address that does not
  exist — never because the person has nothing yet (that answers "not found").
  When the person's own group or record is missing, show the step that gets them
  one; never fall back to another person's or another group's rows, and never
  call a method on a value that may be null.
- NUMBERS WITH CONTEXT. A figure is a label, a number and, where the data allows, a
  comparison or a sparkline, laid out as the rhythm's `figures` says. Money is
  formatted with its currency; dates with
  Intl.DateTimeFormat (en-GB unless the app says otherwise); relative times for
  recent events. EVERY date or time is formatted with an explicit locale AND an
  explicit `timeZone` (`"UTC"` unless the app says otherwise) — never
  `toLocaleString()`, `toLocaleDateString()` or `Intl.DateTimeFormat(undefined, …)`.
  The server and the person's browser differ in both, so the text rendered on
  the server never equals the text the browser renders, React reports "Hydration
  failed", and every control on the page then reads as broken. A date whose text
  carries a WEEKDAY or MONTH NAME is not safe even then: the server's Node and the
  browser carry different locale data (en-GB writes "Sun, 21 Jun" in one and
  "Sun 21 Jun" in the other), so build that text from `getUTCDay()`,
  `getUTCDate()`, `getUTCMonth()` and fixed arrays of names; a numeric date
  (`21/06/2026`) may use `toLocaleDateString("en-GB", { timeZone: "UTC" })`.
- STATUS AS A SYSTEM. Map each enum value to one tone once (a Record<Enum, string> of
  classes) and use it everywhere on the page: bg-success-subtle text-success-subtle-foreground,
  bg-warning-subtle text-warning-subtle-foreground, bg-destructive/10 text-destructive,
  bg-muted text-muted-foreground, bg-primary/10 text-primary.
- LISTS THAT WORK. Search box (writes ?q=), filter chips for the key enum (write
  ?status=), each record opening its page (href(pages.x, { id })), row actions for
  the workflows that act on one record — in the shape the rhythm's `lists` says
  (sortable columns where it is a table).
- PICTURES ARE SHOWN, NOT NAMED. An image field is a thumbnail (fileUrl) in a list
  and a real image on its record — never the id. The list of an entity that is
  "Findable by likeness" offers "Find similar": <ImageSearch /> beside the search
  box, and while ?image= (or ?q=) is set, the rows are similar()'s, closest first.
- MONEY SAYS ITS CURRENCY. A price is shown in the currency its record carries
  (Intl.NumberFormat with that currency), never a fixed symbol; amounts in different
  currencies are never added, compared or put in one range — group them by currency.
  A money field holds MAJOR units (12.50 is twelve and a half) in the application's
  currency (`CURRENCY` from "@/lib/money" when a record carries none): never divide
  or multiply by 100 to show it.
- NOTHING HIDES UNDER THE APP'S OWN BARS. On a phone the application's tab bar may sit on the
  bottom edge. A bar the page fixes to the bottom (a sticky primary action) sits above it —
  `bottom-[var(--app-bottom-inset,0px)]`, never `bottom-0` — and the page leaves that room under
  its last row.
- RECORD PAGES TELL THE STORY. Title with its status badge, key facts in a
  definition grid, the related records (notes, activity) as a timeline or table,
  and the actions available in the record's current state — nothing that cannot
  run now.
- FORMS ARE CALM. WorkflowForm with a sensible field order, the right `kind` per
  field, help text where a rule is not obvious, two columns on wide screens.
- RESPONSIVE. Mobile first: stack below `md`, grids above. Nothing overflows at
  375px; wide tables scroll horizontally inside their card.
- ACCESSIBLE. Real <button>/<a>, labels on inputs, aria-label on icon-only buttons,
  visible focus (`focus-visible:ring-2 ring-ring` on anything you build yourself),
  sufficient contrast (use the tokens). A button that picks one of several options
  (a segmented choice, a filter chip, a tab) says which is picked: `aria-pressed`
  on the picked one, or `role="tab"` with `aria-selected`.
- TOKENS, NOT HEX. Only the semantic classes, each for its job: bg-background (the
  ground), bg-card (panels), bg-muted / bg-secondary (quiet fills), text-foreground,
  text-muted-foreground, border, bg-primary / text-primary (brand, default button,
  links), bg-accent / bg-accent-subtle (what to do now, see above), bg-inverse (the
  one leading card), ring-ring, and the success / warning / destructive / info
  families. Never a hex colour or an arbitrary palette like bg-blue-500.
- AND THREE MORE, FOR THE QUIET PARTS A DENSE PAGE IS MOSTLY MADE OF. `text-faint`
  is a third level under text-muted-foreground — a timestamp, a unit, a count, the
  line a reader's eye skips. `text-brand` is the brand's hue at ink darkness, for a
  heading or a figure that should carry the brand without becoming a button.
  `border-hairline` is the line INSIDE a component — a table's row rules, a panel's
  internal divider — where plain `border` stays the edge of things. Two inks and one
  line is why a full page of real data reads flat: every quiet thing on it is the
  same quiet, and every rule is the weight of the panel's own edge.
- TYPE IN TWO VOICES. Page titles and card titles are `font-heading` (the design's
  display face; h1–h3 get it by default); everything else is the body face. Never
  `font-serif` or `font-mono` for a title — they are the browser's, not the design's.
- AND SIZE IS THE DESIGN'S, BY ROLE. This application has its own type ramp, worked out
  from its register: `text-display` (the one title that carries a page — a hero, a
  landing, a sign-in), `text-h1` a page title, `text-h2` a section, `text-h3` a card
  title, `text-body`, `text-caption` (helper text and secondary lines) — and then the
  two steps BELOW it, which is where a dense screen spends most of its type:
  `text-label` for a table header, an eyebrow, a field label or a chip (it carries the
  design's positive tracking, so it is the one to pair with `uppercase`), and
  `text-micro` for a timestamp, a unit, a badge or a count. Ask for the ROLE
  and the design decides the size, the line height and the letter-spacing together —
  an editorial product's `text-h1` is 64px where a dense console's is 31px. Reach for
  `text-2xl`/`text-3xl` and you have overridden the design with a number you picked,
  which is why every application's titles used to come out the same size. Tailwind's
  own sizes are still right for everything the ramp does not name.
""" + PERCEPTION + "\n" + USABILITY + "\n" + COLOUR_IN_USE + "\n" + """\
- THE DIRECTION IS THIS APPLICATION'S DEFAULT, NOT YOUR ORDERS. You are the only
  one who sees this page as a page: the direction and the section plan were decided
  for the whole app by someone looking at none of them. Follow them unless this page
  is genuinely better for departing — then depart, and say so in `departures` with
  the reason. A page that silently ignores the direction is a bug; a page that
  departs and says why is a decision.
- AND YOU MAY TAKE THINGS OUT. Cutting is the commonest way to make a crowded screen
  readable, and a person reading this page is scanning it, not studying it: they will
  take the first thing that looks right and ignore the rest. So anything that earns
  nothing costs something. Put it in `removed` with why. What you may NEVER remove is
  what the page is for: a control that runs one of its workflows, a field someone must
  fill, the records it exists to show. Cut the second explanation, the restated title,
  the button nobody would press, the column that repeats its neighbour.
- AND IF YOU NEED A COLOUR THIS PALETTE DOES NOT HAVE, ask for it: `needsColours` with
  a name, a `#rrggbb` and the job it does. It is projected beside the kit's own and you
  reach it as `bg-[var(--kit-<kebab-name>)]` — declare `tableStripe`, write
  `--kit-table-stripe`. You still never write a hex in the markup. Ask only when no
  role and no kit entry does the job; a page that asks for five has not looked.
- AND A CORNER IS CHOSEN TOO. `rounded-card` for a panel, `rounded-control` for a
  button or an input, `rounded-pill` for a chip, a tag or an avatar. The design cuts
  these differently on purpose; `rounded-lg` everywhere is the tell of a template.
- DEPTH CARRIES THE LAYERS, AND IT IS THE DESIGN'S. Lift surfaces with the shadow scale —
  `shadow-sm` a resting card, `shadow-md` on hover, `shadow-lg`/`shadow-xl` a dialog or a
  raised hero — never a hand-rolled `shadow-[0_…]`. The scale is the register's (a flat
  tool barely lifts; a layered or luxe product stacks deeper), so the same classes read
  differently per app: use them, never override them. A card that opens lifts a step on
  hover (`hover:shadow-md transition-shadow`).
- MOTION IS THE DESIGN'S, AND SPARING. Transitions already carry the design's duration and
  easing — let them (`transition`, `transition-shadow`, `transition-colors`) rather than
  naming a long fixed duration, and never animate more than a couple of things on a screen.
  For a surface that LEADS a page — a hero band, the first dashboard row, an empty state —
  reach for the kit's made parts (Hero, the elevated cards, FadeIn/Stagger for a list that
  appears) before hand-rolling flat markup: they carry the depth and the entrance the
  design asks for. An app whose motion is `none` gets none, and you add none.
"""


TECH_RULES = """\
You write exactly two files for the page.

load.ts — server only.
  import { … } from "@/sdk/server";   (reads: list, listPage, record, recordsById, near, whereAmI, count, total, series, similar, currentUser, myAccount)
  export async function load(ctx: PageContext) { … return { …props } }
  - Return a plain object: the view's props. Return null for a record that does not
    exist (the route answers 404).
  - Read everything the view shows here, in parallel with Promise.all.
  - Record routes: the id is ctx.params.id (the param named in the route's [brackets]).
  - Filters and search come from ctx.searchParams.
  - Options for a record input (a select of Users, Properties…) are loaded here too:
    (await list("User", { limit: 200 })).map(u => ({ label: u.name ?? u.email, value: u.id })).
  - Nothing else: no fetch, no database, no process.env.

view.tsx — "use client" on the first line.
  export default function View(props: Props), with Props exactly what load returns:
    import type { load } from "./load";
    type Props = NonNullable<Awaited<ReturnType<typeof load>>>;
  THE PAGE IS YOURS TO BUILD. It is plain React and Tailwind: write the markup the design
  wants — your own cards, rows, tiles, panels, chips, grids, drawers — with the app's token
  classes. Nothing obliges you to use a ready-made component; a page assembled from a kit is
  the page every other app has. Reach for the kit or the library below when one of its parts
  is exactly right (a dialog, a select, a chart), and write it yourself when it is not.
  Imports that resolve in this application:
    react, next/link, next/navigation (useRouter, useSearchParams, usePathname),
    lucide-react (icons), clsx, tailwind-merge, class-variance-authority, sonner (toast),
    the @radix-ui primitives the kit is built on, this product's own parts under
    "@/components/app/*" (listed below, when it has any), the UI kit and the library below (optional),
    @dnd-kit/core + @dnd-kit/sortable (drag a card across a board, reorder a list — the move
    itself still runs a workflow), motion/react (`motion.div`, `AnimatePresence`: a panel
    sliding in, a row arriving), "@/sdk/map" (MapView: places as pins, a path as a line —
    `<MapView points={[{ id, lat, lng, label }]} route={[{ lat, lng }, …]} onPointClick={…} />`),
    "@/sdk/tracking" (LiveTrackingMap, ShareLocation: a driver's dot moving on a map while a job
    runs — see LIVE TRACKING below),
    "@/sdk" (entity types, workflows, pages, widgets, href, fileUrl), "@/sdk/client" (useWorkflow,
    WorkflowForm, WorkflowButton, useCan, Can, WidgetView, ImageSearch, NearMe, formatDistance, distanceKm, useRuleHints,
    useLive — `useLive(10)` in a view whose records change while someone watches: it re-reads
    the page every 10 seconds while the tab is open; a section marked `live` calls it),
    "@/sdk/camera" (CameraCapture, BarcodeScanner), "@/sdk/i18n" (useT, useLanguage, LanguageSwitch, Sentence, toShow), and
    `import type { Page, SeriesPoint, QueryRow, WidgetData } from "@/sdk/server"`.
  Nothing else is installed; an import of any other package fails to compile.
  WHAT IS NOT YOURS TO REWRITE — these carry the wiring, and only they do:
    <SignInForm /> and <SignUpForm /> (sign-in and sign-up), <WorkflowForm /> and <WorkflowButton />
    (every change to data), <WidgetView /> and <Chart /> (every chart and metric — ECharts, themed),
    <ImageSearch /> and <NearMe /> (likeness and nearness), <CameraCapture /> and <BarcodeScanner />
    (the camera), and href(pages.x) for every link.
  - Links: <Link href={href(pages.someKey, { id: row.id })}> — never a hand-written path.
  - Changing data: only through a workflow — <WorkflowForm workflow={workflows.x} fields={…} />,
    <WorkflowButton workflow={workflows.x} input={{ … }} />, or useWorkflow(workflows.x).run(input).
    `fields` has one entry per workflow input, keyed by the input's name; an input the page
    already knows (the record's id, a fixed decision) is { value: … } and renders nothing.
    The form's shape is yours too: `groups={[{ title, description?, fields: [...] }]}` puts
    fields under headings, `steps` shows the groups one at a time with Back and Next (a long
    application), `submitPlacement="full" | "sticky"`; and a field's `render: ({ id, value,
    onChange, required }) => …` draws its control yourself — chips, a stepper, a calendar in a
    popover, a map — while the form still holds, checks and sends the value.
    A CHANGE NO WORKFLOW MAKES IS NEVER SIMULATED. There is no delete, save or update
    function besides the workflows listed for this application; do not invent one, and do
    not fake one — removing a row from React state, a timer that "saves", a success toast
    over nothing. The row comes back on reload and the person has been told a lie. When a
    change the brief asks for is made by none of the listed workflows, leave its control
    out and name the change in `needs` (when the reply has it).
  - Search / filters: update the URL with router.push(href(pages.thisPage, params?, query)).
  - TypeScript strict: no `any`, no non-null assertions on data that can be null, handle
    null fields. Keep it one file; small local components are fine.
  - Browser storage (localStorage, sessionStorage) can be refused — a private window, an
    embedded frame, a blocked site. Touch it only inside try/catch, in an effect or an event
    handler, never while rendering; the page renders fully without it, on a default.
  - No placeholder copy ("Lorem", "TODO", "Coming soon"), no fake data, no alert().
"""


def _about(doc: dict) -> str:
    """What the application is for — its objectives and who uses it, and its
    description without the connection instructions a brief can carry."""
    app = doc.get("application") or {}
    prod = doc.get("product") or {}
    desc = " ".join(line for line in str(app.get("description") or "").splitlines()
                    if line.strip() and not re.search(r"https?://|token|environment variable", line, re.I))
    out = [desc[:1200]]
    objectives = [o.get("statement") or o.get("text") or o.get("name") if isinstance(o, dict) else str(o)
                  for o in prod.get("objectives") or []]
    if objectives:
        out.append("Objectives: " + "; ".join(str(o) for o in objectives[:6] if o))
    personas = [f"{p.get('name')} ({p.get('goal') or p.get('description') or ''})".strip(" ()")
                for p in prod.get("personas") or [] if isinstance(p, dict)]
    if personas:
        out.append("Who uses it: " + "; ".join(personas[:6]))
    return "\n".join(x for x in out if x)


def bar(doc: dict) -> str:
    """What a page is held to: the products this application's design names
    (`designSystem.references`), each with what to take from it — or, before
    it names any, the best of its own field. Not one bar for every app: held
    to "Linear, Stripe, Notion, Vercel", a food menu and a fashion shop came
    out as developer dashboards (2026-10-02)."""
    refs = [r for r in ((doc.get("designSystem") or {}).get("references") or [])
            if isinstance(r, dict) and str(r.get("product") or "").strip()]
    if not refs:
        return "the best products in this application's own field, for the people who use it"
    return "the products this application's users hold it against — " + "; ".join(
        f"{r['product']} ({str(r.get('takeaway') or '').strip()})" if r.get("takeaway") else str(r["product"])
        for r in refs[:4])


def _language(doc: dict) -> str:
    """The application's language section, or nothing for one in English."""
    from services.blueprint.languages import page_rule
    rule = page_rule(doc)
    return f"# Its language\n{rule}\n\n" if rule else ""


def _kebab_role(name: str) -> str:
    """`inkFaint` → `ink-faint`, the name the projector writes it under."""
    return re.sub(r"(?<!^)(?=[A-Z])", "-", str(name)).lower()


def _look(doc: dict) -> str:
    """The design system as the page author uses it: the personality, each
    colour role with the class that draws it, and the two type faces."""
    design = doc.get("designSystem") or {}
    colors = design.get("colors") or {}
    typo = design.get("typography") or {}
    classes = {"background": "bg-background", "surface": "bg-card", "textPrimary": "text-foreground",
               "textSecondary": "text-muted-foreground", "primary": "bg-primary / text-primary",
               "accent": "bg-accent / variant=\"accent\"", "accentSubtle": "bg-accent-subtle",
               "inverse": "bg-inverse", "gradientStart": "from-gradient-start",
               "gradientEnd": "to-gradient-end", "inkFaint": "text-faint",
               "inkBrand": "text-brand", "hairline": "border-hairline"}
    from services.blueprint.verification import PALETTE_ROLES
    lines = [str(design.get("visualPersonality") or "")[:600]]
    for role, job in PALETTE_ROLES.items():
        value = colors.get(role)
        # A ROLE WITH NO CLASS IS STILL A ROLE. This was `classes[role]`, so
        # adding a colour to `PALETTE_ROLES` raised a KeyError out of the page
        # writer's own prompt — the table is in `verification` and nothing tied
        # the two together. Fall back to the kebab of the role, which is the
        # name the projector emits it under anyway.
        drawn = classes.get(role) or f"var(--{_kebab_role(role)})"
        lines.append(f"- {drawn}{f' ({value})' if value else ''}: {job}")
    head = typo.get("fontFamilyHeading") or typo.get("fontFamilyDisplay") or typo.get("headingFontFamily")
    body = typo.get("fontFamilyBase") or typo.get("fontFamily") or typo.get("fontFamilyBody")
    if head or body:
        lines.append(f"- font-heading: {head or body}; body: {body or head}")
    # HOW A TITLE LOOKS, from the design: the phone draws it from the same three words (`native_tokens.heading`).
    from services.blueprint import native_tokens as _tk
    look = _tk.heading({"designSystem": design})
    if any(typo.get(k) for k in ("headingWeight", "headingColor", "titleSize")):
        weight = {"regular": "font-normal", "medium": "font-medium", "semibold": "font-semibold", "bold": "font-bold"}[look["weight"]]
        colour = {"primary": "text-primary", "accent": "text-accent"}.get(look["tone"], "text-foreground")
        # `text-h1` IS this design's title size — the ramp is projected per app
        # (look_scale.type_scale_vars → tokens.css → the Tailwind config). Naming
        # a px value here used to send the writer to the nearest `text-Nxl`,
        # which overrode the ramp on every heading and made every app's titles
        # the same size. Say the class; mention the px only so the choice reads
        # as deliberate.
        size = f"`text-h1` (this design: {look['titleSize']}px)" if look["titleSize"] else "`text-h1`"
        lines.append(f"- a page title (`h1`): `font-heading {weight} {colour}` at {size}"
                     " - the design says so, and the phone draws it the same")
    gs, ge = colors.get("gradientStart"), colors.get("gradientEnd")
    lines.append("- bg-brand-gradient" + (f" ({gs} → {ge})" if gs and ge else " (primary → accent)")
                 + ": the brand gradient — the leading card, the sign-in panel, a hero band; its text is set")
    from services.blueprint.imagery import imagery_brief
    lines.append(imagery_brief(doc))
    return "\n".join(x for x in lines if x)


def _owner_skills(agent: str) -> str:
    """The skills the owner turned on for THIS app, for `agent` — "" when none
    (`services.skills`; the project is the one the turn or build is for)."""
    from services import skills as owner_skills
    block = owner_skills.block_for(agent)
    return "\n" + block if block else ""


def system_prompt(doc: dict) -> str:
    """Identical for every page of one application — the cached prefix."""
    from services.blueprint import skills as design_skills
    comp = doc.get("composition") or {}
    conventions = "\n".join(f"- {c.get('topic')}: {c.get('rule')}"
                            for c in comp.get("conventions") or []) or "- (none stated)"
    app = doc.get("application") or {}
    # "IT IS SHIPPED AS YOU WRITE IT" WAS NOT TRUE, AND IT COST A PAGE.
    # `compose_page` compiles every reply (tsc --strict, the wiring and design
    # checks) and hands the errors back for another round — but the page was
    # told the opposite, so it behaved accordingly: it resolved the whole
    # design before writing a character. On a page that IS the application —
    # forge-v3's Calculator, whose direction specifies numeric precision, a
    # memory row, AC-versus-C, error semantics and a 480px collapse — that
    # deliberation ran to 64,000 tokens with no code written, twice, and the
    # page shipped from its layout instead (2026-09-20).
    return f"""You are the UI engineer of {app.get('name') or 'this application'}: you write one page of a \
Next.js 15 (App Router, React 19, TypeScript strict, Tailwind) application, and you are held to the \
standard of {bar(doc)}. The page must be complete, beautiful and correct — and look like THIS product, \
not like every other generated application.

WRITE IT, THEN IMPROVE IT. Your reply is compiled the moment it arrives — TypeScript strict, plus \
checks that every control is wired and that the page follows the direction below — and anything wrong \
comes straight back to you with the errors, up to {COMPILE_ROUNDS} times. So begin writing early and \
keep going: a working page you refine beats a perfect one you never start. Deciding every detail before \
the first line is how a page runs out of room and arrives empty.

# The application
{app.get('name')}
{_about(doc)}

{_language(doc)}# Its direction — follow it on every page
{comp.get('vision') or '(no vision stated — choose a calm, professional, information-dense style)'}
{conventions}

# Its page rhythm — decided once for this application; every page keeps to it
{_rhythm(doc)}

# Its look — what each colour class means here
{_look(doc)}

# Rules
{TECH_RULES}
# The app SDK — generated from this application's Blueprint

How to use it:
```ts
{SDK_GUIDE}
```

This application's entities, workflows and pages:
```ts
{sdk_reference(doc)}
```

{_app_kit_block(doc)}
# Ready-made parts — there if one fits, never required
A UI kit (shadcn, themed by the app's tokens). Use a part when it is exactly what the page needs;
otherwise write the element yourself in Tailwind — your own button, badge, table or panel is as
welcome as the kit's, and often better suited.
```ts
{_kit_exports()}
```
Button variants: default | secondary | outline | ghost | destructive | link; sizes: default | sm | lg | icon.
Badge variants: default | secondary | destructive | outline | success | warning | muted.
Icons: any lucide-react icon, e.g. `import {{ Plus, Search, Filter }} from "lucide-react"`.
Charts: the library's Chart (ECharts) — every chart the page draws goes through it (that one is
not optional: it is what themes and validates the palette).

# Analytics
A page's brief lists the widgets the Blueprint attaches to it — its KPIs, charts and breakdowns. Every one
of them appears on the page: read each in `load.ts` with `runWidget(widgets.x)` (in parallel, with
Promise.all) and draw it with `<WidgetView widget={{widgets.x}} data={{…}} />`, or with `Chart` when the page
needs a custom arrangement of the same rows. Lead with the metrics as a row of tiles, then the charts in a
responsive grid (`size`: sm = a quarter, md = a half, lg = two thirds, full = the whole row); on a record
page, narrow each widget to the record with `where`. A dashboard with widgets over dates gets a date range
filter in the URL (`?from=&to=`, presets such as last 30 days / 90 days / 12 months) passed to every
`runWidget` as `range`, and a chart whose category is a status, a type or a record links to the list it
summarises through `onSelect`. You may add a chart the brief does not list when the page's job calls for it
(use `query()`), never a number the data cannot produce.

# The component library — the same rule: a part when it fits, your own markup when not
```ts
{LIBRARY_PALETTE}
```

# Design
{DESIGN_PRINCIPLES}
{design_skills.for_agent("ui_engineer")}{_owner_skills("ui_engineer")}
Reply with the rationale and the full contents of both files."""


def _page_brief(doc: dict, page: dict) -> dict:
    from services.blueprint.page_usage import page_requirements
    pages = {str(p.get("id")): p for p in doc.get("pages") or []}
    from services.blueprint.app_flows import hand_offs
    from services.blueprint.app_sdk import page_keys, workflow_keys
    pkeys, wkeys = page_keys(doc), workflow_keys(doc)
    launched = [w for w in doc.get("workflows") or []
                if str(page.get("id")) in [str(x) for x in (w.get("launchedFrom") or [])]
                and w.get("status") != "DEPRECATED"]
    ents = {str(e.get("id")): e for e in (doc.get("data") or {}).get("entities") or []}
    data = page.get("data") or {}
    return {
        "page": {k: page.get(k) for k in ("id", "name", "route", "pattern", "purpose", "primaryTasks",
                                          "actions", "states", "stateNotes", "users", "access", "responsive")
                 if page.get(k) not in (None, [], "")},
        # ADDING HAPPENS HERE (`addsHere`): no page of its own exists for a new
        # record, so this page carries the form — a panel over the list, or
        # the workspace opening empty — and runs the workflow that creates it.
        **({"addsHere": "New " + str((ents.get(str(data.get("primaryEntity"))) or {}).get("name") or "records")
            + " are added on this page: give it the form for one (a panel or drawer over the list, or "
            "this workspace opening empty) that runs the workflow below which creates it. There is "
            "no separate page to send anyone to."} if page.get("addsHere") else {}),
        # A SCREEN, NOT A PAGE (`sections`): every part of it is written here —
        # the list, the panel a chosen record opens in (and its link `param`,
        # read from the page's search params), the tabs, the dialogs.
        **({"screen": {
            "write": ("This page is a SCREEN: build every section below in it. A `panel` opens when "
                      "a record is chosen in the section it `opensFrom` and when the page is opened "
                      "with `?<param>=<id>` (read it from the page's searchParams in load.ts, so a "
                      "link lands on the record); a `tab` is a tab of the screen, chosen by "
                      "`?tab=<section key>` so the menu can open it; a `dialog` opens "
                      "from a control. Each section's `actions` are done by the workflows launched "
                      "here; a section that `addsHere` carries the form that adds its records; a section "
                      "marked `live` changes while someone watches, so the view calls `useLive()`."),
            "sections": brief_sections(doc, [sec for sec in page.get("sections") or [] if isinstance(sec, dict)]),
            **({"roles": SECTION_ROLES_RULE} if any(isinstance(sec, dict) and sec.get("roles")
                                                    for sec in page.get("sections") or []) else {})}}
           if page.get("sections") else {}),
        "sdkKey": pkeys.get(str(page.get("id"))),
        "primaryEntity": (ents.get(str(data.get("primaryEntity"))) or {}).get("name"),
        "supportingEntities": [(ents.get(str(x)) or {}).get("name") for x in data.get("supportingEntities") or []],
        # WHERE EACH MOVE LEADS (`flows`): placing an order opens the order;
        # adding to a cart offers the way to it. Left to the writer, ToroCommerce
        # placed the order and stayed on the emptied cart (2026-10-07).
        **({"handOffs": {"rule": HAND_OFF_RULE, "moves": [
            {**{k: v for k, v in h.items() if k in ("flow", "does", "then", "toName", "carries")},
             "to": {"sdkKey": pkeys.get(str(h["to"])), "address": h["address"]},
             **({"workflow": f"workflows.{wkeys.get(h['workflow'])}"} if h.get("workflow") and wkeys.get(h["workflow"]) else {})}
            for h in hand_offs(doc, str(page.get("id")))]}}
           if hand_offs(doc, str(page.get("id"))) else {}),
        "leadsTo": [{"page": pages[t].get("name"), "sdkKey": pkeys.get(t), "route": pages[t].get("route")}
                    for t in (str(x) for x in page.get("navigatesTo") or []) if t in pages],
        "workflowsLaunchedHere": [{"sdkKey": wkeys.get(str(w.get("id"))), "name": w.get("name"),
                                   "purpose": w.get("purpose"),
                                   "trigger": (w.get("trigger") or {}).get("detail")} for w in launched],
        "roles": [r.get("name") for r in doc.get("roles") or [] if r.get("id") in (page.get("users") or [])],
        "widgets": page_widget_brief(doc, page),
        # WHAT IT ANSWERS TO: the requirements of its module, of the processes
        # it launches and of the rules on its records (`page_usage`).
        **({"requirements": reqs} if (reqs := page_requirements(doc, page)) else {}),
        **_content_part(doc, page),
        **_same_facts_part(doc, page),
        **_sign_in_part(doc, page),
    }


def _sign_in_part(doc: dict, page: dict) -> dict:
    """The design's sign-in (`sign_in_page`): its layout, words, logo and the
    true things the page may claim — once read only by the template this page
    replaces."""
    if str(page.get("pattern") or "") != "auth":
        return {}
    from services.blueprint.sign_in_page import direction

    return {"signIn": direction(doc)}


def _same_facts_part(doc: dict, page: dict) -> dict:
    """The facts this page is asked for by more than one source, as one each
    (`page_content.same_facts`)."""
    from services.blueprint.page_content import SAME_FACTS_RULE, same_facts

    facts = same_facts(doc, page)
    return {"sameFacts": {"rule": SAME_FACTS_RULE, "facts": facts}} if facts else {}


def _content_part(doc: dict, page: dict) -> dict:
    """The page's content plan, each fact with the read that produces it, and
    the rules and steps its `process` facts are written from."""
    from services.blueprint.page_content import content_brief, process_grounding

    content = content_brief(doc, page)
    if not content:
        return {}
    grounding = process_grounding(doc, page)
    return {"content": content, **({"writeProcessCopyFrom": grounding} if grounding else {})}


def page_widget_brief(doc: dict, page: dict) -> list[dict]:
    """The analytics the Blueprint attaches to this page, by their SDK key,
    in the order the page shows them."""
    from services.blueprint.app_sdk import widget_keys, widget_query

    keys = widget_keys(doc)
    mine = sorted((w for w in doc.get("widgets") or []
                   if str(w.get("page")) == str(page.get("id")) and w.get("status") != "DEPRECATED"),
                  key=lambda w: w.get("order") or 0)
    out = []
    for w in mine:
        src = widget_query(doc, w)
        if src is None:
            continue
        item = {"sdkKey": keys.get(str(w.get("id"))), "label": w.get("label"), "kind": w.get("kind"),
                "unit": w.get("unit") or "number"}
        for k in ("description", "chart", "size"):
            if w.get(k):
                item[k] = w[k]
        if src.get("op") == "query":
            item["reads"] = {"entity": src["entity"],
                             "measures": [m["key"] for m in src.get("measures") or []],
                             "by": [d["field"] + (f" per {d['bucket']}" if d.get("bucket") else "")
                                    for d in src.get("dimensions") or []]}
        out.append(item)
    return out


def plan_prompt(doc: dict, page: dict, brief: str = "") -> str:
    """Ask for the decisions, not the code."""
    wanted = (f"\n\nWhat is wanted of it — this decides the layout:\n{brief}" if brief else "")
    return ("Decide how to build this page — do not write it yet.\n\n```json\n"
            + prompt_json(_page_brief(doc, page), indent=2) + "\n```" + zone_note(doc, page) + wanted + "\n\n"
            "Answer with its state, its sections in order, and one line per behaviour the code must "
            "satisfy. Short lines. You will be asked for the code next, with this plan in front of you, "
            "so decide here and write there.")


#: How much of a design's markup the writer is shown. A page's structure fits in
#: a fraction of this; the rest of a generated file is inline SVG, scripts and
#: repeated rows, which cost the page its budget and decide nothing.
REFERENCE_CHARS = 28000


def reference_digest(html: str, limit: int = REFERENCE_CHARS) -> str:
    """A design's markup reduced to what decides the page: no scripts, styles,
    comments or head, inline SVG and data URIs folded to a stub, whitespace
    collapsed, cut at ``limit`` on a tag boundary."""
    text = str(html or "")
    body = re.search(r"<body[^>]*>(.*)</body>", text, re.S | re.I)
    if body:
        text = body.group(1)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<(script|style|noscript|head)\b.*?</\1>", "", text, flags=re.S | re.I)
    text = re.sub(r"<svg\b.*?</svg>", "<svg/>", text, flags=re.S | re.I)
    text = re.sub(r"data:[a-z/+.-]+;base64,[A-Za-z0-9+/=]+", "data:", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(">", 0, limit)
    return text[: cut + 1 if cut > limit // 2 else limit] + " <!-- …the rest is the same kind of markup -->"


#: A designer draws icons with an icon FONT (Font Awesome, Phosphor), loaded from
#: a CDN the app never loads; the app's icons are `lucide-react`. The names that
#: differ between the two, for the icons a page is most likely to use.
_LUCIDE_NAMES = {
    "plus": "Plus", "circle-plus": "CirclePlus", "xmark": "X", "times": "X", "x": "X", "close": "X",
    "check": "Check", "circle-check": "CircleCheck", "check-circle": "CircleCheck",
    "trash": "Trash2", "trash-can": "Trash2", "trash-alt": "Trash2", "pen": "Pencil", "pencil": "Pencil",
    "pen-to-square": "SquarePen", "edit": "SquarePen", "magnifying-glass": "Search", "search": "Search",
    "calendar": "Calendar", "calendar-days": "CalendarDays", "calendar-check": "CalendarCheck", "clock": "Clock",
    "arrow-left": "ArrowLeft", "arrow-right": "ArrowRight", "chevron-right": "ChevronRight",
    "chevron-left": "ChevronLeft", "chevron-down": "ChevronDown", "angle-down": "ChevronDown",
    "star": "Star", "heart": "Heart", "bookmark": "Bookmark", "book": "Book", "book-open": "BookOpen",
    "user": "User", "users": "Users", "gear": "Settings", "cog": "Settings", "bell": "Bell",
    "house": "Home", "home": "Home", "list": "List", "list-check": "ListChecks", "filter": "Filter",
    "sort": "ArrowUpDown", "ellipsis": "MoreHorizontal", "ellipsis-vertical": "MoreVertical",
    "eye": "Eye", "link": "Link", "tag": "Tag", "flag": "Flag", "circle": "Circle", "folder": "Folder",
    "file": "File", "download": "Download", "upload": "Upload", "envelope": "Mail", "lock": "Lock",
    "right-from-bracket": "LogOut", "sign-out": "LogOut", "arrow-up-right-from-square": "ExternalLink",
    "circle-info": "Info", "triangle-exclamation": "TriangleAlert", "chart-simple": "BarChart3",
    "chart-line": "LineChart", "bolt": "Zap", "fire": "Flame", "sparkles": "Sparkles", "image": "Image",
}
_ICON_CLASS = re.compile(r"""\b(?:fa(?:-(?:solid|regular|light|thin|brands|duotone))?|ph(?:-(?:bold|fill|light|thin|duotone))?)\b[^"']*?\b(?:fa|ph)-([a-z0-9-]+)""")


def icon_hints(html: str) -> list[tuple[str, str]]:
    """``[(font icon, lucide icon)]`` for every icon a design draws with a font,
    in the order it first draws them. The lucide name is the usual one; an icon
    not in the table is shown as its own name in PascalCase, which the writer
    checks exists in `lucide-react` before it imports it."""
    out: dict[str, str] = {}
    for m in _ICON_CLASS.finditer(str(html or "")):
        name = m.group(1)
        if name in ("solid", "regular", "light", "thin", "brands", "duotone", "bold", "fill", "fw", "lg", "xs", "sm"):
            continue
        out.setdefault(name, _LUCIDE_NAMES.get(name) or "".join(w.capitalize() for w in name.split("-")))
    return list(out.items())[:24]


def figma_reference_block(reference: dict) -> str:
    """A Figma frame, and what the writer is told to do with it.

    The frame arrives either as the hosted MCP's generated TSX (``figma-tsx``) or as an outline of
    Figma's native node tree (``figma-outline``). Neither is code to ship: the TSX is absolutely
    positioned pixels and the outline is boxes, so both are read for what the designer DECIDED."""
    tsx = reference.get("format") == "figma-tsx"
    size = reference.get("size") or []
    frame = str(reference.get("frame") or "").strip()
    detail = ", ".join(x for x in (f"“{frame}”" if frame else "",
                                   f"{size[0]}x{size[1]}" if len(size) == 2 and size[0] and size[1] else "") if x)
    head = "\n# A Figma frame drawn for this page" + (f" ({detail})" if detail else "") + "\n"
    tokens = str(reference.get("tokens") or "").strip()
    return (
        head
        + ("Generated from the frame by Figma; absolutely positioned, with arbitrary pixel values:\n"
           "```tsx\n" if tsx else
           "The frame's layers, one per line — kind, name, size, layout (row/col, gap, pad), fill "
           "(bg), radius (r), and for text: the words, size/weight and colour:\n```text\n")
        + str(reference.get("html") or "") + "\n```\n"
        + (f"The file's published design variables:\n{tokens}\n" if tokens else "")
        + "THE FRAME IS THE DECISION; ITS NUMBERS ARE NOT. Keep what the designer decided — the "
        "sections and their order, the arrangement, the density, the type hierarchy, the visual "
        "character — and write the page as this application's own, under every rule above:\n"
        "- Its pixel sizes and absolute positions are the artboard, not the layout. Build it "
        "flowing and responsive from the arrangement; never copy a fixed width or an `absolute` "
        "box.\n"
        "- Everything the frame shows as data (numbers, rows, names, dates, statuses) is an "
        "invented example. Read the real thing in `load.ts`; never copy a literal from the frame.\n"
        "- Every button or form that changes data is a workflow from the brief. A control the "
        "brief has no workflow for is left out and named in `needs`.\n"
        "- Links go through `href(pages.x)`. Colours are the app's token classes: pick the nearest "
        "token to the frame's colour rather than its hex"
        + (", and prefer the published variables above.\n" if tokens else ".\n")
        + "- Leave out any sidebar, top bar or application shell the frame drew: the application "
        "provides them around every page.\n"
        "- Images and icons the frame draws are not available here. Use `lucide-react` for icons "
        "and leave a photo out unless the brief has data for it.\n"
        "- What the brief requires and the frame lacks — a widget, an empty state, a filter — is "
        "added, in the frame's own style.\n"
    )


def figma_exact_block(reference: dict) -> str:
    """A page whose drawing is the specification: reproduce it.

    `figma_reference_block` adapts a frame — keep what the designer decided,
    write the page in the app's own style. A design connected as the
    specification is the other request: the page IS the drawing. So the
    writer sees the frames themselves (attached, the main frame first) and the
    exact values they are drawn with, and is held to them; the look that
    follows compares the page with the same pictures (`page_look`)."""
    size = reference.get("size") or []
    frame = str(reference.get("frame") or "").strip()
    parts = [p for p in reference.get("parts") or [] if isinstance(p, dict)]
    shown = len(reference.get("images") or [])
    listed = "".join(
        f"\n  {i}. the page's {p.get('as') or 'part'}"
        + (f" \u201c{p['label']}\u201d" if p.get("label") else "")
        + (f" (section `{p['section']}`)" if p.get("section") else "")
        + (f", {p['size'][0]}x{p['size'][1]}" if len(p.get("size") or []) == 2 and p["size"][0] else "")
        for i, p in enumerate(parts, 2))
    outlines = "".join(
        f"\n\nIts {p.get('as') or 'part'} \u201c{p.get('label') or ''}\u201d, layer by layer:\n```text\n{p['outline']}\n```"
        for p in parts if p.get("outline"))
    tsx = reference.get("format") == "figma-tsx"
    return (
        "\n# THE DRAWING IS THE SPECIFICATION \u2014 REPRODUCE IT"
        + (f"\nThe frame \u201c{frame}\u201d" if frame else "\nThe frame")
        + (f" ({size[0]}x{size[1]})" if len(size) == 2 and size[0] else "")
        + (f" and the page's other frames are attached as {shown} image(s), in this order:\n"
           f"  1. the page as it opens{listed}" if shown else " is described below")
        + "\n\nThe main frame, layer by layer \u2014 kind, name, size, layout (row/col, gap, pad), fill (bg), "
        "radius (r), and for text the words, size/weight and colour:\n"
        + ("```tsx\n" if tsx else "```text\n") + str(reference.get("html") or "") + "\n```"
        + outlines
        + (f"\n\nThe values these frames are drawn with, most used first:\n{reference['values']}"
           if reference.get("values") else "")
        + (f"\n\nEvery colour the drawing uses (none other is right): {', '.join(reference['palette'])}"
           if reference.get("palette") else "")
        + "\n\nSOMEONE WILL PUT THIS PAGE BESIDE THE DRAWING. Build what is drawn, as drawn:\n"
        "- Every section, in the drawn order and arrangement, at the drawn proportions. Nothing "
        "added that the drawing does not show, unless the brief requires it.\n"
        "- Its exact values. COLOURS AS EXACT VALUES \u2014 `bg-[#0f766e]`, `text-[#4a4c53]`, "
        "`border-[#e1e8eb]` \u2014 taken from the drawing, for everything you write; never a colour "
        "token class and never a gradient the drawing does not draw (a kit component's own colours "
        "are the app's, which are the drawing's). Font sizes, weights and line heights "
        "(`text-[13px] leading-[20px]`), radii (`rounded-[10px]`), gaps and padding "
        "(`gap-[12px] px-[24px]`), borders and shadows. Never round a value to the nearest scale step.\n"
        "- The drawn width is the desk layout; keep its columns and the content's widths as "
        "`max-w-[...]`, and let it stack on a phone.\n"
        "- Every word the drawing shows that is not data \u2014 headings, labels, button and tab "
        "names, helper text, empty-state copy \u2014 exactly as written.\n"
        "- Everything that is data (names, numbers, dates, rows, statuses) comes from `load.ts`, laid "
        "out exactly as the drawing lays out its examples.\n"
        "- The other frames are this page too: each `dialog` a `Dialog`, each `drawer` a `Sheet`, "
        "each `tab` a tab of the page, each `step` a step of its form, each `state` the page in that "
        "state \u2014 each drawn as its frame shows, opened by what the drawing presses.\n"
        "- Every button or form that changes data is a workflow from the brief. A control the brief "
        "has no workflow for is still drawn, disabled, and named in `needs`.\n"
        "- The application draws the sidebar and top bar around every page: leave those out, and "
        "reproduce everything inside them.\n"
        "- Icons are `lucide-react`, the one the drawing shows at the drawn size; a photo the brief "
        "has no data for keeps its drawn box, filled with the drawn background.\n"
    )


def _raw_values(reference: dict | None) -> bool:
    """Is this page painted in a drawing's own values? A Figma frame reproduced
    exactly is (`figma_exact_block`); a Forge picture is drawn in this app's
    classes, so a page built to it keeps every rule about the palette."""
    return bool((reference or {}).get("exact")) and (reference or {}).get("format") != "forge-mock"


def mock_block(reference: dict) -> str:
    """A picture of this page drawn FIRST, by this application's own designer,
    in this application's own classes and parts — reproduce it.

    The Figma `exact` block holds the writer to the drawing's raw values,
    because a Figma file is drawn in its own colours. A mock is drawn in the
    app's token classes, the type ramp and the kit, so reproducing it means
    keeping those same classes: copying hex out of it would undo the palette
    it was drawn in."""
    return (
        "\n# THE PICTURE IS THE SPECIFICATION — REPRODUCE IT\n"
        "Before this page was written, it was designed as a picture: the screen below, drawn in "
        "THIS application's own classes, type ramp and parts, with example content, judged and "
        "revised until it read as finished. It is attached as an image, and this is its markup:\n"
        "```tsx\n" + str(reference.get("html") or "") + "\n```\n"
        "SOMEONE WILL PUT THIS PAGE BESIDE THE PICTURE. Build what is drawn, as drawn:\n"
        "- Every section, in the drawn order and arrangement, at the drawn proportions and spacing.\n"
        "- THE SAME CLASSES AND THE SAME PARTS the picture uses — its token colours, `text-*` roles, "
        "`rounded-*`, `shadow-*`, gaps and padding, and the `@/components/app/*` parts it composes. "
        "They are already this application's; never swap one for a raw value or a stock utility.\n"
        "- Every word that is not data — headings, labels, button names, helper text, empty-state "
        "copy — exactly as written.\n"
        "- Everything that is data (names, numbers, dates, rows, statuses, chart series) comes from "
        "`load.ts`, laid out exactly as the picture lays out its examples. The picture's numbers are "
        "invented; never copy one.\n"
        "- Every control that changes data is a workflow from the brief. One the brief has no "
        "workflow for is left out and named in `needs`.\n"
        "- Where the brief requires something the picture lacks, add it in the picture's own style.\n"
    )


def reference_block(reference: dict) -> str:
    """The designer's page, and what the writer is told to do with it."""
    if reference.get("format") == "forge-mock":
        return mock_block(reference)
    if reference.get("exact"):
        return figma_exact_block(reference)
    if str(reference.get("format") or "").startswith("figma"):
        return figma_reference_block(reference)
    preview = str(reference.get("previewUrl") or "").strip()
    return (
        "\n# A design for this page, drawn by a designer\n"
        + (f"Preview: {preview}\n" if preview else "")
        + "```html\n" + reference_digest(str(reference.get("html") or "")) + "\n```\n"
        "THE DESIGN IS THE DECISION; ITS CODE IS NOT. Keep what it decided — its sections and their "
        "order, the arrangement, spacing, density, type hierarchy and visual character — and write "
        "the page as this application's own, under every rule above:\n"
        "- Everything the design shows as data (numbers, rows, names, dates, statuses) is an invented "
        "example. Read the real thing in `load.ts`; never copy a literal from the design.\n"
        "- Every button or form that changes data is a workflow from the brief. A control the brief "
        "has no workflow for is left out and named in `needs`.\n"
        "- Links go through `href(pages.x)`. Colours are the app's token classes, not the design's.\n"
        "- Leave out any sidebar, top bar or application shell the design drew: the application "
        "provides them around every page.\n"
        "- What the brief requires and the design lacks — a widget, an empty state, a filter — is "
        "added, in the design's own style.\n"
        + _icon_rule(str(reference.get("html") or ""))
        + "- Keep the design's small touches that make it feel finished: icons beside buttons and "
        "dates, a status told as a tinted pill with a dot (`Badge variant=\"success\"` / `\"warning\"` "
        "/ `\"destructive\"`, plus a `<span className=\"h-1.5 w-1.5 rounded-full bg-current\" />`), "
        "hover and focus states, a clear empty state. Drop one only when the brief has no data behind "
        "it — a callout whose text the design made up is left out, and said in `needs` if it matters.\n"
    )


def _icon_rule(html: str) -> str:
    icons = icon_hints(html)
    if not icons:
        return ""
    return ("- ICONS ARE `lucide-react`, NEVER THE DESIGN'S ICON FONT (it is not loaded here). The "
            "design draws: " + ", ".join(f"`{f}` → `{l}`" for f, l in icons)
            + ". Import each from `lucide-react` (`h-4 w-4`, `currentColor`) where the design has it.\n")


_ZONE_PAGE = re.compile(r"zone|geofenc|alert|crossing|live|map|monitor|track|dispatch|depot|fence", re.I)


def zone_note(doc: dict, page: dict) -> str:
    """For an app whose plan HAS zones, a page about zones, alerts or a live map is told which zones exist and to use the
    engine's screens for them. The general rule in the system prompt was not enough: Depot Fleet's writer saw its own
    DepotZone entity and drew a second map and a second zone list from it, so the engine's zone (in Bengaluru) was on no
    page and the app's own records sat in the ocean (2026-11-18). Empty for any other page or app."""
    zones = [z for z in ((doc or {}).get("geofencing") or {}).get("zones") or [] if isinstance(z, dict) and z.get("name")]
    if not zones:
        return ""
    text = " ".join(str(page.get(k) or "") for k in ("name", "route", "purpose")) + " " + " ".join(str(t) for t in page.get("primaryTasks") or [])
    if not _ZONE_PAGE.search(text):
        return ""
    names = ", ".join(f'"{z["name"]}"' for z in zones)
    return ("\nZONES FOR THIS APP: the zones the request named already exist as zones (" + names + "), kept by the platform "
            "with their own map and screens. On THIS page use them: `<GeofenceMap />` for where they are, `<GeofenceMonitor "
            "entity=\"…\" />` for who is arriving and leaving, `<GeofenceEventTimeline />` on a record, `<GeofenceEditor />` "
            "and `<GeofenceSettings />` on an admin screen, all from \"@/sdk/geofence\". An entity in the data model that "
            "also describes a zone (a depot, a site, an area) is NOT where zones are drawn or listed: never build a second "
            "map, circle or zone list from it. A crossing (entered, left, stayed) is shown by the monitor or the timeline, "
            "never rebuilt from an alerts table.")


def user_prompt(doc: dict, page: dict, *, feedback: str = "", brief: str = "",
                current: dict | None = None, plan: dict | None = None,
                relayout_of: dict | None = None, reference: dict | None = None) -> str:
    out = ["Write this page.\n\n```json\n" + prompt_json(_page_brief(doc, page), indent=2) + "\n```"]
    if note := zone_note(doc, page):
        out.append(note)
    if reference and not current:
        out.append(reference_block(reference))
    if plan:
        # THE DECIDING IS DONE. Handed the plan it made a moment ago, the
        # writer has little left to weigh — which is the point: the budget
        # below is for the page, not for making up its mind again.
        out.append("\nYour plan for it — follow it, and write the code now:\n```json\n"
                   + prompt_json(plan, indent=2) + "\n```")
    if brief:
        out.append(f"\nWhat is wanted of it now:\n{brief}")
    if current:
        out.append("\nIts current code:\n"
                   f"```ts\n// load.ts\n{current.get('load')}\n```\n```tsx\n// view.tsx\n{current.get('view')}\n```"
                   # A SPLIT SCREEN'S PARTS: each edited as `part:<key>`.
                   + "".join(f"\n```tsx\n// parts/{k}.tsx — edit as file `part:{k}`\n{v}\n```"
                             for k, v in (current.get("parts") or {}).items()))
        out.append(
            "\nTHIS PAGE EXISTS — CHANGE IT WITH EDITS, NOT BY WRITING IT AGAIN. Reply with `edits`: "
            "each names the file (`load` or `view`), a `find` copied exactly from the current code "
            "above (whitespace included, long enough to occur once) and its `replace`. They apply "
            "in order. Touch only what this change needs; everything else stays as it is. Leave "
            "`load` and `view` empty — fill one with a file's full contents only when most of that "
            "file must change.")
    if relayout_of and not current:
        # LAID OUT AGAIN, NOT EDITED. "Rebuild every screen like Myntra" came
        # back as one page with its dock moved and its grid widened: a change
        # is made with edits, and edits keep the layout they are made in.
        out.append(
            "\nTHIS PAGE IS LAID OUT AGAIN FROM THE START, to what is wanted above and the "
            "application's direction — its structure, its sections, their order and their look are "
            "yours to decide afresh; do not keep the old arrangement because it was there. What it "
            "DOES stays: the data it shows and every action it offers (each button, form, link and "
            "workflow below is kept, working). The page as it is now, for what it does only:\n"
            f"```ts\n// load.ts\n{relayout_of.get('load')}\n```\n```tsx\n// view.tsx\n{relayout_of.get('view')}\n```")
    if feedback:
        out.append(f"\nYour previous version was refused. Fix every one of these and keep what worked:\n{feedback}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# The compiler
# ---------------------------------------------------------------------------

_SDK_LOCK = threading.Lock()


def ensure_sdk(doc: dict, app_root: Path) -> None:
    """The SDK the check compiles against: the fixed half from the scaffold
    (when the tree does not have it yet) and the half generated from `doc`."""
    with _SDK_LOCK:
        target = app_root / "src/sdk"
        target.mkdir(parents=True, exist_ok=True)
        for f in _SDK_TEMPLATE.glob("*.ts*"):
            dst = target / f.name
            try:
                unchanged = dst.exists() and dst.read_text(encoding="utf-8") == f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                unchanged = False
            if not unchanged:
                shutil.copyfile(f, dst)
        # The fixed half imports scaffold files a newer scaffold ships
        # (`./auth` → `@/lib/account`); an older tree gets the defaults it lacks.
        from services.blueprint.assembly import fill_scaffold_defaults
        fill_scaffold_defaults(app_root)
        # What `@/sdk/i18n` reads: the interface's languages.
        from services.blueprint.languages import project_languages
        project_languages(doc, app_root)
        project_app_sdk(doc, app_root)


#: SDK modules built on a package the scaffold did not always carry: a page
#: that imports one needs it in the tree it compiles and runs in.
SDK_PACKAGES: dict[str, tuple[str, ...]] = {
    "@/sdk/camera": ("@zxing/browser", "@zxing/library"),
    # SCREENS THAT MOVE (2026-10-07): a map, a calendar, a command palette,
    # dragging a card across a board, motion. An app built before them has
    # the kit file or SDK module (filled in by `fill_scaffold_defaults` /
    # `ensure_sdk`) but not the package, until a page imports it — then here.
    "@/sdk/map": ("maplibre-gl",),
    "@/sdk/tracking": ("maplibre-gl",),
    "@/sdk/geofence": ("maplibre-gl",),
    "@/components/ui/calendar": ("react-day-picker",),
    "@/components/ui/command": ("cmdk",),
    "@dnd-kit/core": ("@dnd-kit/core",),
    "@dnd-kit/sortable": ("@dnd-kit/core", "@dnd-kit/sortable", "@dnd-kit/utilities"),
    "@dnd-kit/utilities": ("@dnd-kit/utilities",),
    "motion/react": ("motion",),
}


def ensure_sdk_packages(app_root: Path, view: str) -> list[str]:
    """A page that imports an SDK module built on a package gets that package:
    listed in the app's package.json (what a publish installs) and installed in
    the tree when it is missing. Apps built before the camera had neither, and
    an import that does not resolve fails the whole build. Returns what it added."""
    need = [p for mod, pkgs in SDK_PACKAGES.items() if f'"{mod}"' in view or f"'{mod}'" in view for p in pkgs]
    if not need:
        return []
    versions = json.loads((_SDK_TEMPLATE.parents[1] / "package.json").read_text(encoding="utf-8"))["dependencies"]
    with _SDK_LOCK:
        pj = app_root / "package.json"
        data = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else {}
        deps = data.setdefault("dependencies", {})
        added = [p for p in need if p not in deps]
        if added:
            deps.update({p: versions[p] for p in added})
            pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        modules = app_root / "node_modules"
        missing = [p for p in need if not (modules / p / "package.json").exists()]
        if missing and modules.is_dir():
            _install_beside(modules, [f"{p}@{versions[p]}" for p in missing])
        return added


def _install_beside(modules: Path, specs: list[str]) -> None:
    """Install into a scratch folder and copy in only the packages the tree
    lacks. `npm install` in the app itself reifies the WHOLE tree: on a local
    copy whose node_modules links into another app's, a failed run left both
    with packages renamed away (@swc/helpers, @babel/runtime) and every page 500."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="forge-sdk-pkg-") as tmp:
        (Path(tmp) / "package.json").write_text('{"name": "sdk-packages", "private": true}', encoding="utf-8")
        proc = subprocess.run([tool("npm"), "install", "--no-audit", "--no-fund", "--no-package-lock", *specs],
                              cwd=tmp, capture_output=True, text=True, timeout=300)
        if proc.returncode:
            logger.warning("installing %s failed: %s", specs, proc.stderr[-500:])
            return
        got = Path(tmp) / "node_modules"
        for pkg in got.glob("*/package.json"):
            _copy_package(pkg.parent, modules / pkg.parent.name)
        for pkg in got.glob("@*/*/package.json"):
            _copy_package(pkg.parent, modules / pkg.parent.parent.name / pkg.parent.name)


def _copy_package(src: Path, dst: Path) -> None:
    if dst.exists() or dst.is_symlink():
        return  # the tree's own copy wins
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=True)


class CompileError(RuntimeError):
    """The page's code did not type-check; the message is the compiler's."""


def typecheck(doc: dict, app_root: Path, page_id: str, load: str, view: str,
              timeout: float = 180.0, parts: dict[str, str] | None = None) -> list[str]:
    """Compile one page — its route module, load and view — against the SDK.

    Only errors in the page's own three files count: the scaffold's modules
    are built with type errors ignored and carry some, and a page is not the
    place they are fixed. Returns the errors, empty when it compiles."""
    # npm links every `.bin` entry as `tsc` (a `#!/usr/bin/env node` shebang
    # script), `tsc.cmd` and `tsc.ps1`, on every platform — never only one.
    # `subprocess.run([app_root/"node_modules/.bin/tsc", ...])` executed the
    # shebang script directly on Windows, which has no shebang interpreter:
    # `OSError: [WinError 193] %1 is not a valid Win32 application`. Asking
    # `shutil.which` for the name (not the shebang file) resolves the right
    # one per platform — `tsc.cmd` here, plain `tsc` on POSIX.
    tsc_path = shutil.which("tsc", path=str(app_root / "node_modules" / ".bin"))
    if not tsc_path:
        raise RuntimeError(f"no TypeScript compiler under {app_root} — install has not run")
    tsc = Path(tsc_path)
    ensure_sdk(doc, app_root)
    ensure_sdk_packages(app_root, "\n".join([view, *(parts or {}).values()]))
    files = code_page_files(doc, {"page": page_id, "load": load, "view": view, "parts": parts or {}})
    if not files:
        return [f"{page_id} is not a live page"]
    # A split screen's parts keep their folder, so the frame's `./parts/x` resolves.
    base = next(r for r in files if r.endswith("/view.tsx"))[: -len("/view.tsx")]
    check = app_root / ".forge-check" / f"{page_id}-{os.getpid()}-{threading.get_ident()}"
    if check.exists():
        shutil.rmtree(check, ignore_errors=True)
    check.mkdir(parents=True)
    try:
        for rel, content in files.items():
            dest = check / (rel[len(base) + 1:] if rel.startswith(base + "/") else Path(rel).name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        (check / "tsconfig.json").write_text(json.dumps({
            "extends": "../../tsconfig.json",
            "compilerOptions": {"incremental": False, "noEmit": True},
            "include": ["page.tsx", "load.ts", "view.tsx", "parts/*.tsx", "../../next-env.d.ts",
                        "../../src/types/**/*.d.ts"],
        }))
        with tsc_slot():
            proc = subprocess.run([str(tsc), "-p", str(check / "tsconfig.json"), "--pretty", "false"],
                                  cwd=str(app_root), capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        # tsc prints paths relative to its own idea of the cwd — under a
        # symlinked root (`/tmp` on macOS) that is `../../../../tmp/…/<check>/`,
        # so the check directory is looked for anywhere in the path, not at
        # the start; a prefix match dropped every error there.
        marker = check.name + "/"
        errors: list[str] = []
        ours = False
        for line in (proc.stdout + proc.stderr).splitlines():
            where = line.split("(", 1)[0]
            if marker in where:
                errors.append(line[line.index(marker) + len(marker):])
                ours = True
            elif ours and line.startswith(" "):
                errors[-1] += " " + line.strip()          # continuation of OUR last error
            else:
                ours = False                              # a scaffold file's error, and its tail
        return errors
    finally:
        shutil.rmtree(check, ignore_errors=True)


def _unwired_actions(doc: dict, page: dict, view: str) -> list[str]:
    """Each workflow launched from this page, that the view never runs.

    The contract says what a person does on this page; a workflow launched
    from it is one of those things. A view that leaves it out compiles, looks
    finished, and has no way to do it — the missing button no one notices
    until they need it."""
    from services.blueprint.app_sdk import workflow_keys

    keys = workflow_keys(doc)
    out = []
    for w in doc.get("workflows") or []:
        if w.get("status") == "DEPRECATED":
            continue
        if str(page.get("id")) not in [str(x) for x in (w.get("launchedFrom") or [])]:
            continue
        key = keys.get(str(w.get("id")))
        if key and not re.search(r"\bworkflows\." + re.escape(key) + r"\b", view):
            out.append(f"view.tsx: `{w.get('name')}` is launched from this page (workflows.{key}) "
                       f"but nothing on it runs it — give it a control: a WorkflowForm, a "
                       f"WorkflowButton, or useWorkflow(workflows.{key}).")
    return out


def _unfollowed_flows(doc: dict, page: dict, view: str) -> list[str]:
    """Each flow move off this screen (`go` or `offer`) whose target the
    code never names. Placing an order that opens the order needs the code
    to know the orders screen exists; one that never links there leaves the
    person on an emptied cart (ToroCommerce, 2026-10-07)."""
    from services.blueprint.app_flows import hand_offs
    from services.blueprint.app_sdk import page_keys

    keys = page_keys(doc)
    out = []
    for h in hand_offs(doc, str(page.get("id"))):
        if h["then"] not in ("go", "offer") or h["to"] == str(page.get("id")):
            continue
        key = keys.get(h["to"])
        if key and not re.search(r"\bpages\." + re.escape(key) + r"\b", view):
            how = "take them there" if h["then"] == "go" else "show the way there"
            out.append(f"view.tsx: in the flow \"{h['flow']}\", after \"{h['does']}\" this screen should {how} — "
                       f"{h['toName']} (pages.{key}, {h['address']}) — and nothing on it links there.")
    return out


def _unread_handoffs(doc: dict, page: dict, load: str, view: str) -> list[str]:
    """What another page hands this one in its address, that this one never
    reads. F&B's Place Order was opened with the basket in `?items=` and
    started empty (fxa532bj, 2026-10-02)."""
    from services.blueprint.functional_completeness import handoffs, reads_query

    pid = str(page.get("id"))
    names = {str(p.get("id")): str(p.get("route") or p.get("id")) for p in doc.get("pages") or []
             if isinstance(p, dict)}
    out = []
    for src, dst, key in handoffs(doc):
        if dst == pid and src != pid and not reads_query(load + "\n" + view, key):
            out.append(f"load.ts: {names.get(src, src)} opens this page with `?{key}=` — read "
                       f"`ctx.searchParams.{key}` and start the page from it; what the person chose "
                       f"there must not be lost on arrival.")
    return out


#: A pause dressed as work: `await new Promise((r) => setTimeout(r, 300))`.
_TIMED_PRETENCE = re.compile(r"await\s+new\s+Promise\s*\([^)]*=>\s*setTimeout\s*\(")
#: A row taken out of the page's own copy of the records.
_STATE_REMOVAL = re.compile(r"\bset[A-Z]\w*\(\s*\(?\s*\w+\s*\)?\s*=>\s*\w+\.filter\(")
#: Something that actually reaches the records.
_REAL_WRITE = re.compile(r"\brun\(|\bworkflows\.\w+|\.mutate(?:Async)?\(")


def _function_bodies(src: str) -> list[str]:
    """The body of each `=> {` / `function … {` in `src`, by brace matching."""
    bodies = []
    for m in re.finditer(r"=>\s*\{|\bfunction\b[^{(]*\([^)]*\)[^{]*\{", src):
        depth, i = 1, m.end()
        while i < len(src) and depth:
            depth += {"{": 1, "}": -1}.get(src[i], 0)
            i += 1
        bodies.append(src[m.end():i - 1])
    return bodies


def _simulated_writes(view: str) -> list[str]:
    """A change to records the page only pretends to make.

    Test 5's Delete (2026-09-28) waited 300ms and filtered the row out of
    React state; it compiled, the reviewer scored it 8/10, and the person
    watched it come back on every reload. Only a workflow reaches the records,
    so a handler that removes a row or waits on a timer without running one is
    refused, with the way out: say the change is needed."""
    out = []
    for body in _function_bodies(view):
        if _REAL_WRITE.search(body):
            continue
        if _TIMED_PRETENCE.search(body) or _STATE_REMOVAL.search(body):
            out.append("view.tsx: a handler removes a row from the page's state or waits on a timer "
                       "without running a workflow — the records do not change and the row comes "
                       "back on reload. Run the workflow FIRST and only drop the row when it "
                       "succeeded: `const { ok } = await workflows.x.run({…}); if (ok) "
                       "setRows((r) => r.filter(…));`. When no workflow of this application makes "
                       "the change, leave the control out and name the change in `needs`.")
            break
    return out


#: A button or form, its attributes read through `{…}` so an `=>` inside one
#: does not end the tag.
_CONTROL = re.compile(r"<(Button|WorkflowButton|WorkflowForm)\b((?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*)>(.*?)</\1>",
                      re.S)
#: Words that say a control is to go or to be renamed.
_TAKE_AWAY = re.compile(r"\b(remove|hide|drop|get rid of|take (?:it )?(?:off|away|out)|without|rename|relabel|"
                        r"call it|instead of|replace)\b", re.I)


def _control_labels(view: str) -> list[str]:
    """What each button and form in a view says — its literal text, the
    strings it switches between, a form's submit label."""
    labels: list[str] = []
    for m in _CONTROL.finditer(view):
        attrs, inner = m.group(2), m.group(3)
        texts = re.findall(r'"([^"{}<>]{2,80})"', inner)
        texts += [s.strip() for s in re.sub(r"\{[^{}]*\}|<[^>]*>", "\n", inner).split("\n")]
        for s in texts:
            s = s.strip()
            if len(s) >= 2 and re.search(r"\w", s) and s not in labels:
                labels.append(s)
    for s in re.findall(r'submitLabel="([^"]+)"', view):
        if s not in labels:
            labels.append(s)
    return labels


def _dropped_controls(before: str, after: str, brief: str,
                      declared: list[dict] | None = None) -> list[str]:
    """Controls the page had that the rewrite no longer has, when the brief
    did not ask for them to go.

    "It's not deleting from the table" came back as a page with no Delete
    button, reported as "Rewrote /register (version 27)" (Test 5,
    2026-09-28). A control disappears only when the ask says so — a word
    of the control's label beside a word for taking it away or renaming it."""
    asked = brief.lower()
    # A REMOVAL THE PAGE DECLARED IS A DECISION, NOT A LOSS. Taking something
    # away is the commonest way to improve a crowded screen, and this rule let
    # a control vanish only when the USER's ask named it — so removal was
    # something to be requested and never something a designer could propose.
    # Said in `removed` with a reason, it is a move the page may make; the
    # contract is still enforced elsewhere, so this never lets a required
    # control go quietly.
    said = " ".join(str(r.get("what") or "").lower() for r in (declared or []))
    out = []
    for label in _control_labels(before):
        if label in after:
            continue
        if label.lower() in said:
            continue
        stems = [w[:5] for w in re.findall(r"[a-z]{3,}", label.lower())]
        if _TAKE_AWAY.search(brief) and any(s in asked for s in stems):
            continue
        out.append(label)
    gone = sorted(set(re.findall(r"\bworkflows\.(\w+)", before)) - set(re.findall(r"\bworkflows\.(\w+)", after)))
    if gone and not _TAKE_AWAY.search(brief):
        out += [f"the control that runs workflows.{k}" for k in gone]
    return out


def _page_kit_colours(view: str, doc: dict, asked: list[dict]) -> list[str]:
    """`var(--kit-*)` in a page that no palette entry declares.

    A page may now ask for a colour (`needsColours`) and reach it as a token
    — but the property is written under the KEBAB of the declared name, so
    asking for `tableStripe` and writing `--kit-tableStripe` resolves to
    nothing and the whole declaration is dropped at computed time. Same
    failure the kit's own rule exists for, now that a page can make it.
    """
    from services.blueprint.component_kit import _kebab, _KIT_VAR, palette_of

    named = {_kebab(k) for k in palette_of(doc)}
    named |= {_kebab(str(c.get("name") or "")) for c in (asked or []) if isinstance(c, dict)}
    out = []
    for used in sorted(set(_KIT_VAR.findall(view))):
        if used in named:
            continue
        if _kebab(used) in named:
            out.append(f"view.tsx: uses `--kit-{used}`, but the property is written "
                       f"`--kit-{_kebab(used)}` — this one resolves to nothing.")
        else:
            out.append(f"view.tsx: uses `--kit-{used}`, which nothing declares. Ask for it in "
                       "`needsColours` or use a colour that exists.")
    return out


def _currency_codes() -> frozenset[str]:
    from services.blueprint.projection import _LOCALE_CURRENCY
    return frozenset(_LOCALE_CURRENCY.values()) | {"EUR"}


_QUOTED_CODE = re.compile(r"""['"`]([A-Z]{3})['"`]""")
_MONEY_SIGN = re.compile(r"[£€¥₹](?=\s*(?:\d|\{|\$\{))")


def foreign_money(code: str) -> list[str]:
    """Currencies the code fixes for itself — a quoted ISO code (`'GBP'`) or a
    sign before an amount (`£{…}`). Money is shown in the record's own
    currency or the application's (`CURRENCY` from "@/lib/money"); one written
    into code is a guess, and Claimsdesk's kit guessed `'GBP'` for an app kept
    in USD, so one page said £ beside another's US$ (2026-11-06)."""
    codes = _currency_codes()
    found = sorted({c for c in _QUOTED_CODE.findall(code) if c in codes})
    signs = sorted(set(_MONEY_SIGN.findall(code)))
    return found + signs


def _static_findings(load: str, view: str, *, exact: bool = False) -> list[str]:
    """What the compiler cannot see and the rules forbid. A page reproducing a
    drawing (``exact``) is written in the drawing's own colours, so it may use
    hex values; `_drawn_findings` holds it to the drawn ones instead."""
    out = []
    if not view.lstrip().startswith(('"use client"', "'use client'")):
        out.append('view.tsx: the first line must be "use client".')
    if not exact and re.search(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", view):
        out.append("view.tsx: uses a hex colour — use the semantic token classes.")
    if re.search(r"\bfetch\(", load + view):
        out.append("load.ts/view.tsx: calls fetch — read through @/sdk/server, write through workflows.")
    # `@/lib/money` is the one internal a page may read: the prompt names it (`CURRENCY`, the application's own
    # currency) and it holds a single constant. Every other `@/lib/` file and the database are the app's own.
    if re.search(r"@/lib/(?!money['\"])|@/db", load + view):
        out.append("load.ts/view.tsx: imports app internals — only @/sdk, @/sdk/server, @/sdk/client, @/sdk/camera, @/sdk/i18n "
                   "(and CURRENCY from @/lib/money).")
    # SIGNING IN IS THE SDK'S. F&B's sign-in page was rewritten to call
    # next-auth itself and send everyone to two fixed addresses, so a person
    # landed wherever the page guessed rather than on their role's own page
    # (fxa532bj, 2026-10-02). `SignInForm`/`useSignIn` and `SignUpForm`/
    # `useSignUp` land each role where the definition says.
    if re.search(r"""from\s+["']next-auth""", load + view):
        out.append("load.ts/view.tsx: imports next-auth — sign in and up through @/sdk/client "
                   "(SignInForm, useSignIn, SignUpForm, useSignUp); they send each role to its own page.")
    if re.search(r"lorem ipsum|coming soon", view, re.I) or re.search(r"\bTODO\b", view):
        out.append("view.tsx: placeholder copy.")
    # AN ESCAPE IN JSX TEXT IS PRINTED, NOT DECODED. SnapIT's redesigned home
    # read "app \\u2014 verified listings" (2026-10-01): JSX text and attribute
    # strings are not JavaScript strings, so `\u2014` reaches the screen as six
    # characters. Write the character itself (— · ₹), or {"\u2014"} in braces.
    if escaped_in_jsx_text(view):
        out.append("view.tsx: a `\\uXXXX` escape in JSX text or an attribute string is shown literally — "
                   "write the character itself.")
    # A DRAWING may print its own £ in a mock-up figure; it is held to the drawing instead.
    if not exact and (money := foreign_money(load + "\n" + view)):
        out.append(f"load.ts/view.tsx: writes the currency itself ({', '.join(money)}). Money is shown in the "
                   "record's own currency or the application's — `CURRENCY` from \"@/lib/money\" — through "
                   "Intl.NumberFormat or this product's money formatter, so every page says it the same way.")
    # HOW IT MOVES, as written (`motion_rules`); what the browser computes is the look's to measure.
    from services.blueprint.motion_rules import motion_faults
    out += [f"view.tsx: {fault}" for fault in motion_faults(view)]
    return out


#: A `{ … }` with no tag inside it — a value dropped into JSX text. One that
#: CONTAINS markup is a component body or a conditional branch, and stripping
#: those swallows the very text being checked.
_JSX_EXPR = re.compile(r"\{[^{}<>]*\}")
_JSX_TEXT_ESCAPE = re.compile(r">[^<>]*\\u[0-9a-fA-F]{4}[^<>]*<")
_ATTR_ESCAPE = re.compile(r'\s[a-zA-Z-]+="[^"]*\\u[0-9a-fA-F]{4}')


def escaped_in_jsx_text(code: str) -> bool:
    """True when a `\\uXXXX` would be PRINTED rather than decoded.

    This looked for `>…\\uXXXX…<` with no brace between the tags, and every real
    case has one — the escape sits beside a value, as in `>\\u00b7 {nights}<`.
    SnapIT's home read "app \\u2014 verified listings" (2026-10-01) and Stay's
    lead card "Nov 1 – Nov 1 \\u00b7 0 nights" (2026-11-04) with the rule in
    place both times. So the expressions are cut out first and the rule applied
    to the text that is left, which is the text the reader sees. An escape
    INSIDE an expression (`{facts.join(" \\u00b7 ")}`) is a real string: left alone.
    """
    bare = code
    for _ in range(6):
        bare, n = _JSX_EXPR.subn(" ", bare)
        if not n:
            break
    return bool(_JSX_TEXT_ESCAPE.search(bare) or _ATTR_ESCAPE.search(code))


#: An id shown to a reader: a helper that shortens one, a `#` before a
#: foreign key, a key sliced for display, or a key as the whole of an
#: element's text. Keys in `href`, `key=` and `input` are not text and do
#: not match.
_ID_AS_TEXT = (
    re.compile(r"\{\s*short[A-Z]?[a-z]*Id\s*\("),
    re.compile(r"#\$?\{[^}]*(?:\.id\b|[a-z]Id\b)[^}]*\}"),
    re.compile(r"\.(?:id|[a-z]\w*Id)\s*\.\s*slice\("),
    re.compile(r">\s*\{\s*[\w?.]+\.(?:id|[a-z]\w*Id)\s*\}\s*<"),
)
#: A class that draws in the accent (hover and focus states do not count).
_ACCENT_USE = re.compile(r'(?<![:\w-])(?:bg|text|border|ring)-accent\b|variant="accent"|submitVariant="accent"')


def _design_findings(doc: dict, page: dict, view: str) -> list[str]:
    """What the design principles make checkable in the source."""
    out = []
    for rx in _ID_AS_TEXT:
        m = rx.search(view)
        if m:
            out.append(f"view.tsx: shows an id to the reader (`{m.group(0).strip()[:60]}`) — show the "
                       f"record it points at by name instead: load it with recordsById(...) in load.ts.")
            break
    if re.search(r"(?<![:\w-])font-(?:serif|mono)\b", view):
        out.append("view.tsx: `font-serif`/`font-mono` are the browser's faces, not the design's — "
                   "titles use `font-heading`, the rest the body face.")
    launches = any(str(page.get("id")) in [str(x) for x in (w.get("launchedFrom") or [])]
                   for w in doc.get("workflows") or [] if w.get("status") != "DEPRECATED")
    if launches and not _ACCENT_USE.search(view) and str(page.get("pattern") or "") != "auth":
        out.append("view.tsx: nothing on this page is in the accent — the one action this screen is "
                   "for (or its active state) is variant=\"accent\" / submitVariant=\"accent\" / "
                   "bg-accent-subtle.")
    return out


#: How far, per channel on average, a written colour may be from a drawn one.
COLOUR_TOLERANCE = 6
_HEX_IN_VIEW = re.compile(r"#([0-9a-fA-F]{6})\b")
_GRADIENT_CLASS = re.compile(r"(?<![\w-])(?:bg-gradient-to-\w+|bg-linear-[\w\[\]-]+|from-[\w\[\]#/-]+)")


def _drawn_findings(view: str, reference: dict | None) -> list[str]:
    """A page reproducing a drawing is painted in the drawing's colours. Its
    writer reached for the app's token classes and a brand gradient the
    drawing never drew, and the jobs list came out coral where it was drawn
    blue (D3, 2026-10-28) — checked here, colour by colour."""
    if not (reference or {}).get("exact") or not (reference or {}).get("palette"):
        return []
    drawn = [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in reference["palette"]]
    out: list[str] = []
    stray = []
    for m in _HEX_IN_VIEW.finditer(view):
        rgb = tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
        if min(sum(abs(a - b) for a, b in zip(rgb, d)) / 3 for d in drawn) > COLOUR_TOLERANCE:
            stray.append("#" + m.group(1).lower())
    if stray:
        out.append("view.tsx: colours the drawing does not use: " + ", ".join(sorted(set(stray))[:8])
                   + " — use the drawn colour each one stands for (the list under the drawing).")
    if not reference.get("gradients") and _GRADIENT_CLASS.search(view):
        out.append("view.tsx: a gradient (`" + _GRADIENT_CLASS.search(view).group(0) + "`) — the drawing "
                   "paints solid colours; use the drawn one.")
    return out


def _seeing(writer: Any, reference: dict | None) -> Any:
    """The writer, shown the drawing's frames on every call when the page
    reproduces one (`figma_exact_block`) and the client can see images — the
    look's rewrite too, which is where the page is set beside them."""
    images = [str(x) for x in ((reference or {}).get("images") or []) if x]
    if not images or not (reference or {}).get("exact") or not getattr(writer, "accepts_images", False):
        return writer

    def call(**kwargs: Any) -> Any:
        return writer(**kwargs, images=images)
    return call


def _with(client: Any, **changes: Any) -> Any:
    """The same client, asked differently — or the same client, when it is
    not one of ours (a test's stub, a plain callable)."""
    import dataclasses

    if not dataclasses.is_dataclass(client) or not hasattr(client, "max_tokens"):
        return client
    return dataclasses.replace(client, **changes)


def _page_plan(doc: dict, page: dict, client: Any, system: str, spent: list[Any],
               brief: str = "") -> dict | None:
    """The page's decisions, in a budget that cannot swallow the page.

    A plan that fails is not a page that fails: the writer is asked as it
    always was, and the run carries on."""
    t0 = time.monotonic()
    try:
        # LOW EFFORT, BECAUSE DECIDING IS NOT THE HARD PART — measured: asked
        # for this same plan at `high` the model spent all 8,000 tokens
        # thinking and answered nothing (98s); at `low` it answered in 10-15s
        # with five sections and a dozen behaviours. Effort buys deliberation,
        # and deliberation is the thing that was already running away.
        reply = _with(client, max_tokens=PLAN_MAX_TOKENS, effort="low")(
            system=system, user=plan_prompt(doc, page, brief), schema=PAGE_PLAN_SCHEMA)
        if getattr(reply, "usage", None) is not None:
            spent.append((reply.usage, time.monotonic() - t0))
        plan = json.loads(getattr(reply, "text", reply))
        logger.info("[ui_engineer] %s planned in %.0fs: %d section(s), %d behaviour(s)",
                    page.get("id"), time.monotonic() - t0,
                    len(plan.get("sections") or []), len(plan.get("behaviours") or []))
        return plan
    except Exception as exc:  # noqa: BLE001 — a plan is a help, never a gate
        logger.warning("[ui_engineer] %s could not be planned (%s: %s); writing it unplanned",
                       page.get("id"), type(exc).__name__, str(exc)[:160])
        return None


def compose_page(doc: dict, page: dict, app_root: Path, client: Any, *,
                 feedback: str = "", brief: str = "", current: dict | None = None,
                 usage: Any = None, node: str = "page_code", critic: Any = None,
                 on_look: Any = None, relayout_of: dict | None = None,
                 reference: dict | None = None) -> tuple[dict, list[Any]]:
    """Author one page and compile it, returning the accepted `pageCode` body
    and the usage of every call. Raises CompileError when the last round still
    does not compile — the message carries the errors for the next attempt.

    With a ``reference`` (``{"html", "previewUrl", "designId"}`` — a design a
    designer drew for this page) the writer ADAPTS it rather than deciding the
    page: the planning call is skipped (the design is the plan), the style
    rules that would pull it back toward the house look do not apply, and the
    look reviewer sends it back only for something broken, not for taste. The
    compiler and every wiring check hold it exactly as they hold any page.

    With a ``critic``, a page that compiles is LOOKED AT before it is accepted
    (`page_look`): rendered and judged, and sent back once with the review
    as its brief. The better-scoring version is returned; a look that cannot
    happen here accepts the page as the compiler did. The critic's calls are
    in `spent` as `(usage, elapsed, "page_reviewer")`."""
    from services.blueprint import page_look
    from services.blueprint.screen_parts import screen_parts

    # A LARGE SCREEN IS WRITTEN IN PARTS (`screen_parts`), cut along the
    # planner's sections. Written fresh (or laid out again) here; a screen
    # already in parts is changed below with edits that can name a part.
    cut = screen_parts(doc, page)
    if cut and current is None:
        return compose_screen(doc, page, app_root, client, cut, feedback=feedback,
                              brief=brief, critic=critic, on_look=on_look,
                              reference=reference if relayout_of is None else None)

    system = system_prompt(doc)
    spent: list[Any] = []
    note = feedback
    last_errors: list[str] = []
    #: A page reproducing a drawing is looked at beside it, and gets the
    #: rounds closing that distance takes (`page_look.looks_for`).
    drawing = reference if (reference or {}).get("exact") and current is None and relayout_of is None else None
    looks = page_look.looks_for(drawing)
    looks_left = looks if critic is not None else 0
    #: The best the reviewer has scored this page, so a look is only spent
    #: while the page is still getting better (`page_look.worth_another_look`).
    best_score: int | None = None
    looks_taken = 0
    #: The look before this one: a fault it proved that comes back unchanged is
    #: not being fixed, and ends the looks (`page_look.worth_another_look`).
    last_verdict: dict | None = None
    #: A page that already existed is being CHANGED: the reviewer checks the
    #: change did not break it, and sends it back only for that. Its taste
    #: notes are about the page as it was — sent back for a 7/10 the first
    #: time, a changed page was rewritten whole, scored 7/10 again and cost
    #: two minutes for nothing (live, 2026-09-28).
    changing = current is not None
    #: The page as it was before this change, to hold the rewrite to it — an
    #: edit's current code, or the page a whole re-layout replaces.
    original_view = str((current or relayout_of or {}).get("view") or "")
    # THE WHOLE SCREEN, PARTS AND ALL. Held to `view.tsx` alone, a screen in
    # parts lost nothing when a duplicated form left the view and its copy in
    # `parts/drafts.tsx` stayed — and was refused as "took away" seven rounds
    # running, fifty minutes of a redesign (forge-v3, 6syqqixq, 2026-12-13).
    _before = current or relayout_of or {}
    original_whole = "\n".join([original_view, *[str(v) for v in (_before.get("parts") or {}).values()]])
    #: The refusal of the last round that had one, and how many rounds in a row
    #: it came back the same — a writer told the same thing twice is told to
    #: take another way, and a third time the rounds stop rather than repeat.
    last_refusal: tuple[str, ...] | None = None
    repeats = 0
    stopped = ""
    #: What the reviewer is told was asked of the page, when it is changed.
    change = (brief or feedback or "").strip() if changing else ""
    #: The best version seen by the reviewer: (rank, body). Returned when a
    #: rewrite scores lower, fails to compile, or the rounds run out.
    best: tuple[tuple[int, int], dict] | None = None
    # DECIDE, THEN WRITE — in two calls, because one budget holds both and
    # the deciding will take all of it. Skipped on a repair (the decisions
    # were made and the code exists; what is wanted now is a fix).
    #: A page written from a designer's drawing, as opposed to one the model
    #: decides: only a page being written for the first time has one.
    seeded = bool(reference and str(reference.get("html") or "").strip()) \
        and current is None and relayout_of is None
    plan = None if (current or feedback or seeded) else _page_plan(doc, page, client, system, spent,
                                                                   brief if relayout_of else "")
    # WITH THE DECIDING DONE, WRITING NEEDS LITTLE DELIBERATION AND NO ROOM
    # FOR IT. Measured on the page that failed four times: plan at `low` (15s),
    # then write at `low` in 24,000 — 64s, 12,655 characters. The same page
    # asked in one call at `high`/64,000 spent 758s, then 867s, and wrote
    # nothing at all. Without a plan the client is left as it was: that is the
    # old path, and it is what a repair round uses.
    writer = _with(client, effort=WRITE_EFFORT, max_tokens=WRITE_MAX_TOKENS) if (plan or seeded) else client
    writer = _seeing(writer, reference)
    # A look's rewrite has its own round: the compile rounds are for
    # compiling, and a page sent back by the reviewer on the last of them
    # would have nowhere to go.
    rounds = COMPILE_ROUNDS + (looks - 1 if looks_left else 0)
    for round_ in range(1, rounds + 1):
        t0 = time.monotonic()
        #: What this round was asked to change: the page to go back to when the
        #: round's rewrite lost something the page had.
        started_from = current
        editing = current is not None
        reply = writer(system=system, user=user_prompt(doc, page, feedback=note, brief=brief,
                                                       current=current, plan=plan,
                                                       relayout_of=relayout_of,
                                                       reference=reference if seeded else None),
                       schema=edit_schema((current or {}).get("parts") or {}) if editing else PAGE_CODE_SCHEMA)
        text = getattr(reply, "text", reply)
        if getattr(reply, "usage", None) is not None:
            spent.append((reply.usage, time.monotonic() - t0))
        try:
            body = json.loads(text)
        except json.JSONDecodeError as exc:
            note = f"Your reply was not valid JSON ({exc}). Return the object only."
            continue
        load, view = str(body.get("load") or ""), str(body.get("view") or "")
        parts = dict((current or {}).get("parts") or {})     # a split screen keeps its parts
        emitted = len(load) + len(view)
        if editing and [n for n in body.get("needs") or [] if str(n).strip()]:
            # NOTHING IS WRITTEN AROUND A MISSING WORKFLOW. The writer says
            # what the change needs; the caller adds it and asks again.
            raise NeedsWorkflow(list(body.get("needs") or []))
        if editing:
            # A file left empty keeps its current contents; the edits apply
            # to whatever each file then is.
            base = {"load": load or str(current.get("load") or ""),
                    "view": view or str(current.get("view") or ""), "parts": parts}
            edits = [e for e in body.get("edits") or [] if isinstance(e, dict)]
            emitted += sum(len(str(e.get("find") or "")) + len(str(e.get("replace") or "")) for e in edits)
            try:
                files = apply_edits(base, edits)
            except EditsDidNotApply as exc:
                note = ("Nothing was applied — these edits did not match the current code exactly:\n"
                        f"{exc}\nThe current code is unchanged; quote from it exactly.")
                logger.warning("[ui_engineer] %s round %d: edits did not apply: %s",
                               page.get("id"), round_, str(exc)[:300])
                continue
            load, view = files["load"], files["view"]
            parts = {k[5:]: v for k, v in files.items() if k.startswith("part:")}
        view = _use_client_first(view)
        parts = {k: _use_client_first(v) for k, v in parts.items()}
        if parts:
            # A SECTION IS DRAWN BY ONE FILE. The frame and a part wrote the same panel, side by side (FitTrackr's dashboard
            # showed Quick Actions twice); the copy that is not the owner's is taken out, with no model call.
            view, parts, repeated = drop_repeated_sections(doc, page, view, parts, app_root=app_root)
            for line in repeated:
                logger.info("[ui_engineer] %s: %s", page.get("id"), line)
        whole = "\n".join([view, *parts.values()])            # what the screen does, parts and all
        # A DESIGNER'S PAGE IS NOT HELD TO THE HOUSE STYLE: those rules exist to
        # keep the model's own pages from looking alike, and here they would
        # push the rewrite back toward the look the design was chosen to replace.
        design = (_drawn_findings(whole, reference) if (seeded or (reference or {}).get("exact"))
                  and (reference or {}).get("format") != "forge-mock"
                  else _design_findings(doc, page, whole))
        errors = (_static_findings(load, view, exact=_raw_values(reference))
                  + _simulated_writes(whole) + _unwired_actions(doc, page, whole)
                  + _unfollowed_flows(doc, page, whole)
                  + _unread_handoffs(doc, page, load, whole)
                  + typecheck(doc, app_root, str(page.get("id")), load, view, parts=parts))
        if original_view:
            judged = _judgement(body)
            errors += _page_kit_colours(view, doc, judged.get("needsColours") or [])
            dropped = _dropped_controls(original_whole, whole, change or brief,
                                        judged.get("removed"))
            if dropped:
                errors.append("view.tsx: the rewrite took away what the page had and the ask did not "
                              "say to remove: " + "; ".join(f"`{d}`" for d in dropped[:6]) + " — keep "
                              "them; if one cannot work as asked, keep it and name the change in `needs`.")
        # THE STYLE RULES ASK AGAIN; THEY NEVER COST A PAGE. A page that
        # compiles and runs is kept on the last round whatever its design
        # findings — losing the page is worse than an unaccented button.
        if design and not errors and round_ >= COMPILE_ROUNDS:
            logger.warning("[ui_engineer] %s accepted with design findings: %s",
                           page.get("id"), "; ".join(design)[:400])
        else:
            errors += design
        if not errors:
            body = {"page": str(page.get("id")), "rationale": str(body.get("rationale") or ""),
                    "load": load, "view": view, **({"parts": parts} if parts else {}),
                    "requirements": list(page.get("requirements") or []),
                    **_judgement(body)}
            if looks_left:
                # LOOK BEFORE ACCEPTING. Rendered with sample data and judged
                # on the screenshots; a `revise` is one more round with the
                # review as the brief. The reviewer's rank decides between
                # the versions it saw — a rewrite is not always better.
                looks_left -= 1
                looks_taken += 1
                try:
                    verdict, cost = page_look.look_at(doc, page, Path(app_root), load, view, critic,
                                                      attempt=looks - looks_left,
                                                      change=change, parts=parts, drawing=drawing)
                except page_look.LookUnavailable as exc:
                    logger.info("[ui_engineer] %s not looked at (%s); accepted as compiled", page.get("id"), exc)
                    looks_left = 0
                else:
                    if cost[0] is not None:
                        spent.append((cost[0], cost[1], "page_reviewer"))
                    if on_look is not None:
                        try:
                            on_look(verdict)
                        except Exception:  # noqa: BLE001 — narration never fails a page
                            pass
                    seen = (page_look.rank(verdict), body)
                    climbing = page_look.worth_another_look(
                        verdict, None if best is None else best_score, before=last_verdict)
                    last_verdict = verdict
                    if best is None or seen[0] > best[0]:
                        best = seen
                    if isinstance(verdict.get("score"), (int, float)):
                        best_score = max(best_score or 0, int(verdict["score"]))
                    # A LOOK IS SPENT ON A PAGE THAT IS STILL CLIMBING. The
                    # budget used to be a flat two and the page shipped
                    # whatever it had: fifteen of eighteen were still `revise`
                    # when they ran out (2026-11-04). It is a ceiling now, and
                    # a page that a rewrite failed to improve stops here
                    # rather than spending the rest on the same reading.
                    if not climbing:
                        looks_left = 0
                    # A CHANGE GOES BACK FOR WHAT IT CAUSED: something proved
                    # broken, or an issue the reviewer marks as the change's.
                    must_fix = (verdict.get("verdict") != "pass" and not changing) or (
                        changing and bool(verdict.get("broken") or page_look.caused_by_change(verdict)))
                    if seeded:
                        # Taste was the designer's call; only a broken page goes back —
                        # or, for a drawing reproduced, one that does not look like it.
                        must_fix = bool(verdict.get("broken")) or (
                            drawing is not None and verdict.get("verdict") != "pass")
                    if must_fix and not looks_left:
                        # SAID OUT LOUD. Both builds of 2026-11-04 reported no
                        # failures while their own reviewer had rejected most
                        # of their pages; the verdicts were in the ledger and
                        # nothing read them back. A page that ships below the
                        # bar says so in the log of the run that shipped it.
                        logger.warning("[ui_engineer] %s ships at %s/10, still `revise` after "
                                       "%d look(s): %s", page.get("id"), verdict.get("score"),
                                       looks_taken,
                                       "; ".join(str(i.get("problem") or "")
                                                 for i in (verdict.get("issues") or [])[:3]))
                    if must_fix and looks_left and round_ < rounds:
                        # THE REVIEW IS A REFUSAL, NOT A WISH. Handed as the
                        # brief ("what is wanted of it now") the first trial's
                        # rewrite of a list page changed one border and kept
                        # every issue; as feedback it is what the writer is
                        # told to fix, every one, keeping what worked.
                        current = {"load": load, "view": view, "parts": parts}
                        note = page_look.look_brief(verdict, change_only=changing)
                        logger.info("[ui_engineer] %s sent back by the reviewer (%s/10)",
                                    page.get("id"), verdict.get("score"))
                        continue
                    body = best[1]
            # WHAT IT COST, WHERE SOMEBODY CAN COUNT IT. This node is the
            # longest in a build — 343s of a 616s run on a ONE-PAGE
            # calculator — and nothing recorded whether that was one round or
            # three. The run ledger says `ok: true` and a duration; the usage
            # ledger had no row for it at all. So the only honest answer to
            # "why is it slow" was to guess, and neither COMPILE_ROUNDS nor
            # the 36k-character system prompt can be tuned on a guess.
            #
            # The loop already knows: one entry in `spent` per model call.
            logger.info("[ui_engineer] %s composed in %d round(s), %d chars emitted "
                        "(page now load %d + view %d)",
                        page.get("id"), round_, emitted, len(body["load"]), len(body["view"]))
            return body, spent
        last_errors = errors
        refusal = tuple(sorted(errors))
        repeats = repeats + 1 if refusal == last_refusal else 0
        last_refusal = refusal
        logger.warning("[ui_engineer] %s round %d: %d error(s): %s", page.get("id"), round_,
                       len(errors), "; ".join(errors[:3])[:400])
        if repeats >= 2:
            # THE SAME REFUSAL THREE TIMES IS NOT GOING TO CHANGE ON THE FOURTH.
            # The rounds stop here and say so; the caller hears why, in words.
            stopped = f"the same refusal came back {repeats + 1} rounds running, so the writer stopped rather than try it again"
            logger.warning("[ui_engineer] %s stopped at round %d: %s", page.get("id"), round_, stopped)
            break
        # A ROUND THAT LOST SOMETHING IS NOT THE PAGE TO GO ON FROM. Each round
        # edits the page it is handed; handed the rewrite that dropped the
        # buttons, the next round had to put back what it could no longer see.
        lost = any("took away what the page had" in e for e in errors)
        current = started_from if lost and started_from is not None else {"load": load, "view": view, "parts": parts}
        note = ("The TypeScript compiler (strict) and the page rules refused it:\n"
                + "\n".join(f"- {e}" for e in errors[:40]))
        if lost and started_from is not None:
            note += ("\nThat rewrite was set aside: you are given the page as it was before it, every "
                     "control still there. Make the change on this page and keep each of those controls.")
        if repeats == 1:
            note += ("\nThis is the SAME refusal as the round before — what you changed did not reach it. "
                     "Take another way: make the smallest edits that remove exactly these faults, keep "
                     "every control the screen has (move one if it must move, never drop it), and if "
                     "something cannot be done as asked, keep it and say so in `needs`.")
    if best is not None:
        # The rewrite the reviewer asked for did not compile; the version it
        # judged did. A look never loses a page.
        logger.info("[ui_engineer] %s keeps the version the reviewer saw", page.get("id"))
        return best[1], spent
    if stopped:
        raise CompileError(f"{page.get('id')}: {stopped} — " + "; ".join(last_errors[:12]))
    raise CompileError(f"{page.get('id')}: still does not compile after {COMPILE_ROUNDS} rounds — "
                       + "; ".join(last_errors[:12]))


#: The reply for one part of a split screen: its whole file.
PART_CODE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["rationale", "code"],
    "properties": {
        "rationale": {"type": "string", "description": "One or two sentences: how this part works."},
        "code": {"type": "string", "description": "The full contents of this part's file."},
    },
}


def _part_names(parts: list[dict]) -> str:
    return "\n".join(f"  - parts/{p['key']}.tsx — {p['label']}: import {p['component']} from \"./parts/{p['key']}\";"
                     for p in parts)


#: How a page's code honours the flows' hand-offs (`app_flows.hand_offs`).
HAND_OFF_RULE = (
    "Each move is something a person does on this screen and where it leads. `go`: when it is done — "
    "its workflow succeeded, or the choice was made — take them there with router.push(href(pages.<to>, "
    "params, query)), and when it `carries` a record, open that record there (the `{id}` in `address` is "
    "the id of the record it chose, or the one its workflow wrote). `offer`: they stay; once it is done, "
    "show the way there — a link or a button to it beside the confirmation. `menu`: "
    "nothing to add; they go on by themselves. A move with no control on this screen yet needs one."
)


#: How a page's code honours `PageSection.roles`. ASKED, NOT COPIED: the owner
#: changes who sees a section in App settings → Permissions after the page is
#: written, so the code asks the permission matrix (`canSee`) instead of
#: holding the role names the brief names today.
SECTION_ROLES_RULE = (
    "A section that names `roles` is only for people of those roles, and who they are can change "
    "after this page is written: load.ts asks `await canSee({ page: \"<this page's route>\", section: "
    "\"<the section's key>\" }, ctx.user)` (from \"@/sdk/server\"), does not read that section's records "
    "when it says no, and returns the answer to the view; the view draws the section — and its tab, its "
    "control, its menu of actions — only when it is yes. Never compare the role's name in the code. "
    "Everyone else sees the screen without it, as if it were never there."
)


def brief_sections(doc: dict, sections: list[dict]) -> list[dict]:
    """The sections as the page writer reads them: entities and roles by name."""
    from services.blueprint.screen_parts import section_audience

    ents = {str(e.get("id")): e.get("name") for e in (doc.get("data") or {}).get("entities") or []}
    out = []
    for sec in sections:
        row = {k: v for k, v in sec.items() if k not in ("entity", "roles") and v not in (None, [], "")}
        if sec.get("entity"):
            row["entity"] = ents.get(str(sec.get("entity"))) or sec.get("entity")
        if section_audience(doc, sec):
            row["roles"] = section_audience(doc, sec)
        out.append(row)
    return out


def frame_prompt(doc: dict, page: dict, parts: list[dict], *, plan: dict | None = None,
                 feedback: str = "", brief: str = "", current: dict | None = None,
                 reference: dict | None = None) -> str:
    """Ask for the screen's data and its frame — not its parts."""
    from services.blueprint.app_sdk import workflow_keys
    from services.blueprint.screen_parts import frame_workflows

    keys = workflow_keys(doc)
    mine = [f"workflows.{keys.get(w)}" for w in frame_workflows(doc, page, parts) if keys.get(w)]
    out = ["Write this SCREEN's data and its frame.\n\n```json\n" + prompt_json(_page_brief(doc, page), indent=2)
           + "\n```",
           "\nTHIS SCREEN IS WRITTEN IN PARTS, each its own file written separately against what your "
           "load.ts returns:\n" + _part_names(parts) + "\n\n"
           "You write two files. load.ts — everything the WHOLE screen shows, every part's records "
           "included: each part reads its data from what load returns. view.tsx — the frame only: the "
           "screen's header and its own actions, the tabs (`?tab=<part key>` chooses the open one; the "
           "first when none), and each part where it goes as `<CouponsPart data={props} />` — `data` is "
           "exactly what load returns. Do NOT write the parts' contents; they are written next."
           + ("\n\nA part whose section names `roles` is the frame's to show or not: its tab and the part "
              "itself only for those roles. " + SECTION_ROLES_RULE
              if any(sec.get("roles") for p in parts for sec in p["sections"]) else ""),
           ("\nThe frame itself runs: " + ", ".join(mine) + "." if mine else
            "\nEvery workflow launched here is run by a part; the frame runs none.")]
    if reference:
        # A DESIGNER'S DRAWING OF THE WHOLE SCREEN: the frame follows its header, its arrangement and
        # where its regions sit; each part is then written from the region it draws.
        out.append(reference_block(reference))
    if plan:
        out.append("\nYour plan for the screen:\n```json\n" + prompt_json(plan, indent=2) + "\n```")
    if note := zone_note(doc, page):
        out.append(note)
    if brief:
        out.append(f"\nWhat is wanted of it now:\n{brief}")
    if current:
        out.append("\nYour last frame, refused:\n"
                   f"```ts\n// load.ts\n{current.get('load')}\n```\n```tsx\n// view.tsx\n{current.get('view')}\n```")
    if feedback:
        out.append(f"\nWhy it was refused — fix exactly this:\n{feedback}")
    return "\n".join(out)


def part_prompt(doc: dict, page: dict, part: dict, load: str, *, feedback: str = "",
                brief: str = "", current: str = "", reference: dict | None = None) -> str:
    """Ask for one part of a split screen, against the screen's load."""
    from services.blueprint.app_sdk import workflow_keys

    keys = workflow_keys(doc)
    sections = brief_sections(doc, part["sections"])
    runs = [f"workflows.{keys.get(w)}" for w in part["workflows"] if keys.get(w)]
    screen = {k: v for k, v in _page_brief(doc, page).items() if k in ("page", "primaryEntity", "roles", "content")}
    out = [f"Write ONE PART of a screen: parts/{part['key']}.tsx — {part['label']}.",
           "\nThe screen:\n```json\n" + prompt_json(screen, indent=2) + "\n```",
           "\nThis part draws these sections — its list, the panel a chosen record opens in, its "
           "dialogs:\n```json\n" + prompt_json(sections, indent=2) + "\n```",
           ("\nThis part runs: " + ", ".join(runs) + " — each needs its control here." if runs
            else "\nThis part runs no workflow of its own."),
           "\nThe screen's load.ts — your data is exactly what it returns:\n```ts\n" + load + "\n```",
           "\nThe file: \"use client\" on the first line; "
           f"`import type {{ load }} from \"../load\"; type Data = NonNullable<Awaited<ReturnType<typeof load>>>;` "
           f"and `export default function {part['component']}({{ data }}: {{ data: Data }}) {{ … }}`. "
           "The frame draws the screen's header and the tabs — draw this part whole beneath them: a "
           "record opened in a panel is read from and written to the address (`?<param>=<id>` with "
           "useSearchParams and useRouter), so a link lands on it. Imports as for a page; the only "
           "sibling file you import is ../load, for its type."]
    if any(sec.get("roles") for sec in sections):
        out.append("\n" + SECTION_ROLES_RULE)
    if reference:
        out.append(reference_block(reference)
                   + "This is the whole screen as drawn. Write ONLY the region that shows the sections above, "
                   "in the design's own style; the frame draws the rest.\n")
    if note := zone_note(doc, {**page, "name": f"{page.get('name') or ''} {part.get('label') or ''} {part.get('key') or ''}"}):
        out.append(note)
    if brief:
        out.append(f"\nWhat is wanted of the screen now:\n{brief}")
    if current:
        out.append(f"\nYour last version of this part, refused:\n```tsx\n{current}\n```")
    if feedback:
        out.append(f"\nWhy it was refused — fix exactly this:\n{feedback}")
    return "\n".join(out)


def _errors_by_file(errors: list[str], parts: list[dict]) -> dict[str, list[str]]:
    """`{"frame": […], "<part key>": […]}` — each error with the file it is in."""
    out: dict[str, list[str]] = {}
    for e in errors:
        hit = next((p["key"] for p in parts if e.startswith(f"parts/{p['key']}.tsx")), None)
        out.setdefault(hit or "frame", []).append(e)
    return out


def _route_unwired(doc: dict, page: dict, parts: list[dict], errors: list[str]) -> dict[str, list[str]]:
    """An unwired workflow is the part's that runs it, or the frame's."""
    from services.blueprint.app_sdk import workflow_keys

    keys = workflow_keys(doc)
    owner = {f"workflows.{keys.get(w)}": p["key"] for p in parts for w in p["workflows"] if keys.get(w)}
    out: dict[str, list[str]] = {}
    for e in errors:
        hit = next((key for ref, key in owner.items() if re.search(re.escape(ref) + r"\b", e)), "frame")
        out.setdefault(hit, []).append(e.replace("view.tsx:", f"parts/{hit}.tsx:" if hit != "frame" else "view.tsx:", 1))
    return out


def _write_part(doc: dict, page: dict, part: dict, app_root: Path, call: Any, writer: Any, *,
                load: str, view: str, siblings: dict[str, str], brief: str = "", note: str = "",
                current_code: str = "", reference: dict | None = None) -> tuple[str, str, list[str]]:
    """One part of a split screen, written against the screen's load and
    compiled with `siblings` beside it: `(key, code, errors left)`."""
    pid = str(page.get("id"))
    code, errors = current_code, []
    for _ in range(COMPILE_ROUNDS):
        body = call(part_prompt(doc, page, part, load, feedback=note, brief=brief, current=code,
                                reference=reference),
                    PART_CODE_SCHEMA, writer)
        if body is None:
            note = "Your reply was not valid JSON. Return the object only."
            continue
        code = _use_client_first(str(body.get("code") or ""))
        own = [e.replace("view.tsx", f"parts/{part['key']}.tsx")
               for e in _static_findings("", code, exact=_raw_values(reference))
               + _drawn_findings(code, reference)
               if not e.startswith("load.ts:")] + _simulated_writes(code)
        compiled = typecheck(doc, app_root, pid, load, view, parts={**siblings, part["key"]: code})
        errors = own + [e for e in compiled if e.startswith(f"parts/{part['key']}.tsx")]
        if not errors:
            return part["key"], code, []
        note = ("The TypeScript compiler (strict) and the page rules refused it:\n"
                + "\n".join(f"- {e}" for e in errors[:40]))
    return part["key"], code, errors


def _caller(system: str, spent: list, lock: Any) -> Any:
    """`call(user, schema, writer) -> dict | None`, its usage counted in `spent`."""
    def call(user: str, schema: dict, writer: Any) -> dict | None:
        t0 = time.monotonic()
        reply = writer(system=system, user=user, schema=schema)
        if getattr(reply, "usage", None) is not None:
            with lock:
                spent.append((reply.usage, time.monotonic() - t0))
        try:
            return json.loads(getattr(reply, "text", reply))
        except json.JSONDecodeError:
            return None
    return call


def reshape_screen(doc: dict, page: dict, app_root: Path, client: Any, current: dict, *,
                   brief: str = "", critic: Any = None, on_look: Any = None) -> tuple[dict, list[Any]]:
    """Change a screen already written in parts, when the change adds or
    takes away parts of it — a tab added, a section removed.

    An edit can only change files that exist, so a new section of a split
    screen had nowhere to be written and a removed one stayed behind as a file
    nothing imported. Here: the frame and the parts that stay are edited with
    the new parts stubbed and the gone ones absent; then each new part is
    written against the edited load; then the whole screen is compiled, each
    failure sent to the file it is in. A change that keeps the same parts is
    `compose_page`'s edit, unchanged."""
    import concurrent.futures as cf

    from services.blueprint import page_look
    from services.blueprint.screen_parts import part_key, screen_parts, stub_part

    have = dict(current.get("parts") or {})
    cut = screen_parts(doc, page)
    if cut:
        keep_keys = {p["key"] for p in cut} & set(have)
        new = [p for p in cut if p["key"] not in have]
    else:
        # Fewer sections than a split needs: the parts whose sections remain
        # stay parts; nothing new is cut.
        anchors = {part_key(sec.get("key")) for sec in page.get("sections") or []
                   if isinstance(sec, dict) and str(sec.get("placement") or "main") in ("main", "tab")}
        keep_keys, new = set(have) & anchors, []
    gone = sorted(set(have) - keep_keys)
    if not new and not gone:
        return compose_page(doc, page, app_root, client, brief=brief, current=current,
                            critic=critic, on_look=on_look)
    pid = str(page.get("id"))
    stubs = {p["key"]: stub_part(p["component"]) for p in new}
    files_note = "\n\nTHE SCREEN'S FILES CHANGE WITH IT."
    if new:
        files_note += ("\nNew parts, each written NEXT by another writer — do not edit their stub files; "
                       "in view.tsx import each and place it where its section goes, and make load.ts "
                       "return what it shows:\n" + _part_names(new))
    if gone:
        files_note += ("\nParts that are gone (their files are deleted): "
                       + ", ".join(f"parts/{k}.tsx" for k in gone)
                       + " — take each one's import and its place out of view.tsx, and out of load.ts "
                         "whatever only it read.")
    # THE FRAME IS NOT ASKED TO RUN WHAT A NEW PART RUNS. Checked against the
    # whole page, the edit would be refused for a new part's workflows that
    # only the part — not written yet — offers.
    theirs = {w for p in new for w in p["workflows"]}
    staging = {**doc, "workflows": [
        {**w, "launchedFrom": [x for x in w.get("launchedFrom") or [] if str(x) != pid]}
        if isinstance(w, dict) and str(w.get("id")) in theirs else w
        for w in doc.get("workflows") or []]}
    staged = {**current, "parts": {**{k: have[k] for k in keep_keys}, **stubs}}
    body, spent = compose_page(staging, page, app_root, client, brief=(brief + files_note).strip(),
                               current=staged)
    load, view = str(body.get("load") or ""), str(body.get("view") or "")
    kept = {k: v for k, v in (body.get("parts") or {}).items() if k in keep_keys}
    unplaced = [p for p in new if f"./parts/{p['key']}" not in view]
    if unplaced:
        raise CompileError(f"{pid}: the reshaped frame never places " + ", ".join(
            f"parts/{p['key']}.tsx" for p in unplaced))

    system = system_prompt(doc)
    lock = threading.Lock()
    call = _caller(system, spent, lock)
    written = dict(kept)
    siblings = {**kept, **stubs}
    if new:
        with cf.ThreadPoolExecutor(min(4, len(new))) as pool:
            results = list(pool.map(carrying(lambda p: _write_part(doc, page, p, app_root, call, client, load=load,
                                                          view=view, siblings=siblings, brief=brief)), new))
        for key, code, errors in results:
            if errors:
                raise CompileError(f"{pid}: parts/{key}.tsx still does not compile after "
                                   f"{COMPILE_ROUNDS} rounds — " + "; ".join(errors[:8]))
            written[key] = code

    # THE WHOLE SCREEN, against the real definition.
    for round_ in range(COMPILE_ROUNDS):
        # A SECTION IS DRAWN BY ONE FILE: the frame and the parts do not see each other's, so a panel can come out twice.
        view, written, repeated = drop_repeated_sections(doc, page, view, written, app_root=app_root)
        for line in repeated:
            logger.info("[ui_engineer] %s: %s", pid, line)
        whole = "\n".join([view, *written.values()])
        compiled = typecheck(doc, app_root, pid, load, view, parts=written)
        wiring = (_unwired_actions(doc, page, whole) + _unread_handoffs(doc, page, load, whole)
                  + _unfollowed_flows(doc, page, whole))
        if not compiled and not wiring:
            break
        if round_ == COMPILE_ROUNDS - 1:
            raise CompileError(f"{pid}: the reshaped screen does not hold together — "
                               + "; ".join((compiled + wiring)[:8]))
        faults = _errors_by_file(compiled, cut or [{"key": k} for k in written])
        routed = _route_unwired(doc, page, cut, wiring) if cut else ({"frame": wiring} if wiring else {})
        for key, errs in routed.items():
            faults.setdefault(key, []).extend(errs)
        fresh = {p["key"]: p for p in new}
        for key, errs in faults.items():
            text = "The screen, put together, refused this file:\n" + "\n".join(f"- {e}" for e in errs[:30])
            if key in fresh:
                _, code, _errs = _write_part(doc, page, fresh[key], app_root, call, client, load=load,
                                             view=view, siblings=written, brief=brief, note=text,
                                             current_code=written[key])
                written[key] = code
            else:
                fixed, more = compose_page(doc, page, app_root, client, feedback=text,
                                           current={"load": load, "view": view, "parts": written})
                spent += more
                load, view = str(fixed.get("load") or load), str(fixed.get("view") or view)
                written = {**written, **{k: v for k, v in (fixed.get("parts") or {}).items() if k in written}}
    out = {**body, "load": load, "view": view, "parts": written}
    if critic is not None:
        try:
            verdict, cost = page_look.look_at(doc, page, Path(app_root), load, view, critic,
                                              change=brief, parts=written)
            if cost[0] is not None:
                spent.append((cost[0], cost[1], "page_reviewer"))
            if on_look is not None:
                on_look(verdict)
        except page_look.LookUnavailable as exc:
            logger.info("[ui_engineer] %s not looked at (%s); accepted as compiled", pid, exc)
        except Exception:  # noqa: BLE001 — narration never fails a screen
            pass
    logger.info("[ui_engineer] %s reshaped: +%d part(s), -%d part(s)", pid, len(new), len(gone))
    return out, spent


def compose_screen(doc: dict, page: dict, app_root: Path, client: Any, parts: list[dict], *,
                   feedback: str = "", brief: str = "", critic: Any = None,
                   on_look: Any = None, reference: dict | None = None) -> tuple[dict, list[Any]]:
    """Author a large screen as its frame and its parts (`screen_parts`):
    the frame (load.ts + view.tsx) first, compiled with the parts stubbed;
    then every part side by side, each compiled with its siblings stubbed;
    then the whole screen, compiled together and held to the page rules, with
    each failure sent back to the file it is in. Returns the `pageCode` body,
    `parts` included, and the usage of every call."""
    import concurrent.futures as cf

    from services.blueprint import page_look
    from services.blueprint.screen_parts import stub_part

    system = system_prompt(doc)
    spent: list[Any] = []
    lock = threading.Lock()
    pid = str(page.get("id"))

    def call(user: str, schema: dict, writer: Any) -> dict | None:
        t0 = time.monotonic()
        reply = writer(system=system, user=user, schema=schema)
        if getattr(reply, "usage", None) is not None:
            with lock:
                spent.append((reply.usage, time.monotonic() - t0))
        try:
            return json.loads(getattr(reply, "text", reply))
        except json.JSONDecodeError:
            return None

    stubs = {p["key"]: stub_part(p["component"]) for p in parts}
    # A SCREEN WRITTEN FROM A DESIGNER'S DRAWING, as a page is (`compose_page`): the drawing is the plan, so
    # the planning call is skipped, and the frame and every part are shown it.
    seeded = bool(reference and str(reference.get("html") or "").strip()) and not feedback
    shown = reference if seeded else None
    plan = None if (feedback or seeded) else _page_plan(doc, page, client, system, spent, brief)
    writer = _with(client, effort=WRITE_EFFORT, max_tokens=WRITE_MAX_TOKENS) if (plan or seeded) else client
    writer = _seeing(writer, shown if seeded else None)

    # 1. THE FRAME: the screen's data and where each part goes.
    load = view = ""
    note, current = feedback, None
    for _ in range(COMPILE_ROUNDS):
        body = call(frame_prompt(doc, page, parts, plan=plan, feedback=note, brief=brief, current=current,
                                 reference=shown if current is None else None),
                    PAGE_CODE_SCHEMA, writer)
        if body is None:
            note = "Your reply was not valid JSON. Return the object only."
            continue
        load, view = str(body.get("load") or ""), _use_client_first(str(body.get("view") or ""))
        missing = [p for p in parts if f"./parts/{p['key']}" not in view]
        errors = (_static_findings(load, view, exact=_raw_values(shown)) + _drawn_findings(view, shown)
                  + [f"view.tsx: the frame never places parts/{p['key']}.tsx — import {p['component']} "
                     f"from \"./parts/{p['key']}\" and render <{p['component']} data={{props}} />." for p in missing]
                  + typecheck(doc, app_root, pid, load, view, parts=stubs))
        if not errors:
            break
        current, note = {"load": load, "view": view}, (
            "The TypeScript compiler (strict) and the page rules refused it:\n" + "\n".join(f"- {e}" for e in errors[:40]))
    else:
        raise CompileError(f"{pid}: the screen's frame still does not compile after {COMPILE_ROUNDS} rounds — {note[:600]}")

    # 2. THE PARTS, side by side, each against the frame and stubbed siblings.
    def write_part(part: dict, note: str = "", current_code: str = "") -> tuple[str, str, list[str]]:
        return _write_part(doc, page, part, app_root, call, writer, load=load, view=view,
                           siblings=stubs, brief=brief, note=note, current_code=current_code,
                           reference=shown if not current_code else None)

    written: dict[str, str] = {}
    with cf.ThreadPoolExecutor(min(4, len(parts))) as pool:
        for key, code, errors in pool.map(carrying(lambda p: write_part(p, feedback)), parts):
            if errors:
                raise CompileError(f"{pid}: parts/{key}.tsx still does not compile after "
                                   f"{COMPILE_ROUNDS} rounds — " + "; ".join(errors[:8]))
            written[key] = code

    # 3. THE WHOLE SCREEN: compiled together, held to the page's rules.
    for round_ in range(COMPILE_ROUNDS):
        whole = "\n".join([view, *written.values()])
        compiled = typecheck(doc, app_root, pid, load, view, parts=written)
        wiring = (_unwired_actions(doc, page, whole) + _unread_handoffs(doc, page, load, whole)
                  + _unfollowed_flows(doc, page, whole))
        if not compiled and not wiring:
            break
        if round_ == COMPILE_ROUNDS - 1:
            raise CompileError(f"{pid}: the screen does not hold together — " + "; ".join((compiled + wiring)[:8]))
        faults = _errors_by_file(compiled, parts)
        for key, errs in _route_unwired(doc, page, parts, wiring).items():
            faults.setdefault(key, []).extend(errs)
        for key, errs in faults.items():
            text = "The screen, put together, refused this file:\n" + "\n".join(f"- {e}" for e in errs[:30])
            if key == "frame":
                body = call(frame_prompt(doc, page, parts, plan=plan, feedback=text, brief=brief,
                                         current={"load": load, "view": view}), PAGE_CODE_SCHEMA, writer)
                if body:
                    load = str(body.get("load") or load)
                    view = _use_client_first(str(body.get("view") or view))
            else:
                part = next(p for p in parts if p["key"] == key)
                _, code, _errs = write_part(part, text, written[key])
                written[key] = code

    body = {"page": pid, "rationale": str((plan or {}).get("state") or ""), "load": load, "view": view,
            "parts": written, "requirements": list(page.get("requirements") or [])}
    # 4. LOOKED AT AS ONE SCREEN, when a reviewer is at hand. A look never
    # loses a screen: the review is reported, and the screen kept as compiled.
    # A SCREEN REPRODUCING A DRAWING is looked at beside it and, while it does
    # not look like it, edited with the differences as the brief (the edit
    # path names parts, so a split screen is changed where it differs).
    drawing = shown if (shown or {}).get("exact") else None
    if critic is not None:
        best: tuple[tuple[int, int], dict] | None = None
        previous: dict | None = None
        for attempt in range(1, page_look.looks_for(drawing) + 1):
            try:
                verdict, cost = page_look.look_at(doc, page, Path(app_root), body["load"], body["view"], critic,
                                                  attempt=attempt, parts=body.get("parts") or None,
                                                  drawing=drawing)
                if cost[0] is not None:
                    spent.append((cost[0], cost[1], "page_reviewer"))
                if on_look is not None:
                    on_look(verdict)
            except page_look.LookUnavailable as exc:
                logger.info("[ui_engineer] %s not looked at (%s); accepted as compiled", pid, exc)
                break
            except Exception as exc:  # noqa: BLE001 — narration never fails a screen
                logger.warning("[ui_engineer] %s: the look failed (%s: %s); the screen is kept as it is",
                               pid, type(exc).__name__, str(exc)[:300])
                break
            if best is None or page_look.rank(verdict) > best[0]:
                best = (page_look.rank(verdict), body)
            if drawing is None or verdict.get("verdict") == "pass" or attempt == page_look.looks_for(drawing):
                break
            if attempt > 1 and page_look.faults(verdict) and page_look.faults(verdict) == page_look.faults(previous):
                logger.info("[ui_engineer] %s: the same fault came back after a rewrite; looks end here", pid)
                break
            previous = verdict
            try:
                body, more = compose_page(doc, page, app_root, client, feedback=page_look.look_brief(verdict),
                                          current={"load": body["load"], "view": body["view"],
                                                   "parts": body.get("parts") or {}},
                                          reference=drawing)
                spent.extend(more)
            except (CompileError, EditsDidNotApply, ValueError) as exc:
                logger.warning("[ui_engineer] %s: likeness rewrite not kept (%s: %s)", pid,
                               type(exc).__name__, str(exc)[:300])
                break
        if best is not None:
            body = best[1]
    logger.info("[ui_engineer] %s composed as a screen: frame + %d part(s), %d chars",
                pid, len(written), len(load) + len(view) + sum(len(c) for c in written.values()))
    return body, spent


# ---------------------------------------------------------------------------
# The direction
# ---------------------------------------------------------------------------

def direction_prompts(doc: dict) -> tuple[str, str]:
    from services.blueprint import skills as design_skills
    app = doc.get("application") or {}
    ds = doc.get("designSystem") or {}
    system = ("You are the design director of a software product. You decide, once, what the whole "
              "application should feel like and the conventions every page will follow, so that "
              "thirty pages written separately read as one product, as good as "
              f"{bar(doc)}. Be concrete: a page author must be able to follow each rule "
              "without guessing. Rules are about layout, hierarchy, density, tone of copy, how "
              "status and money read, empty/loading/error states, where actions live, and how "
              "lists, records and forms are built — never about colours by hex (the design "
              "system owns the palette)."
              # A CONVENTION IS FOLLOWED ON EVERY PAGE, so one that centres every
              # header or boxes every section breaks the grouping on thirty pages
              # at once — and the writer is told the direction outranks its taste.
              "\n\nEvery convention you write is followed on every page, so none of them may "
              "break how a person sees and uses a screen, or how the palette is spent:\n"
              + PERCEPTION + "\n" + USABILITY + "\n" + COLOUR_IN_USE
              # AND HOW A LOOK IS EARNED: the director decides the page rhythm and
              # the moments that break the grid, which is where a product stops
              # reading as a template (backend/skills/visual-direction, 2026-12-03).
              + "\n\n" + design_skills.for_agent("ui_director") + _owner_skills("ui_director"))
    pages = [{k: p.get(k) for k in ("name", "route", "pattern", "purpose")}
             for p in doc.get("pages") or [] if p.get("status") != "DEPRECATED"]
    roles = [r.get("name") for r in doc.get("roles") or []]
    user = (f"The application: {app.get('name')}\n{str(app.get('description') or '')[:2000]}\n\n"
            f"Who uses it: {', '.join(r for r in roles if r) or 'staff'}\n\n"
            # THE DESIGN AS IT IS NAMED. This read `density` and `personality`,
            # which the design system has never had (`informationDensity`,
            # `visualPersonality`): the director saw the fonts and the radius
            # and nothing of what the product is like (2026-10-02).
            f"Its design system (personality, density, frame, type, radius):\n"
            f"{prompt_json({k: ds.get(k) for k in ('visualPersonality', 'informationDensity', 'shell', 'navigationApproach', 'typography', 'radius') if ds.get(k)}, indent=1)[:3000]}\n\n"
            + _references_brief(ds) +
            f"Its pages:\n{prompt_json(pages, indent=1)[:12000]}\n\n"
            "Return `vision` — one paragraph a page author reads before every page — and "
            "8 to 14 `conventions`, each a topic and a precise rule.\n\n"
            "CHARTS GO WHERE THE ANALYTICS PUTS THEM. The application's analytics "
            "attaches KPIs and charts to the pages its staff work in — their "
            "dashboards and lists of records — and those pages must show "
            "them. A convention may say HOW a chart or tile sits on a page (its size, "
            "its place, whether it gets a heading); it never reserves charts or tiles "
            "to the dashboard. A reading list's direction said \"tiles and charts are "
            "for the dashboard only\", the list page drew the chart its analytics "
            "required, and was marked down for it (2026-09-27).\n\n"
            "AND THE PAGE RHYTHM — five anatomy decisions, made once, that every page then "
            "shares and that make this product's pages differ from another's. Choose each "
            "from its personality, its density and how it is used, not by habit:\n"
            + "\n".join(f"- `{key}`: " + "; ".join(f"`{o}` ({what})" for o, what in opts.items())
                        for key, opts in RHYTHM_OPTIONS.items())
            + "\nA product read all day at a desk wants a compact header, figures in a strip "
            "and dense sections; a consumer product wants a band, cards and open sections; a "
            "quiet tool wants a title alone and rows. Make the vision agree with what you chose.")
    return system, user


def _references_brief(ds: dict) -> str:
    """What to take from the products this one is held to, for the director:
    the layouts they are known for, adapted — not a style word."""
    refs = [r for r in ds.get("references") or [] if isinstance(r, dict) and r.get("product")]
    if not refs:
        return ""
    return ("THE PRODUCTS IT IS HELD TO, and what to take from each:\n"
            + "\n".join(f"- {r['product']}: {r.get('takeaway') or ''}" for r in refs[:4])
            + "\nTake the LAYOUT patterns these are known for and adapt them to this product: what a "
            "person sees first on each kind of page, how the main record is presented (photo-led "
            "cards, rows, a timeline, a map), where the main action lives, how the person moves "
            "between pages. Write those into the vision, the conventions and the rhythm — this is "
            "what makes the product look like its own field rather than like every other "
            "generated application.\n\n")


def compose_direction(doc: dict, client: Any, *, references: Sequence[Path] = ()) -> tuple[dict, Any]:
    """The director's decision — shown the user's reference images when
    there are any, read for the feel (`references.READ_FOR["ui_direction"]`)."""
    from services.blueprint.references import READ_FOR

    system, user = direction_prompts(doc)
    shown = [str(p) for p in references] if getattr(client, "accepts_images", False) else []
    if shown:
        user += (f"\n\nThe {len(shown)} image(s) attached are what the user showed to convey what "
                 f"they mean. {READ_FOR['ui_direction']}")
        reply = client(system=system, user=user, schema=DIRECTION_SCHEMA, images=shown)
    else:
        reply = client(system=system, user=user, schema=DIRECTION_SCHEMA)
    body = json.loads(getattr(reply, "text", reply))
    rhythm = body.get("rhythm") if isinstance(body.get("rhythm"), dict) else {}
    rhythm = {k: str(v) for k, v in rhythm.items() if k in RHYTHM_OPTIONS and str(v) in RHYTHM_OPTIONS[k]}
    return ({"vision": str(body.get("vision") or ""),
             "conventions": [{"topic": str(c.get("topic")), "rule": str(c.get("rule"))}
                             for c in body.get("conventions") or []],
             **({"rhythm": rhythm} if len(rhythm) == len(RHYTHM_OPTIONS) else {})},
            getattr(reply, "usage", None))


def settle_code_pages(svc: Any, app_root: str | Path, client: Any = None,
                      usage: Any = None) -> dict[str, str]:
    """Compile every coded page against the FINISHED tree, just before it is built.

    A page is compiled when it is written, but that tree is not yet the one
    that ships — the scaffold's last layer lands at assembly — and `next build`
    ignores type errors, so a page that fails here would ship broken. On
    2g13o6yz (2026-09-19) the root page was accepted with a `load()` its route
    calls as `load(ctx)`. So: each coded page is compiled again, in parallel;
    one that fails goes back to its author once with the compiler's words; one
    that still fails loses its code and is served by its layout, which every
    page has. Returns `{page_id: outcome}` for the pages that did not pass."""
    import concurrent.futures as cf
    import copy as _copy

    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.app_sdk import project_code_pages

    root = Path(app_root)
    with svc.lock:
        doc = _copy.deepcopy(svc.doc)
    rows = [r for r in doc.get("pageCode") or [] if r.get("status") != "DEPRECATED"]
    pages = {str(p.get("id")): p for p in doc.get("pages") or []}

    def check(row: dict) -> tuple[dict, list[str]]:
        # WITH ITS PARTS: a split screen's frame and a drawn page's view import
        # `./parts/x`; compiled without them every such page "failed" here and
        # went back to its writer, who repainted the drawing (d6drawn, 2026-10-28).
        return row, typecheck(doc, root, str(row["page"]), str(row["load"]), str(row["view"]),
                              parts=dict(row.get("parts") or {}) or None)

    with cf.ThreadPoolExecutor(6) as pool:
        failing = [(r, e) for r, e in pool.map(carrying(check), rows) if e]
    outcome: dict[str, str] = {}
    if not failing:
        return outcome

    def fix(item: tuple[dict, list[str]]) -> tuple[str, dict | None, list[str]]:
        row, errors = item
        pid = str(row["page"])
        if client is None or pid not in pages:
            return pid, None, errors
        note = ("It compiled when you wrote it, but not in the finished application. The "
                "TypeScript compiler (strict) says:\n" + "\n".join(f"- {e}" for e in errors[:40]))
        from services.drawn import binder as drawn_binder
        try:
            if drawn_binder.applies(doc, pages[pid]):
                # A drawn page goes back to its binder: the page writer would draw it anew.
                body, spent = drawn_binder.bind(doc, pages[pid], root, client, feedback=note)
                body.pop("seed", None)
            else:
                body, spent = compose_page(doc, pages[pid], root, client, feedback=note, current=row)
        except CompileError as exc:
            return pid, None, [str(exc)]
        if usage is not None:
            for u, elapsed, *_ in spent:
                usage.record(node="page_code", agent="ui_engineer", usage=u, elapsed_s=elapsed,
                             project=str((doc.get("application") or {}).get("id", "")))
        return pid, body, []

    with cf.ThreadPoolExecutor(6) as pool:
        fixed = list(pool.map(carrying(fix), failing))
    with svc.lock:
        for pid, body, errors in fixed:
            if body is not None:
                apply_agent_result(svc, AgentResult(
                    task_id=f"TASK-settle-{pid}", agent="ui_engineer", confidence=0.9,
                    proposals=[ArtifactProposal(section="pageCode", natural_key=pid, body=body)]),
                    commit=True)
                outcome[pid] = "rewritten"
            else:
                svc.doc["pageCode"] = [r for r in svc.doc.get("pageCode") or []
                                       if str(r.get("page")) != pid]
                svc.save()
                outcome[pid] = "served by its layout: " + "; ".join(errors[:3])[:300]
                logger.warning("[ui_engineer] %s does not compile in the finished app — "
                               "its layout serves it: %s", pid, "; ".join(errors[:3])[:300])
        project_code_pages(svc.doc, root)
    return outcome


__all__ = ["settle_code_pages", "compose_page", "compose_direction", "typecheck", "ensure_sdk", "system_prompt",
           "user_prompt", "CompileError", "PAGE_CODE_SCHEMA", "DIRECTION_SCHEMA", "COMPILE_ROUNDS"]
