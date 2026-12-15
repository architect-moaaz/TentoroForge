"""Boot the app, run Playwright, parse results.

The harness assumes the app is already runnable (its dev server can start,
its DB is migrated + seeded). It doesn't try to reset state between runs
yet — the visual-product-search scan flow appends rows rather than
overwrites, so re-running is safe.

Return shape mirrors what the pipeline SSE stream expects: one dict per
journey, plus a top-level aggregate — easy to forward as a `journey_result`
event and easy to reduce to a strict/warn gate decision.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from services.proc_compat import tool


@dataclass
class JourneyResult:
    slug: str
    name: str
    status: str                    # "passed" | "failed" | "timedOut" | "skipped"
    duration_ms: int
    failure: str | None = None
    failing_step: str | None = None  # test.step name that raised
    artifacts: list[str] = field(default_factory=list)  # trace, video, screenshot paths
    # "desktop" | "mobile": the size this run of the journey was at. The same
    # journey is run at both, so a result without it is ambiguous.
    viewport: str | None = None


CREDS_FILE = ".test-credentials.json"
#: The signed-in sessions a run keeps, so each journey does not sign in again through the form (sign-in was 77% of a run's time).
SESSIONS_FILE = ".test-sessions.json"

#: What one journey may take at one size (sign-in alone may wait three minutes for a cold compile; a failing step waits and is
#: tried again), and what the whole run needs besides.
PER_JOURNEY_S = 240
BASE_S = 300
MAX_SUITE_S = 3 * 3600


def suite_timeout_s(journeys_dir: Path, target: str = "web") -> int:
    """How long the whole run may take. A fixed ten minutes cut off a run of four longer journeys at two sizes and threw
    every result away (taskMate, 2026-11-26): it is the journeys' number times the sizes they run at, plus the start."""
    name = "journeys.native.json" if target == "native" else "journeys.json"
    try:
        spec = json.loads((Path(journeys_dir) / name).read_text(encoding="utf-8"))
        journeys = spec.get("journeys", spec) if isinstance(spec, dict) else spec
        count = len([j for j in journeys if isinstance(j, dict)])
    except (OSError, ValueError):
        count = 0
    sizes = 1 if target == "native" else 2
    return int(min(MAX_SUITE_S, max(600, BASE_S + count * sizes * PER_JOURNEY_S)))


def _modules_dirs(cwd: Path) -> list[Path]:
    """The `node_modules` folders Playwright may be in: the repository's own (a checkout), and the one the platform's image
    puts it in (`FORGE_PLAYWRIGHT_MODULES`, `/opt/review-node/node_modules`: the image has no repository root)."""
    out: list[Path] = []
    own = os.environ.get("FORGE_PLAYWRIGHT_MODULES", "").strip()
    out.append(Path(cwd) / "node_modules")
    if own:
        out.append(Path(own))
    return out


def playwright_command(cwd: Path) -> tuple[list[str], bool]:
    """How to start Playwright, and whether that goes through the Windows command shell. Playwright's own program is run with
    Node directly when it is installed: `npx` is `npx.cmd` on Windows, and the shell it runs in rewrites some arguments (a `|`
    in a `--grep` was read as a pipe; a `^` escape did not survive either). Only when it is not found is `npx` used."""
    for mods in _modules_dirs(cwd):
        cli = mods / "playwright" / "cli.js"
        if cli.is_file():
            return [tool("node"), str(cli), "test"], False
    return [tool("npx"), "playwright", "test"], os.name == "nt"


def link_node_modules(journeys_dir: Path, cwd: Path) -> None:
    """Let the journeys' files find `@playwright/test` and `postgres`. They are imported from the app's `journeys` folder, and Node
    looks in every folder above it. On a checkout the repository's `node_modules` is above; in the platform's image there is no such
    folder, only `FORGE_PLAYWRIGHT_MODULES`, so it is linked in. (`NODE_PATH` is not enough: a dynamic `import("postgres")` ignores it.)
    A machine that already resolves them is left alone, and a link that cannot be made leaves the run as it was."""
    folder = Path(journeys_dir).resolve()
    if any((p / "node_modules" / "@playwright" / "test").exists() for p in [folder, *folder.parents]):
        return
    for mods in _modules_dirs(cwd):
        if (mods / "@playwright" / "test").exists() and os.name != "nt":
            try:
                (folder / "node_modules").symlink_to(mods, target_is_directory=True)
            except OSError:
                pass
            return


