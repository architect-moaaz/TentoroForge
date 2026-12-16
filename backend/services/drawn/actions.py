"""What each thing on a drawn screen does, decided for the whole design before any screen is built.

A design held as the specification says where a button goes only where the designer wired the prototype
(`designSources[].frames[].links`), and most files wire nothing: the Ditans candidate flow has five screens and
no link. The labeller (`drawn.params`) then sees one screen at a time and records only what that screen can prove,
so "Apply now", "Accept offer" and "Send request" were left out, no page asked for the process behind them, and the
journey the design draws was never planned.

This step reads every screen first:

1. CODE finds what a person can touch on each frame, by shape and position (`figma_pipeline.touchables`): buttons,
   text boxes, tick boxes under their heading, chips, links, rows of cards. No model.
2. ONE CALL, for the whole design, says what each does: goes to a frame, opens or closes a dialog, changes records,
   filters or searches a list, only shows something, waits for a later feature, or a question for the person.
3. CODE checks the answer: every thing answered once, every frame named exists.

The decisions are kept on the frames (`designSources[].frames[].actions`). The labeller reads them with the links,
the flow document (`drawn.flow`) tells the requirements, and a button with no process yet is recorded, so the page
asks for the workflow that does it.
"""
from __future__ import annotations

import copy
import json
from collections import Counter
import time
from typing import Any

#: How many times a refused answer is asked again, with the reasons.
ROUNDS = 3
KINDS = ("navigate", "open", "close", "run", "submit", "filter", "search", "later", "none", "ask")
#: A frame that holds at least this share of another frame's things draws that frame with something over it.
OVERLAY_SHARE = 0.7

SYSTEM = """You decide what each thing a person can touch on an application's drawn screens does.
You get the design's screens (frames) and, for each, a numbered list of things found on it by code: buttons, text
boxes, tick boxes under their heading, chips, links, icon buttons. "?" means the code is not sure it is touchable at
all. "each row" means it repeats on every row or card of a list: it acts on that row's record.
For EVERY number answer exactly one kind:
- navigate: it goes to another screen. "to": that frame's id.
- open: it opens a dialog or drawer drawn as another frame over this one. "to": that frame's id.
- close: it closes the dialog it is in (Cancel, ×).
- run: it creates or changes records. "does": what, in a few plain words; "entity": the record it acts on.
- submit: it sends what the screen's boxes and choices hold. "does", "entity".
- filter: it narrows a list. "entity", "field" and "value" (a field name you would give that record).
- search: typed words narrow a list. "entity" and "field" (the fields searched, comma-separated).
- none: it only shows something: a tag, a status, a count, a dot, a fact.
- later: it should do something the screens give no place for yet (no screen, nothing to keep). "does": what.
- ask: you cannot tell. "ask": the question for the person.
Never name a frame that is not listed. Prefer ask to a guess. Answer a text box with what it holds ("submit" with the
button that sends it, or "search"/"filter" when it narrows a list).
The side bar's entries are answered the same way: an entry that opens a screen the design draws is `navigate` with
`to` that frame (the entry of the screen you are on too: it goes to that screen); an entry for a screen the design
does not draw is `later`; a logo, a badge, a name is `none`. A group that only opens and closes its entries is `none`."""


def _frames(doc: dict) -> list[tuple[dict, dict]]:
    from services.drawn.convert import _spec_frames
    return _spec_frames(doc)


def scan(doc: dict, output_dir: Any) -> list[dict]:
    """Each screen's touchable things, read from its stored Figma document: ``[{ref, nodeId, name, items}]``.
    A screen with no stored document is left out (nothing to read)."""
    from services.figma import store
    from services.figma_pipeline.touchables import read_frame

    out = []
    asked_menu: set[tuple[str, str]] = set()
    for source, frame in _frames(doc):
        sid, nid = str(source.get("id") or ""), str(frame["nodeId"])
        screen = store.load_screen(sid, nid, output_dir)
        structure = (getattr(screen, "structure", None) or {}) if screen else {}
        document = structure.get("document") if isinstance(structure.get("document"), dict) else None
        if document is None:
            continue
        found = read_frame(document)
        # THE SIDE BAR'S ENTRIES ARE ASKED ABOUT TOO, ONCE. Every screen is drawn with the same side bar, so its
        # entries are read from the first screen that has them: asked on every screen they would be answered five
        # times over. They were left out altogether, and the Ditans menu was a picture: "My applications" went
        # nowhere (2026-12-08).
        # Once PER PRODUCT: a design of several draws a side bar for each, and two portals' "Messages" are two
        # entries (`menu_entries` reads them by portal).
        portal = str(frame.get("portal") or "")
        menu = [{**i, "menu": True} for i in found["items"]
                if i["region"] == "side bar" and i["kind"] == "menu item" and (i["label"], portal) not in asked_menu]
        asked_menu |= {(i["label"], portal) for i in menu}
        out.append({"ref": store.frame_ref(sid, nid), "source": sid, "nodeId": nid,
                    "name": str(frame.get("shows") or frame.get("name") or nid),
                    "items": [i for i in found["items"] if i["region"] == "page"], "menu": menu})
    return out


