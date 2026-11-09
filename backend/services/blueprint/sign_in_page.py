"""What the sign-in page is told: the design's own decisions for it, and the
true things it may say about the product.

The sign-in page had two producers. The template (`app/login/page.tsx`) read
the design system's choices — its layout (`shell.auth`), its words
(`authCopy`), the owner's logo — and the page writer, which writes its own
`/login` like any page, replaced it and was told none of them. Claimsdesk's
design wrote "Every claim has a clock on it." and chose `top-anchored`; the
page shipped "Claimsdesk" over a paragraph the writer made up, in a split
(2026-11-06). Now the writer is handed them as the page's direction.

And a sign-in page earns trust by saying what is true about where the person
is going — the hand-designed CARES page carries "property scoped · 7-year
audit trail · Mews connected". `trust_facts` reads only what the Blueprint
states and the platform does: nothing proposed, nothing invented.
"""
from __future__ import annotations

from typing import Any

#: What each `shell.auth` arrangement is, in the design system's own words.
AUTH_LAYOUTS: dict[str, str] = {
    "split-editorial": "a brand panel on the left carrying the headline, the form on the right",
    "split-reversed": "the form on the left, the brand panel on the right",
    "side-panel": "a narrower brand panel beside a wide form side",
    "centered-minimal": "the form alone, centred on the ground, for a stark tool",
    "brand-wash": "the form over the brand gradient, the headline above it, for a consumer product",
    "top-anchored": "a compact header band with the product and its headline, the form beneath it, for a dense back-office",
}

RULE = (
    "THIS IS THE DESIGN'S SIGN-IN, NOT YOURS TO REINVENT. `layout` is the arrangement the "
    "design system chose; `words` are what it wrote: `headline` and `subhead` speak for the "
    "product on its brand side, `title` and `sub` sit over the form. Use them as written. "
    "`trust` lists the only things this page may claim about the product, each true of it; "
    "show them quietly (a row of small marks under the headline, or a line under the form), "
    "or leave them out — never add one that is not listed. `mark` is the owner's logo when "
    "there is one: draw it, never the name typed in its place.")


def trust_facts(doc: dict) -> list[str]:
    """Short true statements about the product, from what the Blueprint states
    and the platform does with it. An integration only PROPOSED is not one."""
    sec = doc.get("security") or {}
    out: list[str] = []
    audit = sec.get("audit") or {}
    if str(audit.get("level") or "none").lower() not in ("", "none"):
        out.append("Every change on the record")
    sso = [s for s in ((sec.get("signIn") or {}).get("sso") or []) if isinstance(s, dict) and s.get("name")]
    if sso:
        out.append(f"Single sign-on with {sso[0]['name']}")
    if any(f.get("sensitive") for e in (doc.get("data") or {}).get("entities") or []
           for f in e.get("fields") or [] if isinstance(f, dict)):
        out.append("Sensitive details encrypted")
    if any(isinstance(r, dict) and r.get("kind") == "scope" for r in sec.get("ownershipRules") or []):
        out.append("Each person sees only what is theirs")
    elif len([r for r in doc.get("roles") or [] if isinstance(r, dict)]) > 1:
        out.append("Access by role")
    live = [i.get("name") for i in doc.get("integrations") or []
            if isinstance(i, dict) and str(i.get("status") or "").lower() in ("connected", "live", "active")]
    if live:
        out.append(f"Connected to {live[0]}")
    return out[:4]


def direction(doc: dict) -> dict[str, Any]:
    """The `signIn` part of a sign-in page's brief."""
    from services.blueprint.projection import brand_mark, derive_shell

    app = str((doc.get("application") or {}).get("name") or "the app")
    layout = derive_shell(doc).get("auth") or "split-editorial"
    stated = (doc.get("designSystem") or {}).get("authCopy") or {}
    words = {k: " ".join(str(stated.get(k)).replace("{app}", app).split())
             for k in ("headline", "subhead", "title", "sub") if str(stated.get(k) or "").strip()}
    mark = brand_mark(doc)
    return {"rule": RULE, "layout": {"name": layout, "is": AUTH_LAYOUTS.get(layout, "")},
            **({"words": words} if words else {}),
            "trust": trust_facts(doc),
            **({"mark": {"src": mark["logoSrc"], "alt": mark.get("logoAlt")}} if mark.get("logoSrc") else {})}