def grep_args(only: list[str], via_cmd: bool = False) -> list[str]:
    """Playwright's `--grep` for just these journeys. Run through the Windows command shell (`via_cmd`) a bare `|` is a PIPE:
    `a|b` ran `b` as a command ("The system cannot find the path specified") and cut Playwright's output, which then died at
    start with EPIPE (taskMate, 2026-11-27: two journeys fixed, two journeys could never be run again, and the old results
    file was read in their place)."""
    bar = "^|" if via_cmd else "|"
    return ["--grep", bar.join(re.escape(s) for s in only)]


def reset_test_credentials(app_root: Path | str) -> None:
    """Forget which emails a journey changed. Called when a fresh copy of the data is made: the old note describes a copy
    that is gone, and following it would sign in as someone the new copy does not have."""
    (Path(app_root) / "journeys" / CREDS_FILE).unlink(missing_ok=True)
    (Path(app_root) / "journeys" / SESSIONS_FILE).unlink(missing_ok=True)


@dataclass
class SuiteResult:
    ok: bool
    total: int
    passed: int
    failed: int
    duration_ms: int
    journeys: list[JourneyResult] = field(default_factory=list)
    error: str | None = None


def run_journey_suite(
    output_dir: Path | str,
    *,
    base_url: str = "http://localhost:3000",
    boot_check_url: str | None = None,
    boot_timeout_s: int = 30,
    playwright_cwd: Path | str | None = None,
    db_url: str | None = None,
    viewports: str | None = None,
    chromium: str | None = None,
    target: str = "web",
    frames_dir: Path | str | None = None,
    only: list[str] | None = None,
) -> SuiteResult:
    """Execute the emitted journeys against a running app.

    `only`: journey slugs. Just those run (a fix is proved by running the journeys that failed, not all of them).

    `frames_dir`: where the run leaves a live picture of the browser (`frame.jpg`, and `now.json`
    saying which step it is on). Left out, no picture is taken and the run costs what it did.

    Assumes the app is already listening at `base_url` — the pipeline
    is responsible for bringing it up (via start-all.sh or its own dev
    server). We check reachability then delegate to `npx playwright test`.

    `db_url` is the database the journeys' row-count checks read: the COPY the
    app under test is running on, never the person's own. `viewports` narrows the
    sizes ("desktop", "mobile", or both, desktop always first). `chromium` is a
    Chrome to use instead of the build Playwright expects; left out, an installed
    one is found when the expected build is missing (`installed_chromium`).
    """
    output_dir = Path(output_dir)
    journeys_dir = output_dir / "journeys"
    if not (journeys_dir / "driver.spec.ts").exists():
        return SuiteResult(
            ok=False, total=0, passed=0, failed=0, duration_ms=0,
            error="no driver.spec.ts — emitter didn't run",
        )

    # Boot check: don't waste 90s of Playwright timeout on an app that's
    # not up. A cheap curl-equivalent tells us fast.
    if not _wait_for_boot(boot_check_url or base_url, boot_timeout_s):
        return SuiteResult(
            ok=False, total=0, passed=0, failed=0, duration_ms=0,
            error=f"app not reachable at {base_url} after {boot_timeout_s}s",
        )

    # Open the pages first so the first journey does not pay for compiling them (see `warm_up`). FORGE_WARM_UP=0 turns it off.
    if os.environ.get("FORGE_WARM_UP", "1") != "0":
        try:
            warm_up(base_url, journeys_dir, "journeys.native.json" if target == "native" else "journeys.json", only=only)
        except Exception:  # noqa: BLE001 — never a reason to stop the run
            pass

    # Playwright runs from the repo root (that's where node_modules lives)
    # but points its config to <app>/journeys. Cleaner than dropping a
    # per-app node_modules symlink.
    cwd = Path(playwright_cwd) if playwright_cwd else Path(__file__).resolve().parents[3]

    extra = {"JOURNEY_BASE_URL": base_url}
    results_name = "results.json"
    if target == "native":
        # The phone app's screens: its own journey file and its own results, so the
        # web run's answers are not overwritten. A phone screen is run at phone size only.
        extra["JOURNEY_FILE"] = "journeys.native.json"
        results_name = "results.native.json"
        extra["JOURNEY_RESULTS"] = results_name
        viewports = "mobile"
        stale = journeys_dir / results_name
        if stale.exists():
            stale.unlink()
    # THE LAST RUN'S ANSWERS ARE NOT THIS RUN'S. When a run wrote no results (a filter that matched nothing, Playwright dying
    # at start) the old file was read as if it were new: a fix looked like it had changed nothing, and a broken journey could
    # look fixed. Gone first, a run that produces nothing says so (`_parse_results`).
    (journeys_dir / results_name).unlink(missing_ok=True)
    if db_url:
        extra["JOURNEY_DB_URL"] = db_url
    if viewports:
        extra["JOURNEY_VIEWPORTS"] = viewports
    if frames_dir:
        extra["JOURNEY_FRAMES_DIR"] = str(frames_dir)
    # Where a run notes an email a journey changed for the signed-in person (see the driver's `rememberEmail`). It
    # describes the COPY of the data, which the website's and the phone app's journeys share: whoever made the copy
    # clears it (`reset_test_credentials`), not each run.
    extra["JOURNEY_CREDS_FILE"] = str(journeys_dir / CREDS_FILE)
    if target != "native":
        # The website keeps its session in a cookie, so a saved one can be handed to the next journey. A phone app may
        # keep its own sign-in state in the page, which a cookie does not carry: it signs in through the form.
        extra["JOURNEY_SESSION_FILE"] = str(journeys_dir / SESSIONS_FILE)
    if os.environ.get("JOURNEY_HEADED") == "1":
        extra["JOURNEY_HEADED"] = "1"   # the filtered toolchain env would drop it
    chrome = chromium or installed_chromium(cwd)
    if chrome:
        extra["JOURNEY_CHROMIUM"] = chrome

    link_node_modules(journeys_dir, cwd)
    pw_cmd, via_cmd = playwright_command(cwd)
    started = time.monotonic()
    proc = subprocess.run(
        [
            *pw_cmd,
            "--config", str(journeys_dir / "playwright.config.ts"),
            *(grep_args(only, via_cmd) if only else []),
        ],
        cwd=cwd,
        env={**_env(), **extra},
        capture_output=True,
        text=True,
        timeout=suite_timeout_s(journeys_dir, target),
    )
    duration_ms = int((time.monotonic() - started) * 1000)

    return _parse_results(journeys_dir, duration_ms, proc.stdout, proc.stderr, proc.returncode, results_name)