def overlays(screens: list[dict]) -> dict[str, str]:
    """``{frame: the frame it is drawn over}``: a dialog is usually drawn as its page with the dialog on top, so it
    holds most of that page's things. The larger frame is the one drawn over."""
    def keys(s: dict) -> set:
        return {(i["kind"], i["label"]) for i in s["items"]}
    out: dict[str, str] = {}
    for a in screens:
        ka = keys(a)
        best = None
        for b in screens:
            kb = keys(b)
            if a is b or not kb or len(ka) <= len(kb):
                continue
            share = len(ka & kb) / len(kb)
            if share >= OVERLAY_SHARE and (best is None or share > best[0]):
                best = (share, b["ref"])
        if best:
            out[a["ref"]] = best[1]
    return out


def numbered(screens: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """The things to ask about, numbered once across the design. A thing that repeats (each row) is asked once; a
    frame drawn over another is asked only about what is its own."""
    over = overlays(screens)
    by_ref = {s["ref"]: s for s in screens}
    items: list[dict] = []
    for s in screens:
        under = {(i["kind"], i["label"]) for i in by_ref[over[s["ref"]]]["items"]} if s["ref"] in over else set()
        seen = set()
        for it in s["items"]:
            key = (it["kind"], it["label"], it.get("in_list", ""))
            if (it["kind"], it["label"]) in under or key in seen:
                continue
            seen.add(key)
            items.append({"n": len(items) + 1, "ref": s["ref"], **it})
    # The side bar's entries follow the screens' things, numbered on from them. They are not part of what a dialog
    # shares with its page (`overlays` reads only the page's own things).
    for s in screens:
        for it in s.get("menu") or []:
            items.append({"n": len(items) + 1, "ref": s["ref"], **it})
    return items, over


def user_prompt(screens: list[dict], items: list[dict], over: dict[str, str], *, brief: str = "",
                feedback: str = "") -> str:
    names = {s["ref"]: s["name"] for s in screens}
    lines = ["SCREENS (frame id: name)"]
    for s in screens:
        lines.append(f"- {s['ref']}: {s['name']}" + (f" (drawn over {over[s['ref']]}: "
                                                      f"{names[over[s['ref']]]}, a dialog)" if s["ref"] in over else ""))
    if brief:
        lines += ["", "WHAT THE PERSON SAID ABOUT THE APP", brief]
    for s in screens:
        mine = [i for i in items if i["ref"] == s["ref"] and not i.get("menu")]
        if not mine:
            continue
        lines += ["", f"ON {s['ref']} {s['name']}" + (" (only what the dialog adds)" if s["ref"] in over else "")]
        for i in mine:
            extra = (f" under \"{i['group']}\"" if i.get("group") else "") + (" (each row)" if i.get("in_list") else "")
            lines.append(f"{i['n']}. {i['kind']} \"{i['label']}\"{extra}{'' if i['sure'] else ' ?'}")
    menu = [i for i in items if i.get("menu")]
    if menu:
        lines += ["", "THE SIDE BAR, drawn in every screen (its entries, asked once; each is a place to go or something "
                      "else the application does: a logo, a plan badge, Help, Collapse)"]
        for i in menu:
            lines.append(f"{i['n']}. {i['kind']} \"{i['label']}\"")
    if feedback:
        lines += ["", "Your previous answer was refused. Fix every one of these and keep what was right:", feedback]
    return "\n".join(lines)


def schema(screens: list[dict], items: list[dict]) -> dict:
    refs = sorted({s["ref"] for s in screens})
    return {"type": "object", "additionalProperties": False, "required": ["answers"],
            "properties": {"answers": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["n", "kind"],
                "properties": {
                    "n": {"type": "integer", "minimum": 1, "maximum": max(len(items), 1)},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "to": {"type": "string", "enum": refs},
                    "entity": {"type": "string"}, "field": {"type": "string"}, "value": {"type": "string"},
                    "does": {"type": "string"}, "ask": {"type": "string"}}}}}}


