"""Fix what Verify & fix found broken — only when the person says so, because it spends model calls.

The report names each journey that did not work and the step it stopped at. This turns each into one request to the
model (the step, the error, the page's code), one failure at a time. A fix counts only when the journey that failed passes
again: the failed journeys are re-run, and nothing else. After a few tries a failure that is still failing is left as it
was — the page goes back to the code it had — and the person is told plainly.
"""
from __future__ import annotations

import copy
import time
import os
import contextvars
import contextlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

MAX_TRIES = 3
NL = chr(10)
#: Where the last report's failures wait for the person's answer.
STATE = Path(".forge") / "verify" / "failures.json"


# ── what failed ──────────────────────────────────────────────────────────────

def failures_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    """The journeys that did not work, one per journey (desktop and phone size are one failure), each marked with where
    it ran: the website or the phone app."""
    from services.blueprint.verify_run import broken_flows, is_environmental

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for target, block in (("web", result.get("journeys") or {}), ("phone", result.get("native") or {})):
        for r in broken_flows(block.get("results") or []):
            # A journey that stopped because the SERVER stopped answering (connection refused, reset) was not stopped by the
            # screen: the model would be asked to rewrite a screen that is fine, and paid for it. The report says it could not
            # be checked; it is not offered for fixing.
            if is_environmental(str(r.get("failure") or "")):
                continue
            key = (target, str(r.get("slug")))
            if key in seen:
                continue
            seen.add(key)
            out.append({"target": target, "slug": r.get("slug"), "name": r.get("name"),
                        "step": r.get("failing_step") or "", "failure": r.get("failure") or ""})
    # What the page check found on a page (it errors, a control does nothing): one failure per page. A finding that is only the
    # server dropping the connection is not the page's, and is left out.
    for route, found in sorted(((result.get("pages") or {}).get("findings") or {}).items()):
        real = [f for f in found if not is_environmental(f)]
        if real:
            out.append({"target": "page", "slug": route, "name": route, "step": "; ".join(real[:3])[:300],
                        "failure": NL.join(real), "route": route})
    return out


def save(output_dir: str | Path, failures: list[dict[str, Any]]) -> None:
    path = Path(output_dir) / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(failures), encoding="utf-8")


def load(output_dir: str | Path) -> list[dict[str, Any]]:
    try:
        data = json.loads((Path(output_dir) / STATE).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


# ── fixing only some ─────────────────────────────────────────────────────────

def merge(previous: list[dict[str, Any]], now: list[dict[str, Any]], *, journeys: bool = True,
          only: list[str] | None = None, pages: bool = True, routes: list[str] | None = None) -> list[dict[str, Any]]:
    """The list to save after a check: what it found now, plus what was broken before and THIS check did not look at again.

    A check of one path must not make the person forget the other things the last full check found. A failure is replaced
    only when this check ran it again: a journey when journeys ran (and, if narrowed, its slug was chosen); a page when pages
    ran (and, if narrowed, its route was chosen)."""
    fresh = {key_of(f) for f in now}
    kept = []
    for f in previous:
        if f.get("target") == "page":
            ran = pages and (not routes or f.get("slug") in routes)
        else:
            ran = journeys and (not only or f.get("slug") in only)
        if not ran and key_of(f) not in fresh:
            kept.append(f)
    return list(now) + kept


def key_of(failure: dict[str, Any]) -> str:
    """One failure's name in a message: `web:move-a-task`, `phone:move-a-task`, `page:/boards`."""
    return f"{failure.get('target')}:{failure.get('slug')}"


def choices(failures: list[dict[str, Any]]) -> dict[str, Any]:
    """What a person can pick to fix, and what it may cost (an estimate: each fix is tried up to MAX_TRIES times)."""
    rows = [{"key": key_of(f), "target": f.get("target"), "name": f.get("name") or f.get("slug"),
             "problem": plain(str(f.get("failure") or f.get("step") or ""))} for f in failures]
    return {"failures": rows, "each_usd": FIRST_CALL_ESTIMATE_USD, "most_each_usd": round(FIRST_CALL_ESTIMATE_USD * MAX_TRIES, 2)}


_FIX_ONLY = re.compile(r"^\s*fix\s+only\s*[:\-]\s*(.+)$", re.IGNORECASE | re.DOTALL)


def parse_choice(message: str, failures: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]] | None:
    """`Fix only: web:move-a-task; page:/boards` -> (the failures chosen, the names that matched nothing); None when the
    message is not that form. Nothing is guessed: a key that is not in the last check's list is returned in the second part."""
    m = _FIX_ONLY.match(message or "")
    if not m:
        return None
    by_key = {key_of(f): f for f in failures}
    chosen: list[dict[str, Any]] = []
    unknown: list[str] = []
    for name in (n.strip().strip(".").strip() for n in re.split(r";|\n", m.group(1))):
        if not name:
            continue
        f = by_key.get(name)
        if f is None:
            unknown.append(name)
        elif f not in chosen:
            chosen.append(f)
    return chosen, unknown


