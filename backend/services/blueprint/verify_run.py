"""Verify & fix — the journeys and the browser's own checks, on a copy of the data.

Two questions are asked of a built application, and they are different questions:

* **Does it do what it was defined to do?** The Blueprint's flows ("Join an event")
  are acted out as the people they are for, at a desktop size and then a phone
  size, and the table each one writes to is asked whether the row really came or
  went (`services.journey_verifier`). No model judges it: a plain run, the same every time (a small
  model may be asked once which button a step presses when the screen's code cannot say; cached, and recorded).
* **Does each page load, and does everything on it respond?** Every page is opened
  with data, with none, and on a record that does not exist, and every control is
  pressed (`page_shots.mjs`). Also no model.

How a page LOOKS is a third question and it is a reviewer model's, so it is not
here: it costs model calls and minutes, and `page_look` has already looked at each
page as it was written. The chat offers it afterwards (`routers.blueprint_generate`).

Both run on the copy of the database `RunningApp` makes, never the person's own: a
journey creates, joins and cancels, and pressing every control publishes and deletes.
The journeys go first, because the presses change the copy they count rows in.

Nothing here changes the application. It says what it found, in the words of the
journey it was walking, and the person decides what to fix.
"""
from __future__ import annotations

import re

import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

#: The step that asks the console to be clean. A failure there means the flow
#: worked and something logged an error: a warning, not a broken flow.
CONSOLE_STEP = "No errors in the console"

_REPO_ROOT = Path(__file__).resolve().parents[3]


def verify_app(svc: Any, app_root: str | Path, *, emit: Callable[[str, dict], None] | None = None,
               routes: list[str] | None = None, journeys: bool = True, pages: bool = True,
               viewports: str | None = None) -> dict[str, Any]:
    """Run the journeys, then the browser's page checks, on a copy of the data.

    `routes` narrows the page checks to those routes; `journeys` / `pages` choose which
    of the two run. Raises `ReviewUnavailable` when the application cannot be started
    (no Docker, no Playwright): the caller says so rather than reporting nothing found.
    """
    from services.blueprint.page_review import RunningApp

    root = Path(app_root)
    result: dict[str, Any] = {"journeys": {"ran": False}, "pages": {"ran": False}}
    # A phone-only app has no website: its web part is the backend and the database, with no pages.
    # The website's journeys and page checks have nothing to open; the phone screens are what is walked.
    phone_only = surface_of(svc) == "native_only"
    # A live picture of the browser while the journeys are walked, for whoever is watching the chat.
    # Only when something is listening (`emit`); the run costs the same without it.
    view = None
    with RunningApp(root, on_wait=waiting_notice(emit)) as app:
        from services.journey_verifier.harness import reset_test_credentials
        reset_test_credentials(root)                      # a fresh copy of the data: no email has been changed yet
        try:
            # One view for the whole run: the journeys, then the page checks.
            if emit is not None and not phone_only and (journeys or pages):
                view = _open_view(emit, Path(str(getattr(svc, "output_dir", "") or root)).name)
            if journeys:
                if phone_only:
                    result["journeys"] = {"ran": False, "skipped": PHONE_ONLY}
                else:
                    result["journeys"] = _walk_journeys(root, app, viewports, view.dir if view else None)
                native = _walk_native_journeys(svc, root, app, view.dir if view else None)
                if native is not None:
                    result["native"] = native
            if pages:
                result["pages"] = ({"ran": False, "skipped": PHONE_ONLY} if phone_only
                                   else _check_pages(svc, app, routes, view.dir if view else None))
        finally:
            _close_view(view, emit)
    return result


