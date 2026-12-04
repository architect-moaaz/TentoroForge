"""This application's own component kit — written once, composed by every page.

Every page used to be designed alone, by a writer optimising for correctness,
so two pages of one product agreed only by luck and each re-decided what a
panel, a row or a status chip looks like. The one move that turned a real
application from plain to designed (Criterion CARES, measured 2026-11-04) was a
person inventing a shared kit: 34 exports in one file, imported by 14 of its 22
pages. The pipeline had no stage that did that, and no generated application had
a single shared component of its own — `src/components/` held the platform's
files and three scaffold parts nothing imported.

So a node between the direction and the pages writes the app's parts: its page
head, its panel, its list row, its status pill, its empty state — and the words
and numbers it formats, which matter as much. In that same measurement the
formatters were reached for as often as the components (`money` 8 pages,
`statusWord` 6, `dueWords` 5), because what makes a product feel made is every
screen saying "3 days overdue" in the same words and the same colour.

THE KIT MAY NAME COLOURS AND A PAGE MAY NOT. A page is held to the semantic
token classes, which is why a palette actually applies and contrast holds; held
to them alone, though, a writer can only produce a correctly recoloured version
of the same app. The kit is the exception, bounded the way a drawn page's is
(`ui_engineer._drawn_findings`): its colours are enumerated in advance, in
`componentKit.palette`, projected to `--kit-*` beside the design tokens. A part
writes `bg-[var(--kit-wash)]`, never a hex of its own, so the whole kit can be
read, contrast-checked and rethemed in one place.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from services.blueprint.design_theory import (
    COLOUR_IN_USE, COLOUR_THEORY, HUE_MEANINGS, PERCEPTION, USABILITY,
)
from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

#: Where the app's own parts live, beside the platform's components.
KIT_DIR = Path("src/components/app")
#: The import prefix a page uses for them.
KIT_IMPORT = "@/components/app"
#: Written from `componentKit.palette`; the parts import it for inline styles.
PALETTE_FILE = "palette.ts"
#: Found by their marker, so a hand-written part is never swept away — the same
#: bargain `app_sdk.CODE_PAGE_MARKER` makes for a generated route.
KIT_MARKER = "// forge:app-kit"

#: How many times the kit is handed back its own compiler errors.
COMPILE_ROUNDS = 3

#: Placeholder shapes `assembly.scaffold_tokens` hunts for across the whole app
#: `src/`. One of these in a kit file fails `refuse_unfilled_scaffold` and with
#: it the entire build, so the kit is refused them at the door instead.
_SCAFFOLD_TOKEN = re.compile(r"__[A-Z][A-Z_]+__|\{\{[a-z_]+\}\}")
_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_KIT_VAR = re.compile(r"--kit-([A-Za-z0-9_-]+)")
#: The kit is held to the page writer's rule for this too
#: (`ui_engineer.escaped_in_jsx_text`): JSX text is not a JavaScript string, so
#: `\u00b7` reaches the screen as six characters. Stay's lead card shipped
#: "Nov 1 – Nov 1 \u00b7 0 nights" (2026-11-04) because the rule held pages and
#: the kit was outside it.


def _owner_skills(agent: str) -> str:
    """Skills the owner turned on for this app, for `agent` ("" when none)."""
    from services import skills as owner_skills
    block = owner_skills.block_for(agent)
    return "\n\n" + block if block else ""


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", str(name)).replace("_", "-").replace(" ", "-").lower()


def palette_of(doc: dict) -> dict[str, str]:
    """`{name: #rrggbb}` — the kit's own, then what the pages asked for.

    A PAGE MAY ASK FOR A COLOUR IT HAS NO WORD FOR. It still never writes a
    hex — that is why a palette applies at all — but the kit is authored
    before any page exists, so a writer that needed one more tint had nowhere
    to put it and reached for `bg-muted` instead. `pageCode[].needsColours`
    is that seam: declared by the page, projected here as `--kit-<name>`
    beside the kit's own, and reached by token like everything else. The kit
    wins a clash, because it is the app-wide decision.
    """
    def real(raw: Any) -> dict[str, str]:
        return {str(k): str(v).strip() for k, v in (raw or {}).items()
                if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", str(v).strip())}

    asked: dict[str, str] = {}
    for row in (doc.get("pageCode") or []):
        if isinstance(row, dict):
            asked.update(real({c.get("name"): c.get("value")
                               for c in (row.get("needsColours") or [])
                               if isinstance(c, dict)}))
    return {**asked, **real((doc.get("componentKit") or {}).get("palette"))}


def palette_vars(doc: dict) -> list[str]:
    """`--kit-*` custom properties, for `tokens.css` beside the design tokens."""
    return [f"  --kit-{_kebab(k)}: {v};" for k, v in sorted(palette_of(doc).items())]


def parts_of(doc: dict) -> list[dict]:
    kit = doc.get("componentKit") or {}
    return [p for p in (kit.get("parts") or [])
            if isinstance(p, dict) and str(p.get("file") or "").strip() and p.get("code")]


def _filename(part: dict) -> str:
    """The part's file, as a bare name under the kit directory."""
    return Path(str(part.get("file"))).name


def exports_of(doc: dict) -> dict[str, list[str]]:
    """`{file stem: [exported names]}` — what the kit declares it exports,
    falling back to reading the code when it declares nothing."""
    out: dict[str, list[str]] = {}
    for part in parts_of(doc):
        if Path(_filename(part)).stem == Path(PALETTE_FILE).stem:
            continue  # the projector writes this one; the part is never on disk
        names = [str(n).strip() for n in (part.get("exports") or []) if str(n).strip()]
        if not names:
            names = re.findall(r"export\s+(?:async\s+)?(?:function|const|type)\s+(\w+)",
                               str(part.get("code")))
        if names:
            out[Path(_filename(part)).stem] = names
    return out