def plain(failure: str) -> str:
    """The error in words a person reads: the first line, without the tool's own prefix."""
    line = (failure or "").strip().splitlines()[0] if (failure or "").strip() else ""
    line = re.sub(r"^(Timeout)(locator\.\w+)", r"Timed out waiting (\2)", line)
    line = re.sub(r"\x1b\[[0-9;]*m", "", line)
    return line[:200] or "it did not work"


# ── which page ───────────────────────────────────────────────────────────────

def _route_matches(pattern: str, route: str) -> bool:
    if pattern == route:
        return True
    rx = re.sub(r"\\\[[^\]]+\\\]", "[^/]+", re.escape(pattern))
    return re.fullmatch(rx, route) is not None


def page_for(doc: dict, output_dir: str | Path, failure: dict[str, Any]) -> tuple[dict | None, dict | None]:
    """The page (or phone screen) a failed step is on, and the step itself: the failing step's own route, or the last
    route the journey had visited before it."""
    if failure.get("target") == "page":
        route = str(failure.get("route") or failure.get("slug") or "")
        pages = [p for p in doc.get("pages") or [] if isinstance(p, dict)
                 and str(p.get("status") or "").upper() != "DEPRECATED"]
        page = next((p for p in pages if p.get("route") == route), None)
        return page, {"kind": "page", "name": failure.get("step")}
    name = "journeys.native.json" if failure.get("target") == "phone" else "journeys.json"
    try:
        spec = json.loads((Path(output_dir) / "journeys" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    journeys = spec.get("journeys", spec) if isinstance(spec, dict) else spec
    journey = next((j for j in journeys if isinstance(j, dict) and j.get("slug") == failure.get("slug")), None)
    if journey is None:
        return None, None
    steps = journey.get("steps") or []
    idx = next((i for i, s in enumerate(steps) if s.get("name") == failure.get("step")), None)
    if idx is None:
        return None, None
    # The step knows its own screen (every step a Blueprint flow makes is stamped with it).
    stamped = steps[idx].get("page")
    if stamped:
        own = next((p for p in doc.get("pages") or [] if isinstance(p, dict) and str(p.get("id")) == str(stamped)), None)
        if own is not None:
            return own, steps[idx]
    route = ""
    for s in reversed(steps[: idx + 1]):
        if s.get("route"):
            route = str(s["route"])
            break
    if not route:
        return None, steps[idx]
    pages = [p for p in doc.get("pages") or [] if isinstance(p, dict)
             and str(p.get("status") or "").upper() != "DEPRECATED"]
    page = next((p for p in pages if p.get("route") == route), None) or \
        next((p for p in pages if _route_matches(str(p.get("route") or ""), route)), None)
    if page is None and route.endswith("/"):
        # A journey that arrives on a record's page names where it is going, `/boards/`, without the record: the one
        # page with a record in its address under it. (Left to the last visited route it would be the page BEFORE it,
        # and the model would be asked to rewrite the wrong screen.)
        under = [p for p in pages if str(p.get("route") or "").startswith(route) and "[" in str(p.get("route") or "")]
        page = under[0] if len(under) == 1 else None
    return page, steps[idx]


def brief_for(failure: dict[str, Any], step: dict | None, labels: list[str] | None = None) -> str:
    """The ask sent to the model. `labels` are the buttons the screen has now: the page rules refuse a rewrite that takes a
    button away unless the ask says to RENAME it and names it, so a mismatch of names (the test presses "Update profile",
    the page says "Save profile") could never be fixed without being told it may be renamed."""
    if failure.get("target") == "page":
        found = [x for x in str(failure.get("failure") or "").splitlines() if x.strip()]
        text = ("This page was opened in a real browser and these things were found broken:" + NL
                + NL.join(f"- {x}" for x in found[:8])
                + NL + NL + "Fix every one of them so the page loads without errors and every control does its job. "
                  "Keep everything else as it is.")
        if labels:
            text += (NL + NL + "The buttons on this screen now are: " + ", ".join(f"“{x}”" for x in labels[:12])
                     + ". Do not remove any button.")
        return text
    did = {k: v for k, v in (step or {}).items() if k not in ("timeout_ms", "name")}
    text = (
        f"A person acting out the journey “{failure.get('name')}” could not do this step: "
        f"“{failure.get('step')}”.\n"
        f"What the test tried: {json.dumps(did, ensure_ascii=False)[:400]}\n"
        f"What it saw: {plain(str(failure.get('failure')))}\n\n"
        "Change this screen so the step works: whatever the test looks for must be on the screen, visible, with that "
        "exact name, and must do its job when pressed. Keep everything else as it is."
    )
    if labels:
        shown = ", ".join(f"“{s}”" for s in labels[:12])
        text += (
            f"\n\nThe buttons on this screen now are: {shown}. If one of them already does what the test needs under "
            "another name, RENAME that button to the name the test looks for (this is allowed) instead of adding a "
            "second one. Do not remove any other button."
        )
    return text


# ── the fix ──────────────────────────────────────────────────────────────────

def _section(target: str) -> str:
    return "nativeCode" if target == "phone" else "pageCode"        # a page-check failure is a website page


def _row(doc: dict, section: str, pid: str) -> dict | None:
    return next((r for r in doc.get(section) or [] if str(r.get("page")) == pid
                 and r.get("status") != "DEPRECATED"), None)


def web_labels(view: str) -> list[str]:
    """What the buttons of a website page are called, for the ask sent to the model. `_control_labels` reads the words inside a
    button, so it missed a button named only by its `aria-label` (the "Move to…" control, the very one a test wanted under another
    name) and listed an icon's class names as if they were a label ("mr-1 h-4 w-4"). A list that leaves out the button that
    already does the job gets a second one added beside it."""
    from services.blueprint.ui_engineer import _control_labels

    junk = re.compile(r"\b[a-z]{1,4}-(?:\d|\[)")             # class tokens: h-4, mr-1, w-[2px]
    out = [s for s in _control_labels(view) if not junk.search(s)]
    for s in re.findall(r"<button\b[^>]*?\baria-label=\"([^\"{}]{2,60})\"", view):
        if s not in out:
            out.append(s)
    return out


def native_labels(screen: str) -> list[str]:
    """What the buttons of a phone screen say: its forms' submit labels and the text inside its <Button>s."""
    out: list[str] = []
    for s in re.findall(r'submitLabel="([^"]{2,60})"', screen) + \
            [t.strip() for t in re.findall(r"<Button\b[^>]*>\s*([^<{]{2,60}?)\s*</Button>", screen)]:
        if s and s not in out:
            out.append(s)
    return out


#: What a fix run could not see in the ledger: calls whose rewrite did not compile are paid for and never recorded.
_UNRECORDED: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar("journey_fix_unrecorded", default=None)


def fix_one(svc: Any, app_root: str | Path, failure: dict[str, Any], client: Any, usage: Any = None) -> str | None:
    """Have the model rewrite the one page or screen the failure is on. Returns the page id changed, or None when it
    could not tell which page, the model's code did not compile, or there is nothing to rewrite."""
    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result
    from services.blueprint.ui_engineer import CompileError

    root = Path(app_root)
    if isinstance(client, dict):                 # one writer for the website, one for the phone app
        # A page-check finding ("page") is a website page: the website's writer. (It was looked up by its own name and found
        # nothing, so a page finding could never be fixed: KeyError, said as "the model could not be reached".)
        client = client["phone" if str(failure.get("target")) == "phone" else "web"]
    with svc.lock:
        doc = json.loads(json.dumps(svc.doc))
    page, step = page_for(doc, root, failure)      # the journeys are written into the app's own folder
    if page is None:
        return None
    pid = str(page.get("id"))
    section = _section(str(failure.get("target")))
    current = _row(doc, section, pid)
    if current is None:
        return None
    labels: list[str] = []
    if section == "pageCode":
        labels = web_labels(str(current.get("view") or ""))
    else:
        labels = native_labels(str(current.get("screen") or ""))
    brief = brief_for(failure, step, labels)
    project = str((doc.get("application") or {}).get("id", ""))
    try:
        if section == "pageCode":
            from services.blueprint.ui_engineer import compose_page
            body, spent = compose_page(doc, page, root, client, brief=brief, current=current)
            agent, node = "ui_engineer", "page_code"
        else:
            from services.blueprint.native_engineer import compose_screen
            from services.blueprint.native_projection import native_root
            body, spent = compose_screen(doc, page, native_root(getattr(svc, "output_dir", root)), client,
                                         brief=brief, current=current)
            agent, node = "native_engineer", "native_code"
    except CompileError as exc:
        logger.warning("[journey_fix] %s: the rewrite did not compile: %s", pid, exc)
        unrecorded = _UNRECORDED.get()
        if unrecorded is not None:
            unrecorded.append(FIRST_CALL_ESTIMATE_USD)     # the calls were made and paid for, and nothing recorded them
        return None
    for s in spent or []:
        u, elapsed = s if isinstance(s, tuple) else (s, 0.0)
        if usage is not None and u is not None:
            usage.record(node=node, agent=agent, usage=u, elapsed_s=elapsed, project=project)
    with svc.lock:
        apply_agent_result(svc, AgentResult(
            task_id=f"TASK-journey_fix-{pid}", agent=agent, confidence=0.9,
            proposals=[ArtifactProposal(section=section, natural_key=pid, body=body)]), commit=True)
        _project(svc, root, section)
    return pid


def _project(svc: Any, root: Path, section: str) -> None:
    if section == "pageCode":
        from services.blueprint.app_sdk import project_code_pages
        project_code_pages(svc.doc, root)
    else:
        from services.blueprint.native_projection import project_screens
        project_screens(svc.doc, getattr(svc, "output_dir", root))


def restore(svc: Any, root: Path, snapshot: dict[str, list[dict]], failure: dict[str, Any], pid: str) -> None:
    """Put a page back to the code it had before any fix was tried."""
    from services.blueprint.agent_contract import AgentResult, ArtifactProposal, apply_agent_result

    section = _section(str(failure.get("target")))
    row = next((r for r in snapshot.get(section) or [] if str(r.get("page")) == pid), None)
    if row is None:
        return
    keep = {k: v for k, v in row.items() if k not in ("status",)}
    with svc.lock:
        apply_agent_result(svc, AgentResult(
            task_id=f"TASK-journey_fix-{pid}-undo", agent="ui_engineer", confidence=0.9,
            proposals=[ArtifactProposal(section=section, natural_key=pid, body=keep)]), commit=True)
        _project(svc, root, section)


#: What a call is expected to cost before any has been made (a page rewrite was $0.02 to $0.20 in practice).
FIRST_CALL_ESTIMATE_USD = 0.15


def spent_since(app_id: Any, since_ts: float) -> float:
    """What this application's model calls have cost since `since_ts`, from the usage ledger.

    `app_id` is every name the spend may be recorded under: the application's folder (what a run's own scope records) and its
    Blueprint id (what a fix's calls record). They are the same for some apps and not for others, and a cap that read one of them
    read zero for the other."""
    from services import build_usage
    names = {str(a) for a in ([app_id] if isinstance(app_id, str) else list(app_id)) if a}
    total = 0.0
    for row in build_usage.read_ledger():
        try:
            if float(row.get("ts") or 0) > since_ts and str(row.get("project") or "") in names:
                total += build_usage._entry_cost(row)
        except (TypeError, ValueError):
            continue
    return total


def fix_failures(svc: Any, app_root: str | Path, failures: list[dict[str, Any]], client: Any, *,
                 rerun: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
                 emit: Callable[[str, dict], None] | None = None, usage: Any = None,
                 tries: int = MAX_TRIES, budget_usd: float = 0.0,
                 spent: Callable[[], float] | None = None) -> dict[str, Any]:
    """Fix the failures one at a time, re-run just those journeys (`rerun(failures)` returns the ones still failing),
    and go round again — at most `tries` times. What is still failing at the end is put back as it was.

    Returns {"fixed": [...], "left": [{..., "why": str}], "tries": int}."""
    root = Path(app_root)
    say = (lambda text: emit("message", {"text": text})) if emit else (lambda text: None)
    unrecorded: list[float] = []
    _UNRECORDED.set(unrecorded)
    if spent is not None:
        ledger = spent
        spent = lambda: ledger() + sum(unrecorded)           # noqa: E731 — the ledger, plus the calls it never saw
    with svc.lock:
        snapshot = {s: copy.deepcopy(svc.doc.get(s) or []) for s in ("pageCode", "nativeCode")}
    remaining = list(failures)
    touched: dict[tuple[str, str], str] = {}     # (target, slug) -> page id
    why: dict[tuple[str, str], str] = {}
    used = 0
    blocked = ""
    over = ""                      # the budget was reached: nothing more is asked of the model, what was changed is checked
    costs: list[float] = []        # what each rewrite cost, to see whether another fits
    for attempt in range(1, tries + 1):
        used = attempt
        changed = False
        if blocked or over:
            break
        for f in remaining:
            key = (str(f["target"]), str(f["slug"]))
            before = spent() if (budget_usd and spent) else 0.0
            if budget_usd and spent and before + (max(costs) if costs else FIRST_CALL_ESTIMATE_USD) > budget_usd:
                over = (f"I stopped at the budget for one fix (${budget_usd:.2f}; ${before:.2f} spent). "
                        "Nothing more was asked of the model.")
                for g in remaining:
                    why.setdefault((str(g["target"]), str(g["slug"])), "the fix budget was reached before it was tried again")
                break
            say(f"Fixing “{f['name']}” ({attempt} of {tries})…")
            try:
                pid = fix_one(svc, root, f, client, usage)
            except Exception as exc:  # noqa: BLE001 — one failure must not stop the rest
                logger.warning("[journey_fix] %s: %s", f.get("slug"), exc)
                pid = None
                if _no_credit(exc):
                    # Every other call would be refused the same way: stop, and say the real reason.
                    for g in remaining:
                        why[(str(g["target"]), str(g["slug"]))] = NO_CREDIT
                    blocked = NO_CREDIT
                    break
                why[key] = f"the model could not be reached ({type(exc).__name__})"
            if budget_usd and spent:
                costs.append(max(0.0, spent() - before))
            if pid:
                touched[key] = pid
                changed = True
            else:
                why.setdefault(key, "I could not work out which page it is on, or the rewrite did not compile")
        if blocked:
            break
        if over and not changed:
            break
        if not changed:
            # Nothing was rewritten this time, so running the journeys again would only repeat the last answer
            # (several minutes for the same result). Try the writer again, or stop when the tries are used.
            continue
        # Only what was rewritten is run again: a failure nothing was changed for would give the same answer.
        todo = [f for f in remaining if (str(f["target"]), str(f["slug"])) in touched]
        still = rerun(todo)
        still_keys = {(str(r["target"]), str(r["slug"])) for r in still}
        for f in still:
            k = (str(f["target"]), str(f["slug"]))
            if k not in touched:
                continue                          # never changed: the reason it was not is the true one
            from services.blueprint.verify_run import _plain as in_words
            why[k] = f"it still stops at “{f.get('step')}” — {in_words(str(f.get('failure')))}"
        remaining = [f for f in remaining
                     if (str(f["target"]), str(f["slug"])) in still_keys or (str(f["target"]), str(f["slug"])) not in touched]
        if not remaining or over:
            break
    fixed = [f for f in failures if (str(f["target"]), str(f["slug"])) not in
             {(str(r["target"]), str(r["slug"])) for r in remaining}]
    # TWO JOURNEYS CAN BE ON ONE PAGE. When one of them now passes and the other does not, putting the page back to what it was would
    # break the one that was just reported fixed (and leave the page unchecked). Such a page is left as the passing journey needs it.
    left_keys = {(str(r["target"]), str(r["slug"])) for r in remaining}
    held = {(_section(k[0]), pid) for k, pid in touched.items() if k not in left_keys}
    for f in remaining:
        key = (str(f["target"]), str(f["slug"]))
        if key in touched and (_section(key[0]), touched[key]) in held:
            why[key] = (why.get(key) or "") + " (that screen also carries the fix another journey now passes on, so I left it as it is)"
            continue
        if key in touched:
            try:
                restore(svc, root, snapshot, f, touched[key])
            except Exception as exc:  # noqa: BLE001 — said below, never hidden
                logger.warning("[journey_fix] %s: could not put the page back: %s", f.get("slug"), exc)
                why[key] = (why.get(key) or "") + " (I could not put that screen back; check it)"
    return {"fixed": fixed, "left": [{**f, "why": why.get((str(f["target"]), str(f["slug"])), "")} for f in remaining],
            "tries": used, "blocked": blocked,
            "over_budget": over, "spent": (spent() if (budget_usd and spent) else None)}


class AlreadyRunning(Exception):
    """A fix is already running for this application."""


@contextlib.contextmanager
def single_flight(output_dir: str | Path, *, stale_s: float = 45 * 60):
    """One fix at a time for an application, whichever worker the second request lands on: two runs would each load the Blueprint and
    call the model, the last writer would win, and each would count the other's spend. A file made with O_EXCL; one older than
    `stale_s` belongs to a run that died and is taken over."""
    path = Path(output_dir) / ".forge" / "verify" / "fix.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                continue
            if age < stale_s:
                raise AlreadyRunning(str(path)) from None
            try:
                path.unlink()
            except OSError:
                raise AlreadyRunning(str(path)) from None
    else:
        raise AlreadyRunning(str(path))
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        try:
            path.unlink()
        except OSError:
            pass


NO_CREDIT = "the model's account has no credit left"


def _no_credit(exc: Exception) -> bool:
    """The model service refused every call for want of credit (or a key): trying again, or the next journey, is refused the
    same way and costs time, so the fix stops at the first."""
    text = str(exc).lower()
    return any(s in text for s in (
        "credit balance is too low",             # Anthropic
        "insufficient balance",                  # Kimi / Moonshot: "suspended due to insufficient balance"
        "exceeded_current_quota", "insufficient_quota",
        "invalid x-api-key", "authentication_error", "incorrect api key"))


def said(outcome: dict[str, Any]) -> str:
    """What happened, in plain words."""
    if outcome.get("blocked"):
        return ("I could not fix anything: " + str(outcome["blocked"]) + ". The model refused the request, so nothing was "
                "changed and nothing was spent. Add credit to the model account (Plans & Billing) and say `Fix these` again.")
    fixed, left, tries = outcome.get("fixed") or [], outcome.get("left") or [], outcome.get("tries") or 0
    parts: list[str] = []
    if outcome.get("over_budget"):
        parts.append(str(outcome["over_budget"]))
    if fixed:
        parts.append("Fixed and checked again, now passing: " + ", ".join(f"“{f['name']}”" for f in fixed) + ".")
    for f in left:
        parts.append(f"Not fixed: “{f['name']}” — {f.get('why') or 'it still fails'}. "
                     "I put that screen back as it was.")
    if left:
        parts.append(f"I tried {tries} time{'s' if tries != 1 else ''}. Tell me what that step should do and I will try again.")
    if outcome.get("spent") is not None:
        parts.append(f"The model calls cost about ${float(outcome['spent']):.2f}.")
    return " ".join(parts) or "Nothing needed fixing."
