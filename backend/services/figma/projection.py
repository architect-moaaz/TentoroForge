"""The design system a Figma file already states (PRD §47, §40, §53, §116).

§47 is not asking for a judgement. A file's published variables *are* its
colour system, type scale, spacing and radii — the author already decided
them, and §47 says the extraction "becomes the starting Application Design
System". Renaming ``color/brand/primary`` to ``colors["brand/primary"]`` is a
projection, not a design decision.

So this is a service, not an agent (§116). A model asked to "extract the design
system" from a token list will paraphrase it — round a hex value, rename a
scale step, drop the one token it did not recognise — and every one of those
is a silent divergence from the file the user is holding us to.

On §46 and the UI registry
--------------------------
§46 maps Figma components into the application's UI registry, and this does not
write one. ``uiRegistry`` was removed from the pipeline deliberately: it named
components that were never code, and a page composed against invented component
names is composed against nothing. The Figma Intelligence Agent's §30
capability reflects that — it may write ``requirements`` and ``designSystem``,
not ``uiRegistry`` — so writing one here would be refused anyway.

The component list is not lost. It stays in the stored design reference, which
is where a registry backed by real components would read it from.

Why it runs *after* the design system agent
-------------------------------------------
``designSystem`` is a singleton section, so ``upsert`` shallow-merges and the
last writer of a key wins. §40 ranks a user-provided Figma design above the
platform's own design system, and §53 says explicit user designs have priority
over generic AI recommendations. Running this after the ``design_system`` node
makes that precedence a property of the merge order rather than an instruction
a model is asked to honour.

The agent's contribution is not lost — it owns the keys Figma has nothing to
say about (accessibility rules, responsive rules, interaction conventions,
information density), and those survive the merge untouched.
"""
from __future__ import annotations

import json
from typing import Any

from services.figma.reference import DesignReference