# --------------------------------------------------------------------------- #
# What the page writer is handed
# --------------------------------------------------------------------------- #

def kit_vocabulary(doc: dict) -> str:
    """The kit as import lines, in the shape `_kit_exports()` already uses for
    the shadcn parts — so the page writer reads one list, not two dialects."""
    by_file = exports_of(doc)
    if not by_file:
        return ""
    purpose = {Path(_filename(p)).stem: str(p.get("purpose") or "") for p in parts_of(doc)}
    lines = []
    for stem in sorted(by_file):
        note = purpose.get(stem) or ""
        lines.append(f'  import {{ {", ".join(by_file[stem])} }} from "{KIT_IMPORT}/{stem}";'
                     + (f"   // {note}" if note else ""))
    return "\n".join(lines)


#: The kit's declarations handed to every page, capped so a sprawling kit
#: cannot crowd out the page's own brief.
DECLARATIONS_CAP = 9000

_DECL_HEAD = re.compile(
    r"(?m)^[ \t]*(export[ \t]+)?(?:default[ \t]+)?(?:declare[ \t]+)?"
    r"(?:(async[ \t]+)?function[ \t]+(\w+)|(interface)[ \t]+(\w+)|(type)[ \t]+(\w+)|(const)[ \t]+(\w+))")
_OPEN, _CLOSE = "([{<", ")]}>"


def _skip_string(code: str, i: int) -> int:
    """The index just past the string literal or comment starting at `i`."""
    c = code[i]
    if code.startswith("//", i):
        j = code.find("\n", i)
        return len(code) if j < 0 else j
    if code.startswith("/*", i):
        j = code.find("*/", i + 2)
        return len(code) if j < 0 else j + 2
    j = i + 1
    while j < len(code) and code[j] != c:
        j += 2 if code[j] == "\\" else 1
    return j + 1


def _is_quote(code: str, i: int) -> bool:
    return code[i] in "'\"`" or code.startswith("//", i) or code.startswith("/*", i)


def _balanced_end(code: str, i: int) -> int:
    """`code[i]` opens a bracket; the index just past the one that closes it."""
    depth = 0
    while i < len(code):
        if _is_quote(code, i):
            i = _skip_string(code, i)
            continue
        c = code[i]
        if c == ">" and code[i - 1] == "=":      # `=>` is an arrow, not a bracket
            i += 1
            continue
        if c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(code)


def _signature(code: str, start: int) -> str:
    """A function's head, from `function` up to its body: name, generics,
    parameters and return type. A `{` belongs to the return type when it
    follows `:`, `|`, `&`, `,`, `<`, `(` or `=>`; the first that does not is
    the body. (Brace-matching alone finds the return type's brace first.)"""
    i = code.index("(", start)
    i = _balanced_end(code, i)
    depth, last = 0, ")"
    while i < len(code):
        if _is_quote(code, i):
            i = _skip_string(code, i)
            continue
        c = code[i]
        if c.isspace():
            i += 1
            continue
        if c == "{" and depth == 0 and not (last in ":|&,<(" or code[i - 2:i].strip() == "=>"
                                             or code[:i].rstrip().endswith("=>")):
            break
        if c in _OPEN and not (c == ">" and last == "="):
            depth += 1
        elif c in _CLOSE and not (c == ">" and last == "="):
            depth -= 1
        last = c
        i += 1
    return code[start:i].rstrip() + ";"


def _alias(code: str, start: int) -> str:
    """`type X = …` up to its `;`, or to the end of the line that does not go
    on into a `|` or `&`."""
    i = code.index("=", start) + 1
    while i < len(code):
        if _is_quote(code, i):
            i = _skip_string(code, i)
            continue
        c = code[i]
        if c in _OPEN and not (c == ">" and code[i - 1] == "="):
            i = _balanced_end(code, i)
            continue
        if c == ";":
            return code[start:i + 1]
        if c == "\n" and not code[i:].lstrip().startswith(("|", "&")):
            return code[start:i].rstrip() + ";"
        i += 1
    return code[start:].rstrip() + ";"


def declarations(code: str) -> str:
    """What a module offers, as a reader of it needs it and nothing else: each
    exported interface and type whole, each exported function as its signature
    with the body dropped, and the unexported types those signatures name.
    `const` exports are named with their annotation when they carry one."""
    exported, local = [], {}
    for m in _DECL_HEAD.finditer(code):
        start = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
        is_export = bool(m.group(1))
        try:
            if m.group(3):
                text = _signature(code, start)
            elif m.group(4):
                brace = code.index("{", m.end())
                text = code[start:_balanced_end(code, brace)]
            elif m.group(6):
                text = _alias(code, start)
            else:
                if not is_export:
                    continue
                line = code[start:code.find("\n", start) if "\n" in code[start:] else len(code)]
                head = line.split("=", 1)[0].rstrip()
                text = head + (";" if ":" in head else ": unknown;  // see its file")
        except ValueError:
            continue
        name = m.group(3) or m.group(5) or m.group(7) or m.group(9)
        if is_export:
            exported.append(text)
        else:
            local[name] = text
    named = " ".join(exported)
    needed = [t for n, t in local.items() if re.search(rf"\b{re.escape(n)}\b", named)]
    return "\n".join(needed + exported)


