"""Verify & fix, as a person meets it in the chat.

It used to be the reviewer model's page review: every page screenshotted and scored, the
weak ones rewritten — minutes of model calls, and nothing that asked whether the app does
what it was defined to do. It is now the journeys (desktop, then phone, as the people they
are for) and the browser's own checks of every page, on a COPY of the data, with no model.
The reviewer's look at each page is offered afterwards, as its own ask.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.blueprint import page_review, verify_run
from services.blueprint.service import BlueprintService
from services.journey_verifier import harness
from services.journey_verifier.harness import JourneyResult, SuiteResult

CONSOLE = verify_run.CONSOLE_STEP


def _row(slug, name, viewport, status="passed", step=None, failure=None):
    return {"slug": slug, "name": name, "viewport": viewport, "status": status,
            "failing_step": step, "failure": failure}


# ── what is said ─────────────────────────────────────────────────────────────

def test_a_journey_that_worked_at_both_sizes_says_so():
    said = verify_run.summarize({"journeys": {"ran": True, "results": [
        _row("join", "Join an event", "desktop"), _row("join", "Join an event", "mobile")]}})

    assert "Your website: 1 of 1 worked." in said
    assert "Join an event — works (on a computer and on a phone-sized screen)" in said
    assert "I haven't changed anything" in said


def test_a_broken_flow_names_the_size_the_step_and_what_the_app_did():
    said = verify_run.summarize({"journeys": {"ran": True, "results": [
        _row("cancel", "Cancel a plan", "desktop", "failed", "Leave Event changed rsvps by -1",
             "Error: rsvps: expected 1 -> 0 (-1), found 1")]}})

    assert "Your website: 0 of 1 worked." in said
    assert "✗ Cancel a plan — it didn't work (on a computer)" in said
    assert "Where: Leave Event changed rsvps by -1" in said
    assert "Why: I did it, but your saved data didn't change the way it should have: the number of rsvps should have gone down by 1, and it didn't." in said


def test_a_failure_that_only_the_console_reported_is_a_warning_not_a_broken_flow():
    """The flow did its job; something logged an error. That is not "Join an event is broken"."""
    said = verify_run.summarize({"journeys": {"ran": True, "results": [
        _row("join", "Join an event", "desktop", "failed", CONSOLE, "Error: pageerror: Hydration failed")]}})

    assert "Your website: 1 of 1 worked." in said
    assert "⚠ Join an event — it works, but something is going wrong behind the scenes" in said
    assert "Hydration" not in said                  # the tool's words are not the person's
    assert "Broken" not in said


def test_a_retry_that_passed_stands_over_the_attempt_before_it():
    said = verify_run.summarize({"journeys": {"ran": True, "results": [
        _row("join", "Join an event", "desktop", "failed", "Sign in", "TimeoutError: waitForURL"),
        _row("join", "Join an event", "desktop"),
        _row("join", "Join an event", "mobile")]}})

    assert "Your website: 1 of 1 worked." in said and "Broken" not in said


def test_the_pages_say_what_the_browser_found_and_what_it_could_not_open():
    said = verify_run.summarize({"pages": {"ran": True, "checked": 5, "findings": {
        "/discover": ["the page errors as it loads: Hydration failed", "the button \"All\" does nothing when pressed"]},
        "forbidden": {"/manage-events": "the page cannot be opened as Member: the app answers 403"}}})

    assert "I opened 5 pages and pressed every button. 2 had a problem" in said
    assert "✗ /discover — The page errors as it loads: Hydration failed" in said
    assert "does nothing when pressed" in said
    assert "✗ /manage-events — " in said and "the page cannot be opened as Member" in said


def test_clean_pages_say_so_and_a_run_that_could_not_start_says_that():
    assert "Everything looked fine" in verify_run.summarize(
        {"pages": {"ran": True, "checked": 3, "findings": {}, "forbidden": {}}})
    said = verify_run.summarize({"journeys": {"ran": False, "error": "Boom: no browser"},
                                 "pages": {"ran": False, "error": "screenshots failed"}})
    assert "I couldn't try your website this time (Boom: no browser)" in said
    assert "I couldn't open your pages in a browser this time (screenshots failed)" in said


# ── the run ──────────────────────────────────────────────────────────────────

BLUEPRINT = {
    "roles": [{"id": "R1", "name": "Member"}],
    "pages": [
        {"id": "PAGE-001", "name": "Discover", "route": "/discover", "pattern": "entity_list",
         "data": {"primaryEntity": "E1"}, "sections": [{"key": "list", "shows": "list", "actions": []}]},
        {"id": "PAGE-002", "name": "Login", "route": "/login", "pattern": "auth"},
        {"id": "PAGE-003", "name": "Filter", "route": "/filter", "presentation": "drawer"},
        {"id": "PAGE-004", "name": "Old", "route": "/old", "status": "DEPRECATED"},
    ],
    "workflows": [],
    "flows": [{"id": "J1", "name": "Browse", "role": "R1", "steps": [{"does": "Opens Discover", "page": "PAGE-001"}]}],
}


def _app(tmp_path):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Desk", domain="ops")
    svc.doc.update({k: v for k, v in BLUEPRINT.items()})
    svc.save()
    (tmp_path / "app").mkdir()
    return svc, tmp_path / "app"


class _App:
    base = "http://127.0.0.1:5999"
    clone = ("", "app_review_ab12", "postgres://u:p@h/app_review_ab12")

    def __init__(self, root, **kw): self.root = root
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_the_journeys_run_first_on_the_copy_then_the_pages_are_pressed(monkeypatch, tmp_path):
    svc, app_root = _app(tmp_path)
    order: list[str] = []
    seen: dict = {}

    def suite(root, **kw):
        order.append("journeys")
        seen.update(kw)
        return SuiteResult(ok=True, total=2, passed=2, failed=0, duration_ms=1, journeys=[
            JourneyResult("browse", "Browse", "passed", 1, viewport="desktop"),
            JourneyResult("browse", "Browse", "passed", 1, viewport="mobile")])

    def shoot(app, doc, ids, out, **kw):
        order.append("pages")
        seen["ids"] = ids
        return [{"id": "PAGE-001", "file": "x", "errors": ["pageerror: boom"], "controls": []}]

    monkeypatch.setattr(page_review, "RunningApp", _App)
    monkeypatch.setattr("services.journey_verifier.run_journey_suite", suite)
    monkeypatch.setattr(page_review, "shoot", shoot)

    result = verify_run.verify_app(svc, app_root)

    assert order == ["journeys", "pages"]     # the presses change the copy the journeys count rows in
    assert seen["base_url"] == "http://127.0.0.1:5999"
    assert seen["db_url"] == "postgres://u:p@h/app_review_ab12"     # the copy, never the person's own
    assert seen["ids"] == ["PAGE-001"]        # not the sign-in, not a drawer, not a retired page
    assert [(r["viewport"], r["status"]) for r in result["journeys"]["results"]] == [
        ("desktop", "passed"), ("mobile", "passed")]
    assert result["pages"]["findings"] == {"/discover": ["the page errors as it loads: pageerror: boom"]}


def test_one_page_skips_the_journeys_and_a_scope_narrows_the_pages(monkeypatch, tmp_path):
    svc, app_root = _app(tmp_path)
    ran: list[str] = []
    monkeypatch.setattr(page_review, "RunningApp", _App)
    monkeypatch.setattr("services.journey_verifier.run_journey_suite", lambda *a, **k: ran.append("journeys"))
    monkeypatch.setattr(page_review, "shoot", lambda app, doc, ids, out, **kw: ran.append(tuple(ids)) or [])

    out = verify_run.verify_app(svc, app_root, journeys=False, routes=["/discover"])

    assert ran == [("PAGE-001",)] and out["journeys"] == {"ran": False}


def test_a_journey_run_that_cannot_start_is_said_not_swallowed(monkeypatch, tmp_path):
    svc, app_root = _app(tmp_path)
    monkeypatch.setattr(page_review, "RunningApp", _App)
    monkeypatch.setattr("services.journey_verifier.run_journey_suite",
                        lambda *a, **k: SuiteResult(ok=False, total=0, passed=0, failed=0, duration_ms=0,
                                                    error="app not reachable"))
    monkeypatch.setattr(page_review, "shoot", lambda *a, **k: [])

    out = verify_run.verify_app(svc, app_root)

    assert out["journeys"]["ran"] is False and out["journeys"]["error"] == "app not reachable"
    assert "I couldn't try your website this time (app not reachable)" in verify_run.summarize(out)


# ── in the chat ──────────────────────────────────────────────────────────────

def _chat(monkeypatch, tmp_path, result=None, error=None, **kw):
    from routers import blueprint_generate as bg

    _app(tmp_path)

    def fake(svc, app_root, **k):
        fake.called = k
        if error:
            raise error
        return result
    monkeypatch.setattr(verify_run, "verify_app", fake)
    events: list = []
    bg._run_smith_review(str(tmp_path), str(tmp_path / "app"), emit=lambda k, p: events.append((k, p)), **kw)
    return events, fake


def test_verify_says_what_it_found_changes_nothing_and_then_offers_the_paid_look(monkeypatch, tmp_path):
    events, fake = _chat(monkeypatch, tmp_path, result={
        "journeys": {"ran": True, "results": [_row("c", "Cancel a plan", "desktop", "failed", "Leave", "Error: no")]},
        "pages": {"ran": True, "checked": 2, "findings": {"/my-plans": ["the page errors as it loads: x"]}, "forbidden": {}}})

    kinds = [k for k, _ in events]
    assert kinds[0] == "review" and events[0][1] == {"phase": "start"}
    texts = [p["text"] for k, p in events if k == "message"]
    assert "copy of your data" in texts[0]
    assert "✗ Cancel a plan" in texts[1] and "/my-plans" in texts[1]
    assert "I haven't changed anything" in texts[1]
    offer = [p for k, p in events if k == "message"][-1]
    # Something broke, so the first offer is to fix it (the paid look stays one button away).
    assert offer["options"] == ["Fix these", "Rate how it looks", "Pick what to verify", "Not now"] and offer["status"] == "asked"
    assert "uses the model" in offer["text"]
    done = next(p for k, p in events if k == "review" and p.get("phase") == "done")
    assert done["converged"] is False and done["remaining"] == ["/my-plans"]


def test_a_clean_verify_converges(monkeypatch, tmp_path):
    events, _ = _chat(monkeypatch, tmp_path, result={
        "journeys": {"ran": True, "results": [_row("j", "Join", "desktop"), _row("j", "Join", "mobile")]},
        "pages": {"ran": True, "checked": 1, "findings": {}, "forbidden": {}}})

    done = next(p for k, p in events if k == "review" and p.get("phase") == "done")
    assert done["converged"] is True and done["remaining"] == []


def test_verify_one_page_is_told_to_skip_the_journeys(monkeypatch, tmp_path):
    events, fake = _chat(monkeypatch, tmp_path, result={"pages": {"ran": True, "checked": 1, "findings": {}}},
                         routes=["/discover"], journeys=False)

    assert fake.called["journeys"] is False and fake.called["routes"] == ["/discover"]
    assert "open that page in a browser" in [p["text"] for k, p in events if k == "message"][0]


def test_an_app_that_cannot_be_started_says_so_and_changes_nothing(monkeypatch, tmp_path):
    events, _ = _chat(monkeypatch, tmp_path, error=page_review.ReviewUnavailable("Docker is not available"))

    said = [p["text"] for k, p in events if k == "message"][-1]
    assert "I couldn't start the app to check it: Docker is not available. Nothing was changed." in said
    assert ("review", {"phase": "done", "skipped": True}) in events


def test_an_unexpected_failure_is_said_not_raised(monkeypatch, tmp_path):
    events, _ = _chat(monkeypatch, tmp_path, error=RuntimeError("the worker fell over"))

    said = [p["text"] for k, p in events if k == "message"][-1]
    assert "I couldn't finish checking the app (the worker fell over). Nothing was changed." in said


def test_the_post_build_offer_describes_what_verify_now_does():
    from routers import blueprint_generate as bg

    for text in (bg._VERIFY_OFFER_TEXT, bg._LOOK_OFFER_TEXT):
        assert "a person would" in text and "copy of your data" in text
        assert "I won't change anything" in text          # the old offer promised to re-compose pages
        assert "re-compose" not in text


def test_a_run_that_passed_on_retry_or_only_warned_has_converged(monkeypatch, tmp_path):
    """Gather, live: three journeys worked at both sizes — one after a cold-start retry — and the
    `converged` flag still said False, because it counted every attempt and the console warning
    while the summary beside it counted the settled results."""
    events, _ = _chat(monkeypatch, tmp_path, result={
        "journeys": {"ran": True, "results": [
            _row("join", "Join an event", "desktop", "failed", "Sign in", "TimeoutError: waitForURL"),  # first try
            _row("join", "Join an event", "desktop"),                                                    # the retry
            _row("join", "Join an event", "mobile", "failed", CONSOLE, "Error: pageerror: x"),           # a warning
        ]},
        "pages": {"ran": True, "checked": 1, "findings": {}, "forbidden": {}}})

    done = next(p for k, p in events if k == "review" and p.get("phase") == "done")
    assert done["converged"] is True


def test_broken_flows_are_the_settled_failures_that_are_not_only_the_console():
    rows = [_row("a", "A", "desktop", "failed", "Sign in", "t"), _row("a", "A", "desktop"),     # retried into a pass
            _row("b", "B", "desktop", "failed", "Leave", "no"),                                 # really broken
            _row("c", "C", "desktop", "failed", CONSOLE, "pageerror")]                          # a warning
    assert [r["slug"] for r in verify_run.broken_flows(rows)] == ["b"]



def test_every_line_of_the_report_is_its_own_paragraph_so_a_chat_cannot_run_them_together():
    rows = [{"slug": s, "name": n, "viewport": "desktop", "status": "passed", "failing_step": None, "failure": None}
            for s, n in (("a", "Alpha"), ("b", "Beta"))]
    said = verify_run.summarize({"journeys": {"ran": True, "results": rows}})
    assert "✓ Alpha — works (on a computer)\n\n✓ Beta — works (on a computer)" in said
    bad = [{"slug": "c", "name": "Cee", "viewport": "desktop", "status": "failed", "failing_step": "Press it",
            "failure": "TimeoutError: locator.click: Timeout 15000ms exceeded.\n  - waiting for getByRole('button', { name: 'Go' })"}]
    said = verify_run.summarize({"journeys": {"ran": True, "results": bad}})
    # one failure is ONE paragraph: what, where, why on the same line, with the button named
    assert "✗ Cee — it didn't work (on a computer). Where: Press it. Why: I couldn't find the “Go” button." in said
