"""What a build will cost, said before it starts (missing-features list, 2026-12-23).

A build's cost follows its size: most of it is the screens, records and processes the agents write, and the
screens are the count a person sees at the product-model review. So past builds are read as COST PER SCREEN —
each application's build spend (`spending.build_costs`) over the screens its Blueprint has — and this build's
screens are multiplied by it. The organisation's own builds are used when it has three or more, else the
platform's; with fewer than three anywhere, the platform's flat typical build (`spending.estimate_build_usd`)
is said instead, and called that.

The range is the middle half of past builds (25th to 75th percentile per screen), so a person sees how far a
build can stray, not one number that sounds exact. The same figure is what the spend gate checks the balance
against before the build starts (`routers/blueprint_generate._spend_gate`), so what is shown and what is refused
agree.
"""
from __future__ import annotations

import os
import statistics
from pathlib import Path
from typing import Any, Iterable, Mapping

from services import spending

#: Builds an organisation needs before its own cost per screen is used, and the platform before it is used at all.
ENOUGH = 3
DAYS = 90

_screens_cache: dict[str, tuple[float, int]] = {}


def screens_of(doc: Mapping[str, Any]) -> int:
    from services.smith.gates import model_view
    return int(model_view(doc)["counts"].get("pages") or 0)


def screens_to_build(doc: Mapping[str, Any], modules: list[str] | None) -> int:
    """The screens a build makes: all of them, or the picked modules' and the foundation's (sign-in and shared
    screens are built with any module), as the review counts them."""
    from services.smith.gates import model_view
    view = model_view(doc)
    if not modules:
        return int(view["counts"].get("pages") or 0)
    want = set(modules)
    picked = sum(len(m.get("pages") or []) for m in view["modules"] if m.get("id") in want)
    f = view["foundation"]
    return picked + len(f.get("auth") or []) + len(f.get("pages") or [])


def _past_screens(output_dir: str | Path) -> int:
    """A past application's screens, read once per change of its Blueprint file."""
    from services.blueprint.service import BlueprintService
    path = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return 0
    hit = _screens_cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        n = screens_of(BlueprintService.load(output_dir=str(output_dir)).doc)
    except Exception:  # noqa: BLE001 — an unreadable old Blueprint is one build fewer, never a failure
        n = 0
    _screens_cache[str(path)] = (mtime, n)
    return n


def per_screen(rows: Iterable[Mapping[str, Any]], dirs: Mapping[str, str | Path], *, org: str = "") -> dict[str, Any]:
    """Cost per screen of past builds: {"basis": "organisation"|"platform"|"typical", "builds": n, "low", "mid",
    "high"} (per screen; None for "typical")."""
    ratios: dict[str, list[float]] = {"organisation": [], "platform": []}
    for app, (usd, app_org) in spending.build_costs(rows, days=DAYS).items():
        d = dirs.get(app)
        n = _past_screens(d) if d else 0
        if n <= 0 or usd <= 0:
            continue
        ratios["platform"].append(usd / n)
        if org and app_org == str(org):
            ratios["organisation"].append(usd / n)
    for basis in ("organisation", "platform"):
        xs = sorted(ratios[basis])
        if len(xs) >= ENOUGH:
            q = statistics.quantiles(xs, n=4, method="inclusive")
            return {"basis": basis, "builds": len(xs), "low": q[0], "mid": statistics.median(xs), "high": q[2]}
    return {"basis": "typical", "builds": len(ratios["platform"]), "low": None, "mid": None, "high": None}


def estimate(rows: list[Mapping[str, Any]], dirs: Mapping[str, str | Path], *, screens: int, org: str = "") -> dict[str, Any]:
    """This build's cost: {"usd", "low", "high", "screens", "basis", "builds", "said"}."""
    p = per_screen(rows, dirs, org=org)
    if p["basis"] == "typical" or screens <= 0:
        usd = spending.estimate_build_usd(rows, org=org)
        return {"usd": usd, "low": None, "high": None, "screens": screens, "basis": "typical", "builds": p["builds"],
                "said": f"About ${usd:,.0f}, what a build typically costs on Forge. There are too few past builds "
                        f"to size it to this app's {screens} screens yet."}
    usd, low, high = (round(p[k] * screens, 2) for k in ("mid", "low", "high"))
    whose = "your organisation's" if p["basis"] == "organisation" else "Forge's"
    return {"usd": usd, "low": low, "high": high, "screens": screens, "basis": p["basis"], "builds": p["builds"],
            "said": f"About ${usd:,.0f} (usually ${low:,.0f}–${high:,.0f}) for {screens} screens, from {whose} "
                    f"last {p['builds']} builds."}