def check(answers: list[dict], items: list[dict], screens: list[dict]) -> list[str]:
    """What is wrong with an answer, in words the model can act on. Empty: it holds."""
    problems: list[str] = []
    refs = {s["ref"] for s in screens}
    asked = {i["n"] for i in items}
    got = [a.get("n") for a in answers if isinstance(a, dict)]
    for n in sorted(asked - set(got)):
        problems.append(f"{n}: not answered")
    for n in sorted(n for n, k in Counter(got).items() if k > 1):
        problems.append(f"{n}: answered more than once")
    for a in answers:
        if not isinstance(a, dict):
            continue
        n, kind = a.get("n"), a.get("kind")
        if n not in asked:
            problems.append(f"{n}: there is no such number")
            continue
        if kind not in KINDS:
            problems.append(f"{n}: {kind!r} is not a kind")
        if kind in ("navigate", "open") and a.get("to") not in refs:
            problems.append(f"{n}: {kind} needs `to`, one of the frame ids listed")
        if kind in ("filter", "search") and not (a.get("entity") and a.get("field")):
            problems.append(f"{n}: {kind} needs `entity` and `field`")
        if kind in ("run", "submit", "later") and not a.get("does"):
            problems.append(f"{n}: {kind} needs `does`, in plain words")
        if kind == "ask" and not a.get("ask"):
            problems.append(f"{n}: ask needs the question in `ask`")
    return problems


def decide(client: Any, doc: dict, output_dir: Any, *, brief: str = "", usage: list | None = None
           ) -> tuple[dict[str, list[dict]], list[str]]:
    """``({frame ref: its actions}, problems left)``: one call for the whole design, asked again with the reasons
    when refused. ``({}, [])`` when nothing on the design can be touched."""
    screens = scan(doc, output_dir)
    items, over = numbered(screens)
    if not items:
        return {}, []
    feedback, answers, problems = "", [], []
    for _ in range(ROUNDS):
        t0 = time.monotonic()
        reply = client(system=SYSTEM, user=user_prompt(screens, items, over, brief=brief, feedback=feedback),
                       schema=schema(screens, items))
        if usage is not None and getattr(reply, "usage", None) is not None:
            usage.append((reply.usage, time.monotonic() - t0))
        try:
            answers = list(json.loads(getattr(reply, "text", reply)).get("answers") or [])
        except (json.JSONDecodeError, AttributeError) as exc:
            feedback = f"Your reply was not the JSON object asked for ({exc})."
            continue
        problems = check(answers, items, screens)
        if not problems:
            break
        feedback = "\n".join(f"- {p}" for p in problems[:60])
    return actions_by_frame(answers, items, over, screens), problems


def actions_by_frame(answers: list[dict], items: list[dict], over: dict[str, str], screens: list[dict]
                     ) -> dict[str, list[dict]]:
    """The answers as each frame's `actions`. A frame drawn over another keeps that frame's decisions too, so the
    dialog's screen knows what its page's buttons do. Only what was answered and holds is kept."""
    by_n = {i["n"]: i for i in items}
    node_of = {s["ref"]: s["nodeId"] for s in screens}
    out: dict[str, list[dict]] = {s["ref"]: [] for s in screens}
    for a in answers:
        if not isinstance(a, dict) or a.get("n") not in by_n or a.get("kind") not in KINDS:
            continue
        it = by_n[a["n"]]
        act: dict[str, Any] = {"label": it["label"], "nodeId": it["node"], "kind": a["kind"]}
        if a.get("to") in node_of:
            act["to"] = node_of[a["to"]]
        if it.get("in_list"):
            act["each"] = True
        if it.get("group"):
            act["group"] = it["group"]
        if it.get("menu"):
            act["menu"] = True
        for k in ("entity", "field", "value", "does", "ask"):
            if a.get(k):
                act[k] = str(a[k])
        out[it["ref"]].append(act)
    for ref, under in over.items():
        # the side bar's decisions stay with the screen they were asked on: the shell reads them, no page does
        out[ref] = [a for a in out.get(under, []) if not a.get("menu")] + out.get(ref, [])
    return {ref: acts for ref, acts in out.items() if acts}


