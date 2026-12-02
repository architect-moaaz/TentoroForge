"""Every page is designed as a picture before it is written.

The page writer used to design and engineer in one pass, under the compiler,
and the one look that judged the result came afterwards — and was spent on
what broke. Claimsdesk's supervisor dashboard shipped at 3/10 after a single
look (v8, 2026-11-06). Drawn FIRST as a picture — a static view.tsx with
example content, in this application's own classes and parts, no data reads,
nothing to compile — it climbed 4 → 5 → 6 → 7 in four rounds of about 100
seconds each, every one spent on the design. The page then written to that
picture (`ui_engineer.mock_block`, judged beside it) scored 7/10 under the
same reviewer that gave the shipped page 3.

So: before `page_code` writes a page from scratch with no designer's drawing,
`draw` designs it — revising while the reviewer's score climbs — and the
best picture becomes the page's `exact` reference. A picture is kept under
`.forge/pictures/<page>/` with the hash of everything it was drawn from, so
a rebuild that changes nothing about the page draws nothing.

What a picture never does is cost a page: anything that fails here leaves the
page to be written as before.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

#: Rounds a picture may take while it is still climbing (`page_look.worth_another_look`).
#: The prototype was still climbing at its fourth (4, 5, 6, 7).
PICTURE_ROUNDS = 5
#: Rounds in a row a picture may fail to beat its best before it stops. One
#: was the rule, and it stopped pictures that would have climbed: a reviewer's
#: score is not perfectly repeatable, and a round that tries something and
#: loses a point is often the one before the gain (the prototype went 4, 5, 6,
#: 7). Each round after a setback starts again from the BEST picture, never the
#: one that just got worse (2026-12-03).
PICTURE_PATIENCE = 2

#: A picture has no data to read.
EMPTY_LOAD = "export async function load() { return {}; }\n"

PICTURE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["rationale", "view"],
    "properties": {"rationale": {"type": "string"}, "view": {"type": "string"}},
}

ASK = (
    "DESIGN THIS SCREEN AS A PICTURE FIRST. Before the real page is written, draw what it "
    "should look like: one `view.tsx` that renders the finished screen with EXAMPLE CONTENT "
    "written into it — realistic names, figures, dates and statuses for this product, "
    "consistent with each other (the same fact is the same number everywhere and appears ONCE), "
    "with enough of them that lists and charts look like a working day, not an empty demo. No "
    "`load`, no SDK reads, no workflows: buttons are drawn, not wired. Charts may be the "
    "library's `Chart`/`WidgetView` given literal rows, or your own SVG.\n"
    "Write it in THIS application's own classes, type ramp, corners, depth and parts "
    "(`@/components/app/*`): every rule above about how a page LOOKS applies in full — the "
    "palette's roles and nothing outside them (a status is drawn in the design's success, "
    "warning and destructive tones, never a hue of your own), the accent once, money in the "
    "application's currency, a wide table scrolling inside its card on a phone. Every rule "
    "about data and wiring does not apply yet.\n"
    "The real page will be built to this picture, beside it, so draw the best version of this "
    "screen you can: the composition, the hierarchy, the one thing that is largest, the "
    "grouping, the quiet parts. Reply with `view` (the whole file, starting \"use client\") and "
    "a `rationale` naming the layout decisions.\n"
    "A sign-in or sign-up page places the real `<SignInForm />` or `<SignUpForm />` from "
    "\"@/sdk/client\" — the form is the platform's and works in the picture — styled through "
    "its `look`, with the brief's `signIn` words, layout and trust marks around it.\n\n")


def wanted(page: dict, *, reference: dict | None, brief: str, current: Any, critic: Any) -> bool:
    """Is this page drawn as a picture first? A page written from scratch,
    with no designer's drawing to follow, by a build that can look. A page
    being changed keeps its own look. A sign-in page is drawn too: it was left
    out as "the kit's form", which is how the first screen anyone sees stayed
    the plainest in every app (2026-11-06)."""
    return (reference is None and not (brief or "").strip() and current is None
            and critic is not None and getattr(critic, "accepts_images", False))


def _home(output_dir: str | Path, page: dict) -> Path:
    return Path(output_dir) / ".forge" / "pictures" / str(page.get("id"))


def drawn_from(doc: dict, page: dict) -> str:
    """The hash of everything a picture is drawn from: the page's brief and the
    whole system prompt, which carries the design, the direction, the rhythm
    and the kit. Any of them changing is a different picture."""
    from services.blueprint.ui_engineer import _page_brief, system_prompt

    h = hashlib.sha1()
    h.update(system_prompt(doc).encode("utf-8"))
    h.update(json.dumps(_page_brief(doc, page), sort_keys=True, default=str).encode("utf-8"))
    return h.hexdigest()[:16]


def reference_of(home: Path, picture: dict) -> dict:
    """The picture as the page writer's `exact` reference (`mock_block`)."""
    size = picture.get("size") or [1280, 900]
    return {"exact": True, "format": "forge-mock", "html": picture["view"],
            "images": [str(home / "desktop.png")], "size": size,
            "frame": f"{picture.get('page') or 'the page'} — the picture", "score": picture.get("score")}