def kit_declarations(doc: dict) -> str:
    """Every part's shapes, file by file — so a page writer reads what
    `getDeadlineStatus` RETURNS instead of guessing from its name. Given only
    the names, Claimsdesk's queue page read `.tone` off a `DeadlineStatus`
    that has `label`, `urgent` and `overdue`, and spent five compile rounds
    being told so by a compiler it could not answer: the page writer cannot
    open the kit (2026-11-06)."""
    blocks = []
    for part in parts_of(doc):
        stem = Path(_filename(part)).stem
        if stem == Path(PALETTE_FILE).stem:
            continue
        body = declarations(str(part.get("code") or ""))
        if body:
            blocks.append(f'// "{KIT_IMPORT}/{stem}"\n{body}')
    text = "\n\n".join(blocks)
    if len(text) > DECLARATIONS_CAP:
        text = text[:DECLARATIONS_CAP].rsplit("\n// ", 1)[0] + "\n// … the rest are in their files"
    return text


# --------------------------------------------------------------------------- #
# On disk
# --------------------------------------------------------------------------- #

def _palette_module(doc: dict) -> str:
    """The one producer of `palette.ts`.

    BOTH FORMS, so a part never has a reason to write its own. `C` is the
    themeable form — `var(--kit-row)` — which is what belongs in a class, a
    style prop, an SVG fill or a gradient stop. `HEX` is the literal, for the
    few places that cannot take a custom property: a canvas, a chart option, a
    `<meta name="theme-color">`.
    """
    from services.blueprint.projection import role_css

    colours = palette_of(doc)
    # THE DESIGN'S ROLES TOO, beside the kit's own (which win a clash): a part
    # reaching for `C.primary` meant the app's primary, and `C` did not have it.
    roles = {k: v for k, v in role_css(doc).items() if k not in colours}
    stated = (doc.get("designSystem") or {}).get("colors") or {}
    varred = "".join(f'  {k}: "{v}",\n' for k, v in sorted(roles.items())) + "".join(
        f'  {k}: "var(--kit-{_kebab(k)})",\n' for k, v in sorted(colours.items()))
    hexed = "".join(f'  {k}: "{stated[k]}",\n' for k in sorted(roles)
                    if isinstance(stated.get(k), str) and stated[k].startswith("#")) + "".join(
        f'  {k}: "{v}",\n' for k, v in sorted(colours.items()))
    return (f"{KIT_MARKER}\n"
            "// This application's own colours, written from the Blueprint's\n"
            "// `componentKit.palette` and projected as `--kit-*` in tokens.css.\n"
            "// Edit the Blueprint, not this file.\n"
            f"export const C = {{\n{varred}}} as const;\n\n"
            f"export const HEX = {{\n{hexed}}} as const;\n\n"
            "export type KitColour = keyof typeof C;\n")


def project_component_kit(doc: dict, app_root: str | Path) -> list[str]:
    """Write the kit under `src/components/app/`. Idempotent.

    Called twice by design: by the node that writes the kit, because
    `ui_engineer.typecheck` resolves `@/components/app/*` against the real tree
    and a page importing a file that is not yet on disk cannot compile; and
    again from the frontend projection, so a rebuild and an undo put it back.
    """
    root = Path(app_root)
    parts = parts_of(doc)
    if not parts and not palette_of(doc):
        return []
    out = root / KIT_DIR
    out.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    def put(name: str, content: str) -> None:
        path = out / name
        if not (path.exists() and path.read_text(encoding="utf-8") == content):
            path.write_text(content, encoding="utf-8")
        written.append(name)

    put(PALETTE_FILE, _palette_module(doc))
    for part in parts:
        if Path(_filename(part)).stem == Path(PALETTE_FILE).stem:
            continue  # ours; `_shadowed_palette` asks the author to drop it
        code = str(part["code"])
        head = code if code.lstrip().startswith(KIT_MARKER) else f"{KIT_MARKER}\n{code}"
        put(_filename(part), head)

    # A part the kit no longer declares goes, so a renamed one does not linger
    # and a page cannot import yesterday's. Only ours — by the marker.
    for stale in out.glob("*.ts*"):
        if stale.name in written:
            continue
        try:
            if stale.read_text(encoding="utf-8").lstrip().startswith(KIT_MARKER):
                stale.unlink()
        except OSError:  # noqa: PERF203 — a file we cannot read is not ours to delete
            continue
    return [str(KIT_DIR / n) for n in written]


# --------------------------------------------------------------------------- #
# What the kit is held to
# --------------------------------------------------------------------------- #

def undeclared_colours(doc: dict, parts: list[dict]) -> list[str]:
    """Parts that name a `--kit-*` the palette does not declare.

    This costs the part, where the other findings do not, because the other
    findings still DRAW. A raw hex renders — it is only unthemeable. A var with
    no declaration and no fallback makes the whole property invalid at computed
    time, so the rule is dropped and the text keeps whatever it inherited: a
    label that should be red is simply not. The kit asked for
    `--kit-paid` and `--kit-wash` with neither in its own palette
    (Claimsdesk, 2026-11-04), and they were kept as style findings.
    """
    named = {_kebab(k) for k in palette_of(doc)}
    out = []
    for part in parts:
        name, code = _filename(part), str(part.get("code") or "")
        for used in sorted(set(_KIT_VAR.findall(code))):
            if used in named:
                continue
            # The property is written under the kebab of the declared name, so
            # `--kit-currentSubtle` against a declared `currentSubtle` resolves
            # to nothing just as surely as a name nobody declared. Say which.
            if _kebab(used) in named:
                out.append(f"{name}: uses `--kit-{used}`, but the property is written "
                           f"`--kit-{_kebab(used)}` — so this one resolves to nothing and "
                           "the rule is dropped.")
            else:
                out.append(f"{name}: uses `--kit-{used}`, which `palette` does not declare, so "
                           "it resolves to nothing and the rule is dropped. Declare it or use "
                           "one you did.")
    return out


#: Where one function's text ends and the next begins. A return-type
#: annotation carries its own braces (`): { label: string; tone: ... } {`), so
#: brace-matching from the signature finds the annotation, not the body —
#: split on the declarations instead and read each chunk whole.
_FN_HEAD = re.compile(r"(?:^|\n)\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)")