# ── helpers ────────────────────────────────────────────────────────────────

def installed_chromium(playwright_cwd: Path | str) -> str | None:
    """A Chrome that is installed, when the build Playwright expects is not.

    Playwright pins one Chromium revision per release and refuses to start without
    it ("Executable doesn't exist ... run npx playwright install"). On Gather's
    machine the root Playwright wanted 1217 and only 1140, 1148 and 1208 were
    there, so no journey could open a browser. If the expected build is present
    this returns None and Playwright uses its own; otherwise the newest installed
    revision's executable, or None when there is none.
    """
    import os
    import sys

    cwd = Path(playwright_cwd)
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if root in ("0", ""):
        if sys.platform == "win32":
            root = str(Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ms-playwright")
        elif sys.platform == "darwin":
            root = str(Path.home() / "Library/Caches/ms-playwright")
        else:
            root = str(Path.home() / ".cache/ms-playwright")
    browsers = Path(root)
    if not browsers.is_dir():
        return None

    expected = None
    try:
        spec = json.loads((cwd / "node_modules/playwright-core/browsers.json").read_text(encoding="utf-8"))
        expected = next((b.get("revision") for b in spec.get("browsers", []) if b.get("name") == "chromium"), None)
    except (OSError, ValueError):
        pass
    if expected and (browsers / f"chromium-{expected}").is_dir():
        return None  # the build Playwright wants is there: let it use its own

    executables = (
        "chrome-win64/chrome.exe", "chrome-win/chrome.exe",
        "chrome-mac-arm64/Chromium.app/Contents/MacOS/Chromium",
        "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        "chrome-linux/chrome",
    )
    found: list[tuple[int, str]] = []
    for d in browsers.glob("chromium-*"):
        suffix = d.name.split("-", 1)[1]
        if not suffix.isdigit():
            continue  # chromium_headless_shell-*, chromium-tip-of-tree, ...
        for rel in executables:
            if (d / rel).is_file():
                found.append((int(suffix), str(d / rel)))
                break
    return max(found)[1] if found else None


def _env() -> dict[str, str]:
    """Only what a toolchain needs: the journeys drive the app's own pages."""
    from preview import app_env
    return app_env("/nonexistent")


#: Pages a journey never reaches without an id in the address cannot be opened here (`/boards/...`, `/orders/[id]`).
_NOT_WARMABLE = re.compile(r"[\[\]:*]|\.\.\.|/$")
#: A cold page takes 10 to 60 seconds, and a busy computer more: 120 was used up before the last page (2026-12-02).
WARM_TOTAL_S = 300


def warm_up(base_url: str, journeys_dir: Path, journeys_file: str = "journeys.json",
            only: list[str] | None = None) -> dict[str, Any]:
    """Open every page the journeys visit BEFORE they start, so the app has compiled them.

    A dev server compiles a page the first time it is asked for it (10 to 60 seconds), and a journey that is the first to ask
    waits through it: a click lands before the page is ready, a step times out, and the retry (and its own wait) pays for it.
    Here one sign-in over plain HTTP and one request per page pay that cost once, up front, where nothing is being timed.
    A phone app is the same with its bundle: the page names it and it is fetched. Nothing here can fail a run: a page that
    does not open is simply left for the journey to meet, as it would have been.

    `only`: when just some journeys are to run, only THEIR pages are opened. Opening every journey's pages spent the whole budget on
    pages nobody was about to use, and the one chosen (taskMate's /account, 2026-12-02) was met cold: its first try ran out of time
    at 369 seconds, had already saved the change, and the retry then judged the app by data the first try had changed."""
    import urllib.parse
    import urllib.request
    from http.cookiejar import CookieJar

    started = time.monotonic()
    out: dict[str, Any] = {"pages": 0, "seconds": 0.0}
    try:
        spec = json.loads((Path(journeys_dir) / journeys_file).read_text(encoding="utf-8"))
        journeys = [j for j in (spec.get("journeys", spec) if isinstance(spec, dict) else spec) if isinstance(j, dict)]
    except (OSError, ValueError):
        return out
    routes: list[str] = []
    login: dict[str, str] | None = None
    chosen = {str(s) for s in only or []}
    for j in journeys:
        if chosen and str(j.get("slug")) not in chosen:
            continue
        for s in j.get("steps", []):
            if login is None and s.get("kind") == "login_as" and s.get("email") and s.get("password"):
                login = {"email": s["email"], "password": s["password"]}
            r = s.get("route")
            if isinstance(r, str) and r.startswith("/") and not _NOT_WARMABLE.search(r) and r not in routes:
                routes.append(r)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    base = base_url.rstrip("/")

    def get(path: str, data: bytes | None = None, timeout: int = 120) -> str:
        left = WARM_TOTAL_S - (time.monotonic() - started)
        if left <= 1:
            raise TimeoutError("warm-up time is used up")
        with opener.open(urllib.request.Request(base + path, data=data), timeout=min(timeout, left)) as resp:
            return resp.read().decode("utf-8", "replace")

    if login:
        try:
            token = json.loads(get("/api/auth/csrf")).get("csrfToken", "")
            form = urllib.parse.urlencode({"csrfToken": token, "json": "true", **login}).encode()
            get("/api/auth/callback/credentials", data=form)
        except Exception:  # noqa: BLE001 — a sign-in that does not work here is the journey's to report
            pass
    for path in ["/login", *routes] if journeys_file != "journeys.native.json" else ["/"]:
        try:
            html = get(path)
            out["pages"] += 1
            for src in re.findall(r"""<script[^>]+src=["']([^"']+\.bundle[^"']*)["']""", html)[:1]:
                get(src if src.startswith("/") else "/" + src, timeout=240)
        except Exception:  # noqa: BLE001
            continue
    out["seconds"] = round(time.monotonic() - started, 1)
    return out


def _wait_for_boot(url: str, timeout_s: int) -> bool:
    import urllib.request
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:
            time.sleep(1)
    # Even a 401/500 counts as reachable — we're testing "app is up", not
    # "app is healthy on the home route". Try once more with the raw
    # socket path.
    from urllib.parse import urlsplit
    from socket import create_connection
    parts = urlsplit(url)
    host = parts.hostname or "localhost"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        with create_connection((host, port), timeout=2):
            return True
    except Exception:
        return False


def _parse_results(
    journeys_dir: Path,
    duration_ms: int,
    stdout: str,
    stderr: str,
    returncode: int,
    results_name: str = "results.json",
) -> SuiteResult:
    """Playwright's JSON reporter writes into `results.json` (the phone app's:
    `results.native.json`) in the config directory. Read that; fall back to stdout
    parsing if the file's missing (usually means Playwright crashed before writing)."""
    results_path = journeys_dir / results_name
    if not results_path.exists():
        return SuiteResult(
            ok=False, total=0, passed=0, failed=0, duration_ms=duration_ms,
            error=f"no {results_name} — playwright likely failed to start.\n"
                  f"stdout tail:\n{stdout[-1500:]}\nstderr tail:\n{stderr[-3000:]}",
        )

    try:
        report = json.loads(results_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return SuiteResult(
            ok=False, total=0, passed=0, failed=0, duration_ms=duration_ms,
            error=f"results.json unparseable: {exc}",
        )

    journeys: list[JourneyResult] = []
    for suite in report.get("suites", []):
        _walk_suite(suite, journeys)

    passed = sum(1 for j in journeys if j.status == "passed")
    failed = sum(1 for j in journeys if j.status != "passed")
    return SuiteResult(
        ok=(returncode == 0 and failed == 0),
        total=len(journeys),
        passed=passed,
        failed=failed,
        duration_ms=duration_ms,
        journeys=journeys,
    )


def _walk_suite(suite: dict[str, Any], out: list[JourneyResult]) -> None:
    for spec in suite.get("specs", []) or []:
        for t in spec.get("tests", []) or []:
            for r in t.get("results", []) or []:
                title: str = spec.get("title") or "(untitled)"
                slug = title.split("·")[0].strip() if "·" in title else title
                name = title.split("·", 1)[1].strip() if "·" in title else title
                failure = None
                failing_step = None
                if r.get("status") != "passed":
                    errs = r.get("errors") or []
                    if errs:
                        failure = errs[0].get("message") or str(errs[0])
                    # Playwright writes step-level info here — dig for the
                    # innermost failing step so the diagnosis lines up with
                    # the JourneySpec vocabulary, not raw stack frames.
                    for st in _walk_steps(r.get("steps") or []):
                        if st.get("error"):
                            failing_step = st.get("title")
                            break
                artifacts = [
                    a.get("path") for a in (r.get("attachments") or [])
                    if isinstance(a, dict) and a.get("path")
                ]
                out.append(JourneyResult(
                    slug=slug,
                    name=name,
                    status=r.get("status", "unknown"),
                    duration_ms=int(r.get("duration") or 0),
                    failure=failure,
                    failing_step=failing_step,
                    artifacts=artifacts,
                    viewport=t.get("projectName") or None,
                ))
    for child in suite.get("suites", []) or []:
        _walk_suite(child, out)


def _walk_steps(steps: list[dict[str, Any]]):
    for s in steps:
        yield s
        for child in _walk_steps(s.get("steps") or []):
            yield child


def ensure_playwright(cwd: Path) -> bool:
    """Verify Playwright + browser binaries are installed. Cheap check."""
    if not (cwd / "node_modules" / "@playwright" / "test").exists():
        return False
    return shutil.which("npx") is not None