def with_actions(doc: dict, decided: dict[str, list[dict]]) -> list[dict]:
    """Each design source as it is, its frames carrying the decided actions: the rows this step proposes."""
    from services.figma import store

    rows = []
    for source in doc.get("designSources") or []:
        if str(source.get("treatAs") or "") != "specification":
            continue
        row = copy.deepcopy(source)
        changed = False
        for frame in row.get("frames") or []:
            ref = store.frame_ref(str(row.get("id") or ""), str(frame.get("nodeId") or ""))
            if ref in decided:
                frame["actions"] = decided[ref]
                # the side bar's entries are not this screen's links: the shell reads them (`menu_entries`)
                frame["links"] = links_with(frame.get("links") or [], [a for a in decided[ref] if not a.get("menu")],
                                            str(frame.get("nodeId") or ""))
                changed = True
        if changed:
            rows.append(row)
    return rows


def links_with(links: list[dict], actions: list[dict], own: str = "") -> list[dict]:
    """The frame's links, with what was decided to open or lead from it added as the prototype would have said it.

    THE PAGE PLANNER READS THE PROTOTYPE. A frame another opens as an `overlay` is part of THAT frame's page
    (`page_planner.PLACING_FRAMES`, `openedFrom`); with no link drawn, the Ditans "Discuss terms" dialog had
    nothing to say it belonged to the Offer page, and was placed by hand (2026-12-07). A decided `open` is an
    overlay link, a decided `navigate` a navigation; a link the designer drew is kept as drawn, never twice."""
    out = [dict(link) for link in links if isinstance(link, dict)]
    seen = {(str(link.get("to")), str(link.get("kind"))) for link in out}
    for a in actions:
        kind = {"open": "overlay", "navigate": "navigate"}.get(str(a.get("kind")))
        to = str(a.get("to") or "")
        # A dialog's frame also carries the page drawn under it, and with it "Discuss terms" opening this very
        # frame: a frame never links to itself.
        if kind and to and to != own and (to, kind) not in seen:
            out.append({"to": to, "kind": kind, **({"via": str(a["label"])} if a.get("label") else {})})
            seen.add((to, kind))
    return out


def menu_entries(doc: dict, portal: str = "") -> list[dict]:
    """The side bar's decided entries, from whichever frame they were asked on: ``[{label, kind, to, does}]``.
    ``to`` is the frame's node id. With ``portal``, only that portal's frames (a design of several products draws
    a side bar for each)."""
    out: list[dict] = []
    seen: set[str] = set()
    for source in doc.get("designSources") or []:
        for frame in source.get("frames") or []:
            if portal and str(frame.get("portal") or "") != portal:
                continue
            for a in frame.get("actions") or []:
                if isinstance(a, dict) and a.get("menu") and str(a.get("label") or "").lower() not in seen:
                    seen.add(str(a["label"]).lower())
                    out.append({k: a[k] for k in ("label", "kind", "to", "does") if a.get(k)})
    return out


def lines_for(frame: dict, names: dict[str, str], *, menu: bool = False) -> list[str]:
    """A frame's decided actions in plain words, for the labeller and the flow document. The side bar's entries
    (``menu``) are told to the shell's labeller only, never to a screen's."""
    out = []
    for a in (a for a in frame.get("actions") or [] if bool(a.get("menu")) == menu):
        kind, label = a.get("kind"), a.get("label", "")
        each = " (on each row: that row's record)" if a.get("each") else ""
        if kind == "navigate":
            out.append(f"“{label}”{each} goes to {names.get(a.get('to', ''), a.get('to', ''))} (frame {a.get('to')}).")
        elif kind == "open":
            out.append(f"“{label}” opens {names.get(a.get('to', ''), a.get('to', ''))} over this screen (frame {a.get('to')}).")
        elif kind == "close":
            out.append(f"“{label}” closes the dialog.")
        elif kind in ("run", "submit"):
            out.append(f"“{label}”{each} {a.get('does', '')}" + (f" ({a['entity']})" if a.get("entity") else "") + ".")
        elif kind == "filter":
            under = f" under {a['group']}" if a.get("group") else ""
            out.append(f"“{label}”{under} filters {a.get('entity')} by {a.get('field')} = {a.get('value', '')}.")
        elif kind == "search":
            out.append(f"“{label}” searches {a.get('entity')} by {a.get('field')}.")
        elif kind == "later":
            out.append(f"“{label}” — later: {a.get('does', '')}.")
        elif kind == "ask":
            out.append(f"“{label}” — open question: {a.get('ask', '')}")
    return out