def _falls_through(code: str) -> list[str]:
    """Functions that switch over a union and never say `default`.

    TYPESCRIPT CALLS THIS TOTAL AND THE BROWSER DOES NOT. `stayStatusMeta`
    took a four-value union, returned an object from each arm and compiled
    clean; the rows carried `CheckedIn` where the kit had written `in_house`,
    the switch fell off the end, and `.tone` on undefined crashed every page
    with a status chip (Stay, 2026-11-04). A kit part is handed values from a
    database column, which is a string.
    """
    heads = list(_FN_HEAD.finditer(code))
    out = []
    for i, head in enumerate(heads):
        body = code[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(code)]
        if "switch" not in body or "return" not in body:
            continue
        if re.search(r"\bdefault\s*:", body):
            continue
        if len(re.findall(r"\bcase\s", body)) >= 2:
            out.append(head.group(1))
    return out


def _nodes_in_paragraphs(code: str) -> list[str]:
    """Props typed `ReactNode` that the part renders straight inside a `<p>`.
    Claimsdesk's `LeadCard` took `value: React.ReactNode` and drew it in a
    `<p className="text-display">`; the dashboard's picture passed two figures
    and the browser reported a <div> inside a <p> (2026-11-06)."""
    slots = set(re.findall(r"\b(\w+)\??\s*:\s*(?:React\.)?ReactNode\b", code)) - {"children"} | (
        {"children"} if re.search(r"\bchildren\??\s*:\s*(?:React\.)?ReactNode", code) else set())
    return sorted(n for n in slots if re.search(rf"<p\b[^>]*>\s*\{{\s*(?:props\.)?{n}\s*\}}", code))


def findings(doc: dict, parts: list[dict]) -> list[str]:
    """What the compiler cannot see and the kit's own bargain forbids."""
    from services.blueprint.ui_engineer import escaped_in_jsx_text, foreign_money
    out: list[str] = []
    for part in parts:
        name, code = _filename(part), str(part.get("code") or "")
        for token in sorted(set(_SCAFFOLD_TOKEN.findall(code))):
            out.append(f"{name}: carries `{token}`, which the build reads as an unfilled "
                       "scaffold placeholder and refuses — write the real text.")
        if Path(name).stem == Path(PALETTE_FILE).stem:
            out.append(f"{name}: `{PALETTE_FILE}` is written from `palette` and is not yours "
                       "to author — drop this part. It already exports `C` (the themeable "
                       "`var(--kit-*)` form) and `HEX` (the literal).")
        for hexed in sorted(set(_HEX.findall(code))):
            out.append(f"{name}: names the colour `{hexed}`. The kit's colours live in "
                       "`palette`, and reach the code as `var(--kit-<name>)` in a class or "
                       "`C.<name>` from ./palette — so the whole kit can be rethemed at once.")
        if escaped_in_jsx_text(code):
            out.append(f"{name}: a `\\uXXXX` escape in JSX text or an attribute string is shown "
                       "literally — write the character itself (— · ₹), or {\"\\u2014\"} in braces.")
        for fn in _falls_through(code):
            out.append(f"{name}: `{fn}` switches over a status and has no `default`, so a "
                       "value the union did not predict returns undefined and the first "
                       "property read off it takes the page down. The data is a string, not "
                       "your union — end it with a `default` that returns something drawable.")
        for slot in _nodes_in_paragraphs(code):
            out.append(f"{name}: puts `{slot}` — typed as any React content — inside a `<p>`. A page "
                       "that passes a layout there (two figures side by side, a row of chips) nests a "
                       "<div> in a <p>, which the browser rejects as a hydration error on every page "
                       "that does it. Hold a ReactNode in a <div> (or a <span> only if the prop is "
                       "typed as text).")
        for money in foreign_money(code):
            out.append(f"{name}: writes the currency `{money}` itself. Money is shown in the record's "
                       "own currency or the application's: take it as an argument and fall back to "
                       "`CURRENCY` from \"@/lib/money\".")
        # HOW A PART MOVES is how every page that uses it moves, and no page can change it.
        from services.blueprint.motion_rules import motion_faults
        out += [f"{name}: {fault}" for fault in motion_faults(code)]
        if "@/sdk/server" in code or re.search(r"\bfetch\(", code):
            out.append(f"{name}: reads data. A kit part is given what to draw; the page loads it.")
        if re.search(r'^\s*"use client"|^\s*\'use client\'', code) is None \
                and re.search(r"\buse(State|Effect|Router|Memo|Callback)\b", code):
            out.append(f'{name}: uses a hook, so its first line must be "use client".')
    return out


def typecheck(app_root: str | Path, timeout: float = 180.0) -> list[str]:
    """Compile the kit where it lives, against the app's own tsconfig.

    The page check filters out every error outside the page's own three files —
    rightly, since the scaffold carries some — which means a type error inside a
    kit part would be dropped there and surface only at `next build`, after the
    pages that import it had already been written against it.
    """
    root = Path(app_root)
    if not (root / KIT_DIR).is_dir():
        return []
    tsc_path = shutil.which("tsc", path=str(root / "node_modules" / ".bin"))
    if not tsc_path:
        raise RuntimeError(f"no TypeScript compiler under {root} — install has not run")
    check = root / ".forge-check" / f"kit-{os.getpid()}-{threading.get_ident()}"
    check.parent.mkdir(parents=True, exist_ok=True)
    if check.exists():
        shutil.rmtree(check, ignore_errors=True)
    check.mkdir(parents=True)
    try:
        (check / "tsconfig.json").write_text(json.dumps({
            "extends": "../../tsconfig.json",
            "compilerOptions": {"incremental": False, "noEmit": True},
            "include": [f"../../{KIT_DIR.as_posix()}/**/*.ts",
                        f"../../{KIT_DIR.as_posix()}/**/*.tsx",
                        "../../next-env.d.ts", "../../src/types/**/*.d.ts"],
        }), encoding="utf-8")
        proc = subprocess.run([tsc_path, "-p", str(check / "tsconfig.json"), "--pretty", "false"],
                              cwd=str(root), capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout)
    finally:
        shutil.rmtree(check, ignore_errors=True)
    # Only the kit's own files; the scaffold's modules are built with type
    # errors ignored and carry some, and the kit is not where they are fixed.
    marker = KIT_DIR.as_posix() + "/"
    errors: list[str] = []
    ours = False
    for line in (proc.stdout + proc.stderr).splitlines():
        where = line.split("(", 1)[0]
        if marker in where:
            errors.append(line[line.index(marker) + len(marker):])
            ours = True
        elif ours and line.startswith(" "):
            errors[-1] += " " + line.strip()
        else:
            ours = False
    return errors