def _kept(home: Path, key: str) -> dict | None:
    try:
        picture = json.loads((home / "picture.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if picture.get("drawnFrom") != key or not (home / "desktop.png").exists():
        return None
    return picture


def _picture_findings(doc: dict, page: dict, view: str) -> list[str]:
    """The rules a picture is held to before it is looked at: how it LOOKS
    (colour, currency, faces, ids, the accent), not how it is wired."""
    from services.blueprint.ui_engineer import _design_findings, _static_findings

    looks = [f for f in _static_findings("", view)
             if "hex colour" in f or "currency" in f or "escape" in f or "use client" in f]
    return looks + _design_findings(doc, page, view)


def draw(doc: dict, page: dict, output_dir: str | Path, writer: Any, critic: Any, *,
         rounds: int = PICTURE_ROUNDS, on_look: Any = None) -> tuple[dict | None, list]:
    """Design the page as a picture; return it as an `exact` reference, or None.

    Returns `(reference, spent)` with one `(usage, elapsed, agent)` per model
    call, in the shape `compose_page` reports. Never raises."""
    from services.blueprint import page_look
    from services.blueprint.ui_engineer import _page_brief, _use_client_first, system_prompt

    spent: list = []
    home = _home(output_dir, page)
    try:
        key = drawn_from(doc, page)
        kept = _kept(home, key)
        if kept is not None:
            logger.info("[page_picture] %s: kept picture (%s/10), nothing it was drawn from changed",
                        page.get("id"), kept.get("score"))
            return reference_of(home, kept), spent
        app_root = Path(output_dir) / "app"
        system = system_prompt(doc)
        ask = ASK + ("The page's contract — what the screen must show and do:\n```json\n"
                     + prompt_json(_page_brief(doc, page), indent=1) + "\n```\n")
        best: tuple[int, str, Path] | None = None
        best_verdict: dict | None = None
        note, view = "", ""
        stalls = 0
        for attempt in range(1, max(1, rounds) + 1):
            user = ask + (f"\n\nYour previous picture:\n```tsx\n{view}\n```\n{note}" if note else "")
            t0 = time.monotonic()
            reply = writer(system=system, user=user, schema=PICTURE_SCHEMA)
            spent.append((getattr(reply, "usage", None), time.monotonic() - t0, "ui_engineer"))
            view = _use_client_first(str(json.loads(getattr(reply, "text", reply)).get("view") or ""))
            verdict, cost = page_look.look_at(doc, page, app_root, EMPTY_LOAD, view, critic,
                                              attempt=attempt, under=home)
            if cost and cost[0] is not None:
                spent.append((cost[0], cost[1], "page_reviewer"))
            if on_look is not None:
                try:
                    on_look(verdict)
                except Exception:  # noqa: BLE001 — narration never fails a picture
                    pass
            score = verdict.get("score")
            logger.info("[page_picture] %s picture %d: %s/10 %s", page.get("id"), attempt,
                        score, verdict.get("verdict"))
            climbing = page_look.worth_another_look(verdict, None if best is None else best[0])
            if isinstance(score, (int, float)) and not verdict.get("broken") and (best is None or score > best[0]):
                best = (int(score), view, home / f"look-{attempt}" / "desktop.png")
                best_verdict = verdict
            if verdict.get("verdict") == "pass" or (isinstance(score, (int, float)) and score >= page_look.GOOD_ENOUGH):
                break
            stalls = 0 if climbing else stalls + 1
            if stalls >= PICTURE_PATIENCE:
                break
            setback = not climbing and best is not None and best_verdict is not None and best[1] != view
            if setback:
                # BACK TO THE BEST, and told why: the last try scored lower.
                view, verdict = best[1], best_verdict
            ruled = _picture_findings(doc, page, view)
            note = (("Your last try scored lower than this one, which is your best so far. Start again "
                     "from this one and take a different route to the issues below.\n" if setback else "")
                    + "The reviewer's verdict on it — fix every issue, keep what works:\n"
                    + page_look.look_brief(verdict)
                    + ("\n\nAnd the rules it breaks:\n" + "\n".join(f"- {f}" for f in ruled) if ruled else ""))
        if best is None:
            logger.info("[page_picture] %s: no picture worth building to; written without one", page.get("id"))
            return None, spent
        from PIL import Image

        home.mkdir(parents=True, exist_ok=True)
        (home / "desktop.png").write_bytes(best[2].read_bytes())
        with Image.open(home / "desktop.png") as im:
            size = list(im.size)
        picture = {"page": page.get("name"), "view": best[1], "score": best[0],
                   "size": size, "drawnFrom": key}
        (home / "picture.json").write_text(json.dumps(picture, indent=1), "utf-8")
        logger.info("[page_picture] %s: building to its picture (%s/10)", page.get("id"), best[0])
        return reference_of(home, picture), spent
    except page_look.LookUnavailable as exc:
        logger.info("[page_picture] %s: cannot look here (%s); written without a picture", page.get("id"), exc)
    except Exception:  # noqa: BLE001 — a picture is a help, never a gate
        logger.warning("[page_picture] %s: picture failed; written without one", page.get("id"), exc_info=True)
    return None, spent