def waiting_notice(emit: Callable[[str, dict], None] | None) -> Callable[[int, float], None] | None:
    """What the chat says while every place to run an app is taken: that the person is waiting, not stuck."""
    if emit is None:
        return None

    def tell(places: int, seconds: float) -> None:
        mins = int(seconds // 60)
        emit("message", {"text": (f"Other apps are being checked: all {places} places are in use, or the machine is "
                                  "short of memory. Yours starts as soon as there is room" + (f" (waiting {mins} min so far)." if mins else "."))})
    return tell


def _open_view(emit: Callable[[str, dict], None], owner: str = "") -> Any:
    """Open the live view and tell the chat where to watch. A failure here never stops the run."""
    try:
        from services import live_view
        view = live_view.open_view(owner)
        emit("review", {"phase": "live", "view": f"/api/live-view/{view.token}"})
        return view
    except Exception as exc:  # noqa: BLE001 — no picture is not a failed run
        logger.warning("[verify] no live picture: %s", exc)
        return None


def _close_view(view: Any, emit: Callable[[str, dict], None] | None) -> None:
    if view is None:
        return
    try:
        from services import live_view
        live_view.close_view(view)
        if emit is not None:
            emit("review", {"phase": "live_ended"})
    except Exception as exc:  # noqa: BLE001
        logger.warning("[verify] the live picture did not close cleanly: %s", exc)


#: Said after a run on the person's own computer: only the website's journeys were walked there.
REMOTE_NOT_RUN = ("Walked on your computer: the website's journeys. Not covered by this run: the phone app's screens "
                  "and the check that opens every page. \"Verify & fix\" runs those here.")

#: Said when the application has no website to open.
PHONE_ONLY = "phone-only"


def surface_of(svc: Any) -> str:
    """Where people use the app (`mobile.surface`): web, web_native, web_pwa, native_only or pwa_only."""
    try:
        with svc.lock:
            return str(((svc.doc.get("mobile") or {}).get("surface")) or "")
    except Exception:  # noqa: BLE001 — unknown is "has a website", the old behaviour
        return ""


# ── the phone app's journeys ─────────────────────────────────────────────────

def _walk_native_journeys(svc: Any, root: Path, app: Any, frames_dir: Path | None = None,
                          only: list[str] | None = None) -> dict[str, Any] | None:
    """The same flows on the phone app's screens, when the app has them (None when it has not).

    The screens are drawn in a browser by react-native-web and talk to the running copy of
    the application, so the same sign-in and the same row counts apply. A phone screen is
    run at phone size only.
    """
    from services.journey_verifier import (
        emit as write_files, extract, run_journey_suite,
    )
    from services.journey_verifier.native_app import NativeApp, NativeUnavailable
    from services.phone_preview import has_screens, native_dir

    output_dir = Path(svc.output_dir)
    if not has_screens(output_dir):
        return None
    try:
        spec = extract(root, base_url=app.base, target="native")
        if not spec.journeys:
            return {"ran": False, "error": "The Blueprint has no flows to walk on the phone screens."}
        write_files(spec, root)
        with NativeApp(native_dir(output_dir), app.base) as base:
            suite = run_journey_suite(
                root, base_url=base, boot_timeout_s=60,
                db_url=(app.clone[2] if getattr(app, "clone", None) else None),
                target="native", frames_dir=frames_dir, only=only,
            )
    except NativeUnavailable as exc:
        return {"ran": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — said in the summary, not a crash
        logger.warning("[verify] the phone journeys could not be run: %s", exc)
        return {"ran": False, "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"}
    return {
        "ran": suite.error is None,
        "error": suite.error,
        "results": [
            {"slug": j.slug, "name": j.name, "viewport": "phone", "status": j.status,
             "failing_step": j.failing_step, "failure": j.failure}
            for j in suite.journeys
        ],
    }


# ── the journeys ─────────────────────────────────────────────────────────────

def _walk_journeys(root: Path, app: Any, viewports: str | None, frames_dir: Path | None = None,
                   only: list[str] | None = None) -> dict[str, Any]:
    from services.journey_verifier import (
        collect_needed_slugs, emit as write_files, extract, resolve_fixtures, run_journey_suite,
    )

    try:
        spec = extract(root, base_url=app.base)
        spec.fixtures = resolve_fixtures(collect_needed_slugs(spec), root, _REPO_ROOT)
        write_files(spec, root)
        suite = run_journey_suite(
            root, base_url=app.base, boot_timeout_s=60,
            # The COPY's address: row counts are read where the journeys wrote.
            db_url=(app.clone[2] if getattr(app, "clone", None) else None),
            viewports=viewports,
            frames_dir=frames_dir,
            only=only,
        )
    except Exception as exc:  # noqa: BLE001 — said in the summary, not a crash
        logger.warning("[verify] the journeys could not be run: %s", exc)
        return {"ran": False, "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"}

    return {
        "ran": suite.error is None,
        "error": suite.error,
        "archetype": spec.archetype,
        "results": [
            {"slug": j.slug, "name": j.name, "viewport": j.viewport, "status": j.status,
             "failing_step": j.failing_step, "failure": j.failure}
            for j in suite.journeys
        ],
    }


# ── the pages ────────────────────────────────────────────────────────────────

def _pages_to_check(doc: dict, routes: list[str] | None) -> list[dict]:
    """The pages a person can open: not retired, not a drawer or a modal (they open over
    another page and own no address), not the sign-in screens."""
    out = []
    for p in doc.get("pages") or []:
        if not isinstance(p, dict) or not p.get("route"):
            continue
        if str(p.get("status") or "").upper() == "DEPRECATED":
            continue
        if p.get("presentation") in ("drawer", "modal") or p.get("pattern") == "auth":
            continue
        if routes and str(p["route"]) not in set(routes):
            continue
        out.append(p)
    return out


def _check_pages(svc: Any, app: Any, routes: list[str] | None, frames_dir: Any = None) -> dict[str, Any]:
    from services.blueprint.page_review import ReviewUnavailable, forbidden, hard_findings, shoot

    with svc.lock:
        import json
        doc = json.loads(json.dumps(svc.doc))
    pages = _pages_to_check(doc, routes)
    if not pages:
        return {"ran": True, "checked": 0, "findings": {}, "forbidden": {}}
    out_dir = Path(svc.output_dir) / ".forge" / "verify" / "pages"
    try:
        shots = [s for s in shoot(app, doc, [str(p.get("id")) for p in pages], out_dir, frames_dir=frames_dir) if not s.get("skipped")]
    except ReviewUnavailable as exc:
        return {"ran": False, "error": str(exc)[:200]}
    by_id = {str(p.get("id")): p for p in pages}
    # A page the SERVER dropped (a connection reset while a dev server was compiling) says nothing about the page: it is
    # opened once more, and only what it shows then is held against it (taskMate's /boards, 2026-11-25).
    flaky = [str(sh.get("id")) for sh in shots if any(is_environmental(f) for f in hard_findings(sh))]
    if flaky:
        try:
            again = {str(sh.get("id")): sh for sh in shoot(app, doc, flaky, out_dir / "again", frames_dir=frames_dir)
                     if not sh.get("skipped")}
            shots = [again.get(str(sh.get("id")), sh) for sh in shots]
        except ReviewUnavailable:
            pass
    findings: dict[str, list[str]] = {}
    refused: dict[str, str] = {}
    for shot in shots:
        route = str(by_id.get(str(shot.get("id")), {}).get("route") or shot.get("id"))
        why = forbidden(shot)
        if why:
            refused[route] = why
            continue
        found = hard_findings(shot)
        if found:
            findings[route] = found
    return {"ran": True, "checked": len(shots), "findings": findings, "forbidden": refused}


_ENVIRONMENTAL = re.compile(r"ERR_CONNECTION_|ECONNRESET|ECONNREFUSED|net::ERR_(?!HTTP)|"
                            r"Target (page|closed)|browser has been closed|socket hang up|"
                            r"journey needs data:", re.I)


def is_environmental(finding: str) -> bool:
    """A finding that is about the machine, not the page: the connection dropped, the browser went away."""
    return bool(_ENVIRONMENTAL.search(finding or ""))


# ── what is said ─────────────────────────────────────────────────────────────

NL = chr(10)

_ANSI = re.compile(chr(27) + r"\[[0-9;]*m")

#: What the browser tool says, in words a person reads. The first match wins.
_IN_WORDS = (
    # The journey needed a record to act on (a task on a board) and there was none, and adding one did not work. Said before the
    # rest: its own sentence is the plain one, and the reason is the data's, not a screen's.
    (re.compile(r"journey needs data:", re.I), None),
    (re.compile(r"waitFor.*Timeout|Timeout.*locator\.waitFor|locator\.waitFor", re.I),
     "the screen it needed never appeared (the app did not finish loading, or that screen is blank)"),
    (re.compile(r"locator\.(click|fill|press|check|selectOption|dragTo|hover)", re.I),
     "I could not find the button, link or field it needed to press (it is not on the screen, or has a different name)"),
    (re.compile(r"still on the sign-in page", re.I),
     "signing in did not get past the sign-in page"),
    (re.compile(r"ERR_CONNECTION_(RESET|REFUSED|CLOSED)|ECONNRESET|ECONNREFUSED", re.I),
     "the app stopped answering while the page was loading"),
    (re.compile(r"waitForURL|toHaveURL|Timeout .* waiting for navigation|page\.goto.*Timeout", re.I),
     "the page it expected never opened"),
    (re.compile(r"net::ERR_\w+", re.I), "the app could not be reached"),
    (re.compile(r"toBeVisible|toHaveText|toContainText|expect\(", re.I),
     "the screen did not show what it should"),
    (re.compile(r"Timeout", re.I), "it waited and nothing happened"),
)


def _plain(failure: str | None) -> str:
    """What went wrong, in plain words: the browser tool's own message is translated when it is one we know, and
    otherwise its first line is kept, shortened."""
    text = _ANSI.sub("", (failure or "").strip())
    line = text.splitlines()[0] if text else ""
    line = line.replace("Error: ", "").replace("TimeoutError: ", "").strip()
    for rx, words in _IN_WORDS:
        if rx.search(line):
            if words is None:                      # the message already is plain: only its tag is taken off
                return re.sub(r"^journey needs data:\s*", "There was nothing to work on: ", line, flags=re.I)[:220]
            return words
    return line[:170] + ("…" if len(line) > 170 else "")


def settled(rows: list[dict]) -> list[dict]:
    """One result per journey and size: a retry's answer stands over the attempt before it
    (the first try of a cold dev server often fails and the second passes)."""
    final: dict[tuple[str, str], dict] = {}
    for r in rows:
        final[(r["slug"], r.get("viewport") or "run")] = r
    return list(final.values())


def broken_flows(rows: list[dict]) -> list[dict]:
    """The settled results where the flow itself did not work. A run that only the console
    check failed is a warning: the flow did its job, and the summary says so separately."""
    return [r for r in settled(rows) if r["status"] != "passed" and r.get("failing_step") != CONSOLE_STEP]


_SIZES = {"desktop": "on a computer", "mobile": "on a phone-sized screen", "phone": "", "run": ""}


def _where(sizes: Any) -> str:
    """Which screens a thing failed on, in words: "on a computer and on a phone-sized screen"."""
    return " and ".join(x for x in (_SIZES.get(z, z) for z in sizes) if x)


def _short(text: Any, limit: int = 140) -> str:
    first = _ANSI.sub("", str(text or "")).strip().splitlines()[0] if str(text or "").strip() else ""
    return first if len(first) <= limit else first[:limit - 1].rstrip() + "…"


_COUNT = re.compile(r"(\w+): expected (\d+) -> (\d+) \(([+-]\d+)\), found (\d+)")


def _why(failure: Any) -> str:
    """Why a step could not be done, for someone who has never seen a test: what was missing or did not happen, with none of
    the testing tool's words (no "locator", "console.error", "TimeoutError", no placeholders)."""
    text = _ANSI.sub("", str(failure or "").strip())
    named = re.search(r"name:\s*['\"]([^'\"]{1,60})['\"]", text)
    count = _COUNT.search(text)
    if re.search(r"journey needs data:", text, re.I):
        return _plain(text)
    if re.search(r"locator\.(click|fill|press|check|selectOption|dragTo|hover)", text, re.I):
        return (f"I couldn't find the “{named.group(1)}” button." if named
                else "I couldn't find a button or box it needed on that screen.")
    if count:
        table, _before, _after, change, _found = count.groups()
        way = "up" if int(change) > 0 else "down"
        return (f"I did it, but your saved data didn't change the way it should have: the number of {table} "
                f"should have gone {way} by {abs(int(change))}, and it didn't.")
    saved = re.search(r"(\w+): the saved rows did not change", text)
    if saved:
        return f"I did it, but nothing was saved: your {saved.group(1)} are exactly as they were."
    if re.search(r"still on the sign-in page|refused the sign-in", text, re.I):
        return "I couldn't sign in."
    if re.search(r"waitFor.*Timeout|locator\.waitFor", text, re.I):
        return "The screen it needed never showed up (the page didn't finish loading, or it was blank)."
    if re.search(r"waitForURL|toHaveURL|waiting for navigation|page\.goto.*Timeout", text, re.I):
        return "The page it expected to reach never opened."
    if re.search(r"toBeVisible|toHaveText|toContainText|expect\(", text, re.I):
        return "The screen didn't show what it should have."
    if re.search(r"Timeout", text, re.I):
        return "I waited, and nothing happened."
    return _plain(text)


def summarize(result: dict[str, Any]) -> str:
    """One plain report, in the words of the person who owns the app. Says what was NOT checked, and that nothing was changed."""
    parts: list[str] = []
    j = result.get("journeys") or {}
    if j.get("skipped") == PHONE_ONLY:
        parts.append("This is a phone-only app, so there is no website to open. I only tried its phone screens.")
    elif not j.get("ran") and j.get("error"):
        parts.append(f"I couldn't try your website this time ({_short(j['error'])}).")
    elif j.get("ran"):
        parts.append(_journeys_said(j.get("results") or []))
    n = result.get("native")
    if n is not None:
        if not n.get("ran"):
            parts.append(f"I couldn't try your phone app this time ({_short(n.get('error') or 'unknown')}).")
        else:
            parts.append(_journeys_said(n.get("results") or [], "Your phone app"))
    p = result.get("pages") or {}
    if not p.get("ran") and p.get("error"):
        parts.append(f"I couldn't open your pages in a browser this time ({_short(p['error'])}).")
    elif p.get("ran"):
        parts.append(_pages_said(p))
    if not parts:
        return "There was nothing to check."
    parts.append("I haven't changed anything.")
    return "\n\n".join(parts)


def _journeys_said(rows: list[dict], heading: str = "Your website") -> str:
    """What was tried, in three kinds of line: what works, what is broken (where and why), and what could not be checked."""
    if not rows:
        return "There was nothing to try here, so I didn't run anything."
    names: dict[str, str] = {}
    by: dict[str, list[dict]] = {}
    for r in rows:
        names.setdefault(r["slug"], r["name"])
        by.setdefault(r["slug"], []).append(r)

    # A retry can leave a failed run beside a passed one for the same journey at the
    # same size: the later result is the one that stands (`settled`).
    def by_size(rs: list[dict]) -> dict[str, dict]:
        return {(r.get("viewport") or "run"): r for r in settled(rs)}

    working, broken, warned, unchecked = [], [], [], []
    for slug, rs in by.items():
        final = by_size(rs)
        sizes = list(final)
        bad = {z: r for z, r in final.items() if r["status"] != "passed"}
        flows = {z: r for z, r in bad.items() if r.get("failing_step") != CONSOLE_STEP}
        if flows:
            first = next(iter(flows.values()))
            if is_environmental(str(first.get("failure") or "")):
                unchecked.append(names[slug])               # the app went away while it was being tried: not the screen's doing
                continue
            where = _where(flows)
            line = f"✗ {names[slug]} — it didn't work" + (f" ({where})" if where else "") + "."
            if first.get("failing_step"):
                line += f" Where: {first['failing_step']}."
            line += f" Why: {_why(first.get('failure'))}"
            broken.append(line)
        elif bad:
            warned.append(f"⚠ {names[slug]} — it works, but something is going wrong behind the scenes (an error in the page). "
                          "It doesn't stop anyone today, but it should be looked at.")
        else:
            where = _where(sizes)
            working.append(f"✓ {names[slug]} — works" + (f" ({where})" if where else ""))
    total = len(by) - len(unchecked)                 # what could not be checked is neither a pass nor a fail
    head = f"{heading}: {len(working) + len(warned)} of {total} worked."
    if unchecked:
        head += f" {len(unchecked)} more couldn't be checked."
    # Each item its own paragraph: a chat folds single line breaks into one line, which ran the ticks together.
    groups = [g for g in ((NL + NL).join(working), (NL + NL).join(warned), (NL + NL).join(broken)) if g]
    if unchecked:
        groups.append("? Couldn't check: " + ", ".join(unchecked) + ". The app stopped responding while I was trying "
                      "them, so I can't say whether they work. That is about my test, not necessarily about your app.")
    return (NL + NL).join([head] + groups)


def _pages_said(p: dict) -> str:
    checked = p.get("checked", 0)
    findings: dict = p.get("findings") or {}
    refused: dict = p.get("forbidden") or {}
    page_word = "page" if checked == 1 else "pages"
    if not findings and not refused:
        return f"Your pages: I opened {checked} {page_word} and pressed every button. Everything looked fine."
    lines = [f"Your pages: I opened {checked} {page_word} and pressed every button. "
             f"{len(findings) + len(refused)} had a problem:"]
    for route, found in sorted(findings.items()):
        said = "; ".join(_plain_finding(f) for f in found[:3])
        if len(found) > 3:
            said += f"; and {len(found) - 3} more"
        lines.append(f"✗ {route} — {said}.")
    for route, why in sorted(refused.items()):
        lines.append(f"✗ {route} — {_plain(why)}.")
    return (NL + NL).join(lines)


def _plain_finding(found: str) -> str:
    """A page finding reads `<what happened>: <the tool's words>`; the tool's words are put in plain language."""
    head, sep, tail = found.partition(": ")
    if not sep:
        return _plain(found)
    return f"{head[:1].upper()}{head[1:]}: {_plain(tail)}"