# --------------------------------------------------------------------------- #
# Writing it
# --------------------------------------------------------------------------- #

#: THE PALETTE IS A LIST HERE AND A MAP IN THE BLUEPRINT. A structured reply
#: may not carry a free-form object: `{"additionalProperties": {"type":
#: "string"}}` is refused outright — "For 'object' type, 'additionalProperties:
#: object' is not supported" — and the node 400'd twice and wrote nothing
#: (Claimsdesk, 2026-11-04). Named entries instead, folded back into the map the
#: contract holds.
KIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["palette", "parts"],
    "properties": {
        "rationale": {"type": "string"},
        "palette": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["name", "value"],
                "properties": {"name": {"type": "string"},
                               "value": {"type": "string"}},
            },
        },
        "parts": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["file", "purpose", "exports", "code"],
                "properties": {
                    "file": {"type": "string"},
                    "purpose": {"type": "string"},
                    "exports": {"type": "array", "items": {"type": "string"}},
                    "code": {"type": "string"},
                },
            },
        },
    },
}

#: The parts a real designed application actually reached for, with how many of
#: its 14 kit-using pages imported each (Criterion CARES, measured 2026-11-04).
#: Named so the kit covers what pages need rather than what is easy to write —
#: the gaps are where that application's pages gave up and inlined their own
#: markup. Not a list to copy: this product's own set, in its own language.
_PARTS_SEEN = (
    ("the page frame — the ground, the gutter, the rhythm of space down a page", 12),
    ("the page head — eyebrow, title, subtitle and the one action", 11),
    ("the primary action, and the quiet one beside it", 11),
    ("a section panel — the container most of a page is made of", 10),
    ("the empty state, in this product's voice", 9),
    ("the status chip, with one tone per state of the thing", 9),
    ("a list row — the shape a record takes in a list", 4),
    ("the figure tile — one number and what it means", 5),
    ("a section heading smaller than a page title", 5),
    ("the search and filter bar", 5),
)


def _states(doc: dict) -> str:
    """Every enumerated field, as `Record.field: A | B | C`.

    THE KIT IS GIVEN THE RECORD NAMES AND NOTHING ELSE, so a status chip's
    vocabulary was a guess — and a guess that typechecks, because the kit
    declares its own union and the page is the one that has to pass a real
    value into it. The compiler said `Type '"Cancelled"' is not assignable to
    type 'BookingStatus'. Did you mean '"cancelled"'?` three times; the page
    writer, which cannot edit the kit, cast the error away and the page
    crashed at runtime (Stay, 2026-11-04).
    """
    lines = []
    for entity in ((doc.get("data") or {}).get("entities") or [])[:14]:
        for field in (entity.get("fields") or []):
            values = [str(v) for v in (field.get("enumValues") or field.get("options") or []) if v]
            if values:
                lines.append(f"- {entity.get('name')}.{field.get('name')}: "
                             + " | ".join(f"`{v}`" for v in values[:12]))
    return "\n".join(lines[:24])


def _sign_in_ask(doc: dict) -> str:
    """The sign-in, which every person sees first — asked of the kit only when
    the application has one. The platform's form used to be the same 40px
    inputs and flat button in every app, and its brand side a flat two-stop
    gradient; the hand-designed CARES sign-in is neither (2026-11-06)."""
    if not any(str(p.get("pattern") or "") == "auth" for p in doc.get("pages") or []):
        return ""
    return (
        "AND THE SIGN-IN, WHICH EVERY PERSON SEES FIRST. The platform's `SignInForm` and "
        "`SignUpForm` run the session and decide where each person lands; how they LOOK is "
        "yours. Export `authLook` — `import type { AuthLook } from \"@/sdk/client\"`, then "
        "`export const authLook: AuthLook = { field, label, input, button, secondary, note }` — "
        "each a complete class string, because each one replaces the default whole: a generous "
        "input (tall, this product's control corner, a hairline edge, a visible focus ring in the "
        "brand's colour), a label set as this product sets labels, a confident full-width action "
        "with this product's depth and hover, a quiet secondary way in, a quiet note. And "
        "`BrandSurface` — the brand side of the sign-in and a landing hero, taking `children` and "
        "`className`: depth from the palette's own colours (the gradient, a soft radial glow, "
        "thin geometric lines at low opacity), never a picture you were not given. It paints the "
        "ground and NEVER decides the width of what it holds: no max-width, no narrow centred "
        "column around `children` — the page sets the measure. Stay's wrapped its children in "
        "`max-w-sm`, and every sign-in built on it stacked its headline six lines high where "
        "no page could widen it.\n\n")


