"""Verify & fix, read as the reviewer it claims to be, did not work on Gather (8a74dt4a):

* With no model reachable the whole review died at the first page, the chat said
  "I couldn't finish checking the pages", and what the BROWSER had just proved —
  which needs no model — was thrown away with it.
* A hydration error thrown as a page loaded was counted against every control
  pressed afterwards: fifteen "broken" buttons on /discover, one cause.
* The cause itself was in the page: `toLocaleString(undefined, …)` renders in the
  server's locale and time zone, then again in the browser's. The writer's rule
  and the platform's own DateCell did the same.
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

from services.blueprint import page_review, ui_engineer
from services.blueprint.service import BlueprintService

BACKEND = Path(__file__).resolve().parents[2]
VIEW = '"use client";\nexport default function View() { return <div className="p-6" />; }\n'
LOAD = 'import type { PageContext } from "@/sdk/server";\nexport async function load(ctx: PageContext) { return {}; }\n'
HYDRATION = "pageerror: Hydration failed because the server rendered text didn't match the client."


def _app(tmp_path):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Desk", domain="ops")
    svc.doc["pages"] = [{"id": "PAGE-001", "name": "Discover", "route": "/discover", "purpose": "x"}]
    svc.doc["pageCode"] = [{"page": "PAGE-001", "rationale": "first", "load": LOAD, "view": VIEW}]
    svc.save()
    return svc


def _review(monkeypatch, tmp_path, shot, *, rewrote=None):
    from contextlib import contextmanager  # noqa: F401

    svc = _app(tmp_path)

    class _App:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(page_review, "RunningApp", lambda root: _App())
    monkeypatch.setattr(page_review, "shoot", lambda app, doc, ids, out: [{"id": i, "file": "x", **shot} for i in ids])

    def no_reviewer(doc, page, shot, client):
        raise TypeError("Could not resolve authentication method")
    monkeypatch.setattr(page_review, "critique", no_reviewer)

    def compose(*a, **k):
        if rewrote is not None:
            rewrote.append(1)
        return {"page": "PAGE-001", "rationale": "rewrite", "load": LOAD, "view": VIEW}, []
    monkeypatch.setattr(ui_engineer, "compose_page", compose)
    monkeypatch.setattr("services.blueprint.app_sdk.project_code_pages", lambda doc, root: [])
    monkeypatch.setattr(page_review.time, "sleep", lambda s: None)
    out = page_review.review_app(svc, tmp_path / "app", client=object(), rounds=2)
    return svc, out["pages"]["PAGE-001"]


def test_with_no_reviewer_the_browsers_findings_still_come_back(monkeypatch, tmp_path):
    svc, page = _review(monkeypatch, tmp_path, {"errors": [HYDRATION], "controls": []})

    review = page["review"]
    assert review["verdict"] == "unrated" and review["score"] is None
    assert "authentication" in review["unrated"]
    assert review["broken"] == [f"the page errors as it loads: {HYDRATION}"]
    assert page["passed"] is False            # the browser proved it broken
    assert page["rewritten"] is False


def test_a_page_the_browser_found_nothing_on_and_nobody_judged_has_not_passed(monkeypatch, tmp_path):
    _, page = _review(monkeypatch, tmp_path, {"errors": [], "controls": []})

    assert page["passed"] is None             # unknown, not "pass" and not "broken"


def test_no_rewrite_is_attempted_without_the_model_that_just_failed(monkeypatch, tmp_path):
    rewrote: list[int] = []
    svc, _ = _review(monkeypatch, tmp_path, {"errors": [HYDRATION], "controls": []}, rewrote=rewrote)

    assert rewrote == []
    assert [r["rationale"] for r in svc.doc["pageCode"]] == ["first"], "the page is left exactly as it was"


def test_an_unrated_verdict_never_reads_as_a_pass():
    v = page_review.unrated({"errors": [], "controls": []}, RuntimeError("down"))

    assert v["verdict"] == "unrated" and v["verdict"] != "pass"
    assert v["unrated"].startswith("RuntimeError: down")


def test_the_chat_says_pages_were_not_rated_and_names_what_the_browser_found(monkeypatch, tmp_path):
    from routers import blueprint_generate as bg
    from services.blueprint import orchestrator

    _app(tmp_path)
    review = {"phase": "x", "pages": {"PAGE-001": {
        "scores": [None], "passed": False, "rewritten": False,
        "review": {"verdict": "unrated", "score": None, "unrated": "TypeError: no key",
                   "broken": [f"the page errors as it loads: {HYDRATION}"]}}}}
    monkeypatch.setattr(orchestrator, "review_coded_pages", lambda *a, **k: review)
    events = []
    bg._run_look_review(str(tmp_path), str(tmp_path / "app"), emit=lambda k, p: events.append((k, p)))

    said = [p["text"] for k, p in events if k == "message"][-1]
    assert "could not have 1 page judged" in said and "TypeError: no key" in said
    assert "nothing was scored or rewritten" in said
    assert "The browser found on /discover" in said and "Hydration failed" in said
    assert "below the bar" not in said          # nobody scored it, so it is not "below" anything
    done = next(p for k, p in events if k == "review" and p.get("phase") == "done")
    assert done["unrated"] == ["/discover"] and done["converged"] is False


def test_a_load_error_is_the_pages_not_every_controls():
    """In `press()` the listener starts before `goto`; the errors it holds when the
    press begins belong to the load, and are dropped before the control is blamed."""
    src = (BACKEND / "scripts" / "page_shots.mjs").read_text(encoding="utf-8")
    press = src.split("async function press(", 1)[1]

    cleared = press.index("errors.splice(0, errors.length)")
    assert cleared < press.index("const before = await fingerprint(page)")
    assert cleared < press.index("await target.click(")


def test_the_writer_is_told_never_to_format_a_date_by_the_machines_locale():
    rule = inspect.getsource(ui_engineer)

    assert "explicit locale AND an" in rule and "`timeZone`" in rule
    assert "Hydration" in rule and "toLocaleString()" in rule
    # A locale and a time zone are not enough: Node and Chrome carry different locale data.
    assert "WEEKDAY or MONTH NAME" in rule and "getUTCMonth()" in rule and "Sun 21 Jun" in rule


def test_the_platforms_own_date_cell_names_its_locale_and_time_zone():
    src = (BACKEND / "services" / "contract_generator.py").read_text(encoding="utf-8")
    cell = src.split("export function DateCell", 1)[1].split("\n}\n", 1)[0]

    assert 'toLocaleDateString("en-GB", { timeZone: "UTC" })' in cell
    assert not re.search(r"toLocale\w*String\(\)", cell)


def test_the_public_header_asks_who_is_signed_in_instead_of_offering_sign_in_to_everyone():
    """Gather: the admin, signed in, opened /discover and was offered "Sign in"."""
    src = (BACKEND / "templates" / "app-foundation" / "src" / "components" / "PublicPageFrame.tsx") \
        .read_text(encoding="utf-8")

    assert "export async function PublicPageFrame" in src
    assert "await currentUser()" in src
    assert '{user ? "Open app" : "Sign in"}' in src and 'href={user ? "/" : "/login"}' in src
    assert "if (!BRAND_LOGO && !hasNav && !signIn) return" in src   # the bare page is unchanged


def test_the_gradient_colours_take_a_transparency_so_the_cards_picture_band_is_drawn():
    """`from-gradient-start/25` is dropped by Tailwind unless the colour carries
    `<alpha-value>`: every card's band then rendered as nothing on Gather."""
    for name in ("app-foundation", "standalone-app"):
        tw = (BACKEND / "templates" / name / "tailwind.config.ts").read_text(encoding="utf-8")
        for stop in ("gradient-start", "gradient-end", "gradient-foreground"):
            line = next(l for l in tw.splitlines() if f'"{stop}":' in l)
            assert "/ <alpha-value>)" in line, (name, stop)