def _stringify(value: Any) -> str:
    """Token values as strings, because that is what the contract declares.

    Figma variables hold numbers, aliases and composite objects. ``16`` must
    not become ``"16.0"`` and a composite must stay readable, so integers keep
    their integer form and structures are rendered as compact JSON rather than
    Python ``repr``.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _tokens(bucket: dict[str, Any]) -> dict[str, str]:
    return {str(k): _stringify(v) for k, v in (bucket or {}).items()}


def design_system_from(ref: DesignReference) -> dict[str, Any]:
    """§47 — the Figma-stated half of ``designSystem``.

    Only keys the file actually speaks to are returned. An empty ``colors``
    written over an agent's considered palette would be a regression disguised
    as an extraction, so absent buckets are omitted rather than emptied.
    """
    out: dict[str, Any] = {"derivedFromFigma": True}
    for key, bucket in (
        ("colors", ref.tokens.colors),
        ("typography", ref.tokens.typography),
        ("spacing", ref.tokens.spacing),
        ("radius", ref.tokens.radius),
        ("elevation", ref.tokens.elevation),
    ):
        projected = _tokens(bucket)
        if projected:
            out[key] = projected

    # WHEN THE FILE PUBLISHES NOTHING, THE FRAMES STILL SAY IT. Most files
    # publish no variables, and the extraction records exactly that: "tokens
    # must be derived from the frames themselves". Nothing derived them, so
    # `designSystem` stayed the agent's generic palette — teal on grey — and
    # the sign-in page, painted from those tokens, looked like a different
    # product from the cream-and-gold frames next to it. `palette.from_screens`
    # counts the fills, text colours and faces the frames actually use; a
    # published variable still wins over a counted one, bucket by bucket.
    if "colors" not in out or "typography" not in out:
        from services.figma import palette as _palette

        derived = _palette.from_screens(ref.screens)
        if derived.get("colors") and "colors" not in out:
            out["colors"] = dict(derived["colors"])
        if derived.get("typography") and "typography" not in out:
            out["typography"] = dict(derived["typography"])
        if derived.get("evidence") and len(out) > 1:
            out["paletteEvidence"] = dict(derived["evidence"])

    # …AND THE CORNERS, THE SPACING AND THE BODY TEXT. A page held to the
    # drawing was written against the scaffold's radius and the Tailwind
    # scale, because nothing said what the frames use (`styles.scales`). A
    # published variable still wins, bucket by bucket.
    from services.figma import styles as _styles

    # THE PRIMARY IS WHAT ACTIONS ARE PAINTED IN, when the frames' buttons
    # agree on one (`styles.action_colours`) and the file published no colours.
    # The frames are read once for every count below; only when the file published no colours.
    documents = _styles._documents(ref.screens) if "colors" in out and not ref.tokens.colors else []
    actions = _styles.action_colours(documents) if documents else None
    if "colors" in out and not ref.tokens.colors:
        if actions and actions.most_common(1)[0][1] >= _styles.MIN_USES:
            primary = actions.most_common(1)[0][0]
            colors = dict(out["colors"])
            if colors.get("primary") != primary:
                if colors.get("accent") == primary or not colors.get("accent"):
                    colors["accent"] = colors.get("primary") or primary
                colors["primary"] = primary
                out["colors"] = colors
                # Evidence is a count (the contract's type): pressable elements filled with it.
                out.setdefault("paletteEvidence", {})["primary"] = actions[primary]
    # THE BRAND GRADIENT AND THE HAIRLINE, AS DRAWN. The design agent is asked for both, and with
    # neither in the drawing's facts it invented them (Ditans: a hairline #eef2f4 the design never
    # uses). Published colours still win: only when the file published none.
    if "colors" in out and not ref.tokens.colors:
        colors = dict(out["colors"])
        # AN ACCENT NO BUTTON IS PAINTED IN IS NOT THE ACCENT. Its job is "the one thing to act on";
        # Ditans' coral was a badge and a few words, never a button, while every call to action is
        # blue — and the agent was told to paint "Apply now" coral. Only when the buttons were found.
        pressed = actions
        if pressed and colors.get("accent") and colors.get("accent") not in pressed \
                and sum(pressed.values()) >= _styles.MIN_USES:
            colors["accent"] = colors.get("primary") or pressed.most_common(1)[0][0]
        gradient = _styles.action_gradient(documents)
        if gradient:
            colors.setdefault("gradientStart", gradient[0])
            colors.setdefault("gradientEnd", gradient[1])
        # THE STATUSES AS DRAWN: what the chips are painted in (Ditans: a green "EV2 Verified", an
        # amber "Needs DOH licence"). The agent chose its own beside them.
        for role, colour in _styles.status_colours(documents).items():
            colors.setdefault(role, colour)
        hairline = _styles.divider_colour(documents)
        if hairline:
            colors.setdefault("hairline", hairline)
        out["colors"] = colors
    drawn = _styles.drawn_system(ref.screens)
    for key in ("radius", "spacing"):
        if drawn.get(key) and key not in out:
            out[key] = dict(drawn[key])
    if drawn.get("typography"):
        out["typography"] = {**drawn["typography"], **(out.get("typography") or {})}
    return out


def apply_design_reference(svc: Any) -> dict[str, Any]:
    """Project every connected design onto the Blueprint. Idempotent.

    Returns what it wrote, for the run report. Writes nothing and reports
    nothing when no design is connected, which is the whole of this node's
    behaviour for a prompt-only application.
    """
    from services.figma import store

    sources = svc.doc.get("designSources") or []
    if not sources:
        return {}

    written: dict[str, Any] = {}
    for source in sources:
        source_id = str(source.get("id") or "")
        ref = store.load(source_id, svc.output_dir)
        if ref is None:
            # §93 — a Blueprint restored without its payload names a source
            # whose design is gone. Recording it beats pretending the file had
            # no design system.
            svc.doc.setdefault("designSources", [])
            _note_gap(source, f"stored extraction for {source_id} is missing")
            continue

        design_system = design_system_from(ref)
        if len(design_system) > 1:  # more than derivedFromFigma alone
            current = svc.doc.get("designSystem") or {}
            if str(source.get("treatAs") or "") == "specification":
                # A DESIGN BUILT AS DRAWN: the drawing's values win key by key, and what the agent
                # added that the drawing does not state (status colours, a title's weight, a card's
                # corner) stays. Replacing whole groups dropped Ditans' danger, success and warning
                # colours and every page's title style (2026-12-11). Only for a drawn design; any
                # other source is laid over as before.
                design_system = {k: ({**current[k], **v} if isinstance(v, dict) and isinstance(current.get(k), dict)
                                     else v) for k, v in design_system.items()}
            svc.doc["designSystem"] = {**current, **design_system}
            written["designSystem"] = sorted(
                k for k in design_system if k != "derivedFromFigma"
            )

    svc.save()
    return written


def _note_gap(source: dict, message: str) -> None:
    gaps = source.setdefault("gaps", [])
    if message not in gaps:
        gaps.append(message)