def kit_prompts(doc: dict) -> tuple[str, str]:
    """What the kit engineer is told. Deliberately not a template to fill: it is
    given the product, its register and its rhythm, and asked to design."""
    from services.blueprint import skills as design_skills
    from services.blueprint.projection import currency_of
    from services.blueprint.ui_engineer import RHYTHM_OPTIONS, _kit_exports, bar, derive_rhythm

    app = doc.get("application") or {}
    ds = doc.get("designSystem") or {}
    comp = doc.get("composition") or {}
    rhythm = derive_rhythm(doc)

    system = (
        "You are the design engineer of a software product. Before any page is written you "
        "build the product's OWN set of parts — the page head, the panel, the row, the chip, "
        "the empty state — and the small functions that put its words and numbers on screen. "
        "Every page is then composed from them.\n\n"
        "This is the difference between a product and a template. Thirty pages each inventing "
        "their own panel agree with each other by accident; thirty pages built from one panel "
        "are one product. Make something as considered as "
        f"{bar(doc)} — and specific to THIS product: the parts a claims desk needs are not the "
        "parts a hotel's guest app needs, and they should not look alike.\n\n"
        "YOU MAY NAME THIS PRODUCT'S COLOURS AND A PAGE MAY NOT. A page is held to the "
        "semantic token classes so the palette always applies; held to them alone it can only "
        "produce a tasteful default. You get the tints, washes and inks in between — but they "
        "are declared once, in `palette`, and reached as `var(--kit-<name>)` inside a class or "
        "`C.<name>` from `./palette`. A `#hex` written anywhere in a part is refused.\n\n"
        "THE DESIGN SYSTEM DECIDED A FEW THINGS. YOU DECIDE THE REST, AND THE REST IS MOST OF "
        "IT. Honour what it owns, because those carry the register across the whole app: the "
        "type roles (`text-display/h1/h2/h3/body/caption`, and `text-label`/`text-micro` for "
        "the band below caption where a dense part spends most of its type — a column header, "
        "an eyebrow, a chip, a timestamp, a unit; `text-label` carries the design's positive "
        "tracking, so it is the one to pair with `uppercase`), the depth ramp (`shadow-sm` to "
        "`shadow-xl`), the corners (`rounded-card` a panel, `rounded-control` a button or "
        "input, `rounded-pill` a chip — cut differently on purpose) and the colour roles, "
        "which now include `text-faint` (a third ink, under muted-foreground: timestamps, "
        "units, counts), `text-brand` (the brand's hue at ink darkness) and `border-hairline` "
        "(the line INSIDE a part, where `border` is the edge of it). Everything else "
        "about a surface is an unmade decision and it is yours — reaching for the nearest stock "
        "utility is not a neutral choice, it is the choice that makes every product look alike.\n\n"
        "SPACE IS THE CLEAREST CASE, AND THE ONE MOST OFTEN DEFAULTED. `p-3`, `p-4`, `gap-2` "
        "are Tailwind's ladder, not this product's: a kit built from them is spaced like every "
        "other application on the web, whatever its palette. This design states its own — "
        "`p-card` (what a card holds its contents at), `gap-section` (what separates two "
        "sections), `p-row` (a compact row's padding) — and where those do not say it, write "
        "the exact value the part wants (`px-[18px]`, `gap-[6px]`). Pick the few numbers this "
        "product is built on, deliberately, and use them everywhere.\n\n"
        "For each part, decide and be able to say why:\n"
        "- its inner padding, and whether the top differs from the bottom;\n"
        "- the rhythm of space between the things inside it, and what that spacing says about "
        "which of them belong together;\n"
        "- its ground — the design's surface, or a wash of your own from `palette`;\n"
        "- its edge: a hairline all round, one weighted edge, a rule under the heading only, "
        "or nothing at all and space doing the work;\n"
        "- how a label reads against its value — size, weight, case, tracking, colour — and the "
        "same answer in every part that has one;\n"
        "- what it looks like when it is interactive: hover, focus, the row that is selected.\n\n"
        "Then look at the parts together. One corner family, one padding rhythm, one way a "
        "label is set, one way an edge is drawn — repeated across every part, that IS the "
        "product's look. A part that is only stock utility classes has made none of these "
        "decisions and will not agree with the ones that did.\n\n"
        "None of this means more ornament. A dense console earns its character from exact "
        "values — a tighter inner padding, a crisper edge, a smaller and wider-tracked label — "
        "as surely as a spacious one earns it from air and depth. Spend the decisions where "
        "this product's register wants them.\n\n"
        # EVERY PAGE INHERITS THE KIT'S SPACING AND CANNOT CHANGE IT. A `Panel`
        # that pads its heading as far from its body as from the next panel
        # breaks proximity on every page that uses it, and the page writer —
        # who was the only one told about grouping — cannot edit the kit
        # (2026-11-06). Same for colour: the kit is the one place a raw value
        # may be named, so it is the one place the harmony can quietly break.
        "HOW A PERSON SEES WHAT YOUR PARTS DRAW. Every page is built from them and none can "
        "change them, so a part that gets these wrong gets them wrong on every page:\n"
        + PERCEPTION + "\n" + USABILITY + "\n\n"
        "AND THE COLOURS YOU NAME CONTINUE THE DESIGN SYSTEM'S, they do not start a second "
        "scheme. It chose a harmony and the feeling it should give, by the theory below; "
        "every wash, ink and state tone in your `palette` is a tint, shade or tone of a hue "
        "already in it, or a status colour that reads as its state, and you can say where "
        "each sits on the wheel from the primary.\n"
        + COLOUR_THEORY + " " + HUE_MEANINGS + "\n" + COLOUR_IN_USE + "\n\n"
        # HOW THE PARTS FEEL AND WHETHER THEY HOLD, decided here once: every
        # page inherits the kit's press, focus and motion, and its formatters'
        # answer to a missing value (backend/skills, read by the pages too).
        + design_skills.for_agent("kit_engineer") + _owner_skills("kit_engineer")
    )

    look = {k: ds.get(k) for k in ("register", "visualPersonality", "informationDensity",
                                   "colors", "typography", "radius", "elevation", "motion",
                                   "shell", "references") if ds.get(k)}
    entities = [e.get("name") for e in ((doc.get("data") or {}).get("entities") or [])][:14]
    states = _states(doc)
    patterns = sorted({str(p.get("pattern")) for p in doc.get("pages") or []
                       if p.get("pattern") and p.get("status") != "DEPRECATED"})

    user = (
        f"The product: {app.get('name')}\n{str(app.get('description') or '')[:1500]}\n\n"
        f"Its design:\n{prompt_json(look, indent=1)[:3500]}\n\n"
        f"Its direction:\n{str(comp.get('vision') or '')[:1500]}\n\n"
        "THE RHYTHM YOUR PARTS MUST IMPLEMENT — decided for the whole app; the pages are "
        "told to build to it, and from now on your parts are how they do:\n"
        + "\n".join(f"- {k}: `{rhythm[k]}` — {RHYTHM_OPTIONS[k][rhythm[k]]}" for k in RHYTHM_OPTIONS)
        + f"\n\nIts records: {', '.join(str(e) for e in entities if e) or 'none yet'}\n"
        f"Its kinds of page: {', '.join(patterns) or 'unknown'}\n"
        + (f"\nTHE STATES A RECORD CAN BE IN — THESE EXACT STRINGS, and your formatters and "
           f"chips must take them as they are. Given only the record NAMES, a kit invented "
           f"`upcoming | in_house | departed` for a field whose values are "
           f"`Upcoming | CheckedIn | CheckedOut`, and every page that drew a status chip "
           f"crashed on an undefined tone (Stay, 2026-11-04). You cannot spell these; they "
           f"are the data's:\n{states}\n" if states else "")
        + "\n"
        "WRITE THE PARTS THIS PRODUCT NEEDS. A real designed application's pages reached for "
        "these, and the count is how many of its fourteen kit-using pages imported each:\n"
        + "\n".join(f"- {what} ({n} pages)" for what, n in _PARTS_SEEN)
        + "\nThat is what pages ask for, not a list to copy — name and shape yours for this "
        "product, add what it needs and leave out what it does not. Each line names a JOB, "
        "not a shape: two products' panels hold the same kind of thing and should not look "
        "the same. Decide what each one is, in this product's language, before you write it.\n\n"
        + _sign_in_ask(doc)
        + "AND THE WORDS AND NUMBERS, which matter as much. In that same application the "
        "formatters were imported as often as the components, because what makes a product "
        "feel made is every screen saying the same thing the same way: its money, its dates "
        "and relative times, its reference numbers, the plain-English word for each status "
        "and the tone that status is drawn in, how long is left and whether that is urgent. "
        "Write the ones THIS product's records need, from the records above.\n\n"
        "HOW TO WRITE THEM\n"
        "- Before the first file, settle the decisions the whole kit shares — the padding "
        "rhythm, how an edge is drawn, how a small label is set — and then hold every part to "
        "them. They are what make eleven files read as one hand.\n"
        "- One file per part, named for it: `Panel.tsx`, `PageHead.tsx`, `format.ts`.\n"
        "- NOTHING THAT IS PAINTED READS THE CLOCK OR THE VIEWER'S ZONE WHILE IT RENDERS. A page is "
        "drawn once on the server and again in the browser, and each has its own `Date.now()` and "
        "its own time zone: a formatter that says \"25 min ago\" on the server and \"24 min ago\" in "
        "the browser, or \"09:05\" against \"14:35\", makes React throw a hydration error on every "
        "list that shows a time. Show a moment as a date and time in ONE fixed zone (the product's "
        "own) with no \"now\" in it; a countdown or a live clock is a client part that starts its "
        "timer in an effect and draws a placeholder (\"—\") until then, never "
        "`useState(() => Date.now())`.\n"
        "- Plain React and Tailwind. A part is given what to draw as props; it never loads "
        "data, imports `@/sdk/server` or calls `fetch`.\n"
        "- You may import: react, next/link, lucide-react, clsx, tailwind-merge, motion/react, "
        f"`{KIT_IMPORT}/palette`, `CURRENCY` from \"@/lib/money\", another of your own parts, "
        f"and the shadcn kit:\n{_kit_exports()}\n"
        f"- MONEY IS IN {currency_of(doc)}, this application's currency, and it is not yours to choose: "
        "a money formatter takes the amount and an optional currency (a record may carry its own) "
        "and falls back to `CURRENCY` from \"@/lib/money\" — never a code or a sign written in. A "
        "formatter that says £ where the app is kept in dollars puts two currencies on one screen.\n"
        f"- `{PALETTE_FILE}` is written for you from `palette` — do not author it. It exports "
        "`C` — the design's own colour roles (`C.primary`, `C.surface`, `C.inkFaint`, "
        "`C.gradientStart`, `C.danger`…) and your `palette` beside them (`C.wash` === "
        "`var(--kit-wash)`), each as the CSS that draws it — and `HEX` (the literal, for "
        "a canvas or a chart option) and a `KitColour` type.\n"
        "- A part that uses a hook starts with \"use client\".\n"
        "- Real <button>/<a>, labels, `aria-label` on an icon-only control, visible focus.\n"
        "- Mobile first: nothing overflows at 375px.\n"
        "- Every exported name listed in `exports`, so the page writer can be handed them.\n\n"
        "Return `palette` — the colours this product needs that its roles do not already give "
        "it, each `{name, value}` with value a `#rrggbb`. The washes a section sits on, the "
        "ink a small label is set in, the tone of each state a record can be in: the in-between "
        "colours a considered product has and a default one does not. Then `parts`, and a "
        "`rationale` that names the decisions every part shares — the padding rhythm, the edge, "
        "how a label is set — so the next person can hold a new part to them."
    )
    return system, user


