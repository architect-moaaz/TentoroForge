"""A build's cost said before it starts (missing-features list, 2026-12-23): past builds as cost per screen,
times this build's screens; the organisation's own builds once it has three, else the platform's, else the
typical build, said as such."""
from __future__ import annotations

import time

from services import build_estimate as BE
from services.blueprint.service import BlueprintService


def _app(root, short, pages, modules=None):
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=short, domain="shop")
    svc.doc["modules"] = modules or []
    svc.doc["pages"] = [{"id": f"PAGE-{i:03d}", "name": f"Page {i}", "status": "APPROVED",
                         **({"module": p} if isinstance(p, str) else {})} for i, p in enumerate(pages, start=1)]
    svc.save()
    return str(root / short)


def _build(app, usd, org, calls=25):
    now = time.time()
    return [{"ts": now - 3600, "project": app, "phase": "build", "org": org, "est_cost_usd": usd / calls} for _ in range(calls)]


def test_cost_follows_the_screens(tmp_path):
    dirs = {f"a{i}": _app(tmp_path, f"a{i}", [None] * n) for i, n in enumerate((10, 20, 40))}
    rows = _build("a0", 10, "o1") + _build("a1", 20, "o1") + _build("a2", 40, "o1")   # $1 a screen, each
    out = BE.estimate(rows, dirs, screens=30, org="o1")
    assert out["basis"] == "organisation" and out["builds"] == 3
    assert round(out["usd"]) == 30 and round(out["low"]) == 30 and round(out["high"]) == 30
    assert out["said"].startswith("About $30") and "30 screens" in out["said"]


def test_the_platform_is_used_until_the_organisation_has_three(tmp_path):
    dirs = {f"a{i}": _app(tmp_path, f"a{i}", [None] * 10) for i in range(4)}
    rows = _build("a0", 20, "o2") + _build("a1", 10, "other") + _build("a2", 30, "other") + _build("a3", 40, "other")
    out = BE.estimate(rows, dirs, screens=10, org="o2")
    assert out["basis"] == "platform" and out["builds"] == 4
    assert out["low"] <= out["usd"] <= out["high"] and "Forge's last 4 builds" in out["said"]


def test_too_few_builds_say_the_typical_build(tmp_path):
    dirs = {"a0": _app(tmp_path, "a0", [None] * 10)}
    out = BE.estimate(_build("a0", 18, "o1"), dirs, screens=12, org="o1")
    assert out["basis"] == "typical" and out["low"] is None
    assert "too few past builds" in out["said"]


def test_picked_modules_count_their_screens_and_the_foundation(tmp_path):
    mods = [{"id": "MOD-1", "name": "Shop", "status": "APPROVED"}, {"id": "MOD-2", "name": "Admin", "status": "APPROVED"}]
    d = _app(tmp_path, "m", ["MOD-1", "MOD-1", "MOD-2", None], modules=mods)
    doc = BlueprintService.load(output_dir=d).doc
    whole = BE.screens_to_build(doc, None)
    assert whole == 4
    assert BE.screens_to_build(doc, ["MOD-1"]) < whole