def _palette_map(palette: Any) -> dict[str, str]:
    """The reply's named entries as the `{name: hex}` the contract holds. A map
    is accepted too, so a hand-written body or a future schema still lands."""
    if isinstance(palette, dict):
        return {str(k): str(v) for k, v in palette.items()}
    return {str(e["name"]): str(e.get("value") or "")
            for e in (palette or []) if isinstance(e, dict) and e.get("name")}


def compose_kit(doc: dict, client: Any, app_root: str | Path,
                usage: Any = None, rounds: int = COMPILE_ROUNDS) -> tuple[dict, Any]:
    """Write the kit, then hold it to the compiler and its own rules.

    Returns the `componentKit` body. The files are left on disk: the pages
    written next import them, and `typecheck` can only check code where it
    lives.
    """
    # THE CURRENCY THE KIT IS TOLD IS THE ONE ON DISK. The scaffold's placeholder
    # says USD until the frontend projection runs, after every page; a formatter
    # compiled against it is right at runtime, but write the real one first.
    from services.blueprint.projection import project_money
    try:
        project_money(doc, app_root)
    except OSError:
        logger.warning("[kit] could not write src/lib/money.ts before the kit", exc_info=True)
    system, user = kit_prompts(doc)
    note, body, last = "", {}, None
    for round_ in range(1, max(1, rounds) + 1):
        reply = client(system=system, user=user + note, schema=KIT_SCHEMA)
        last = getattr(reply, "usage", None) or last
        try:
            raw = json.loads(getattr(reply, "text", reply))
        except json.JSONDecodeError:
            # CUT OFF MID-ANSWER: the budget went on reasoning and a dozen
            # files did not fit in what was left. The node's own retry already
            # knows the cure — write first, think less — and losing a whole
            # attempt to it costs half of them (Stay, 2026-11-04). Ask again
            # here, the same way, and only give up if that is cut off too.
            from services.blueprint.executors import after_no_answer
            lowered = after_no_answer(client, "Truncated")
            if lowered is client:
                raise
            logger.warning("[component_kit] round %d was cut off mid-answer; "
                           "asking again with less reasoning and more room", round_)
            reply = lowered(system=system, user=user + note, schema=KIT_SCHEMA)
            last = getattr(reply, "usage", None) or last
            raw = json.loads(getattr(reply, "text", reply))
        body = {
            "rationale": str(raw.get("rationale") or ""),
            "palette": _palette_map(raw.get("palette")),
            "parts": [{"file": Path(str(p.get("file"))).name,
                       "purpose": str(p.get("purpose") or ""),
                       "exports": [str(n) for n in (p.get("exports") or [])],
                       "code": str(p.get("code") or "")}
                      for p in (raw.get("parts") or []) if p.get("file") and p.get("code")],
        }
        if not body["parts"]:
            return body, last

        probe = {**doc, "componentKit": body}
        style = findings(probe, body["parts"])
        unrenderable = undeclared_colours(probe, body["parts"])
        project_component_kit(probe, app_root)
        broke: list[str] = []
        try:
            broke = typecheck(app_root)
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:  # noqa: BLE001
            logger.warning("[component_kit] not compiled: %s", exc)
        broke += unrenderable
        errors = style + broke
        if not errors:
            return body, last
        if round_ >= rounds:
            if broke:
                body = _without_the_broken(doc, body, broke, app_root)
            if style and body["parts"]:
                # A style finding never costs a part: an unthemed chip is worth
                # more than no chip, and the page it is on still compiles.
                logger.warning("[component_kit] kept with %d style finding(s): %s",
                               len(style), "; ".join(style[:4]))
            return body, last
        note = ("\n\nThe TypeScript compiler (strict) and the kit's rules refused it:\n"
                + "\n".join(f"- {e}" for e in errors[:40])
                + "\nReturn the whole kit again, fixed.")
    return body, last


def _without_the_broken(doc: dict, body: dict, errors: list[str],
                        app_root: str | Path) -> dict:
    """Drop the parts the compiler named, and the whole kit if that is not enough.

    A KIT THAT DOES NOT COMPILE TAKES THE PAGES WITH IT. Every page imports it,
    and `ui_engineer.settle_code_pages` deletes a page's code after it fails to
    compile twice — so one bad part, shipped, would empty the application. Six
    good parts are worth more than seven with a casualty, and no kit at all is
    survivable: the pages are then written in the token classes, exactly as they
    were before this node existed.
    """
    named = {_filename(p) for p in body["parts"]}
    blamed = {head for e in errors
              for head in (re.split(r"[(:]", e, maxsplit=1)[0].strip(),)
              if head in named}
    if not blamed:
        # The compiler is unhappy with something we cannot attribute to a part;
        # we cannot cut precisely, so we do not ship a kit at all.
        blamed = named
    kept = {**body, "parts": [p for p in body["parts"] if _filename(p) not in blamed]}
    logger.warning("[component_kit] dropped %d part(s) that did not compile: %s\n%s",
                   len(blamed), ", ".join(sorted(blamed)),
                   "\n".join(f"    {e}" for e in errors[:20]))
    project_component_kit({**doc, "componentKit": kept}, app_root)
    if kept["parts"]:
        try:
            if still := typecheck(app_root):
                # Cutting one part can break another that imported it.
                logger.warning("[component_kit] the rest still does not compile (%s); "
                               "shipping no kit", still[0][:160])
                kept = {**kept, "parts": []}
                project_component_kit({**doc, "componentKit": kept}, app_root)
        except (RuntimeError, subprocess.SubprocessError, OSError):  # noqa: BLE001
            pass
    return kept
