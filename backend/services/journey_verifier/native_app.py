"""The phone app's screens, drawn in a browser against the application's real server.

The editor's phone picture (`services.phone_preview`) answers every request with sample
data inside the page, so nothing is read or written: a journey that signs in and counts
rows has nothing to count there. This is the other thing: the Expo project's own web build
(`expo start --web`, the screens drawn by react-native-web) with its server address set to
the application under test, which runs on a copy of the data.

A browser lets a page call only its own origin, and the screens and the server are two
programs on two ports. `scripts/native_proxy.cjs` puts one address in front of both
(`/api/…` to the server, everything else to the screens), and the screens are built to
call that address.

`NativeApp` starts both and stops both, so a run leaves nothing behind.
"""
from __future__ import annotations

import logging
import re
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from services.proc_compat import group_kwargs, kill_group, tool
from services.phone_env import phone_env

logger = logging.getLogger(__name__)

_PROXY = Path(__file__).resolve().parents[2] / "scripts" / "native_proxy.cjs"


def write_native_journeys(output_dir: str | Path, app_root: str | Path) -> Path | None:
    """Write `journeys/journeys.native.json` into the web app's folder when the Blueprint's app
    has phone screens (`mobile.native.enabled`) and flows to walk; None otherwise.

    Called when the app is built (right after the phone project is written): the Blueprint is
    read from `<output_dir>/.forge/blueprint/current.json`, where the build has just saved it.
    Verify & fix writes it again at each run, so the file is never older than the Blueprint.
    """
    from services.journey_verifier.emitter import emit, spec_file
    from services.journey_verifier.extractor import extract
    from services.phone_preview import native_enabled

    if not native_enabled(output_dir):
        return None
    spec = extract(app_root, target="native")
    if not spec.journeys:
        return None
    return emit(spec, app_root) / spec_file("native")


class NativeUnavailable(Exception):
    """A sentence the report shows: why the phone screens could not be drawn."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _up(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:  # noqa: BLE001
        return False


def ensure_packages(native_root: str | Path, *, timeout_s: int = 1500) -> None:
    """The phone project's packages and the three libraries that draw its screens in a browser
    (`react-native-web`, `react-dom`, `@expo/metro-runtime`), installed when they are not there.

    A phone app that was never built with Expo on this machine has no `node_modules`; running
    its screens needs them, so they are installed once into the project's own folder (about
    three minutes the first time, nothing after). The web libraries go in with `--no-save`: they
    are for drawing the screens in a browser and are not something the app's own build needs, so
    its `package.json` stays as it is. Raises `NativeUnavailable` with the reason when it cannot
    (no npm, no network).
    """
    from services.phone_preview import WEB_PACKAGES, _web_specs

    root = Path(native_root)
    modules = root / "node_modules"
    npm = tool("npm")

    def run(args: list[str], what: str) -> None:
        logger.info("[native] %s in %s", what, root)
        try:
            # THE PROJECT'S OWN ENVIRONMENT, never the platform's: a package's install script runs here, with whatever it is given
            # (PR #28: the platform's DATABASE_URL, SECRET_KEY and model keys must not reach code a project controls).
            proc = subprocess.run([npm, *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout_s, stdin=subprocess.DEVNULL, env=phone_env(root))
        except (OSError, subprocess.SubprocessError) as exc:
            raise NativeUnavailable(f"The phone app's packages could not be installed ({what}: {type(exc).__name__}).") from exc
        if proc.returncode != 0:
            tail = " ".join((proc.stderr or proc.stdout or "").split())[-160:]
            raise NativeUnavailable(f"The phone app's packages could not be installed ({what} failed: {tail}).")

    if not modules.is_dir():
        run(["install", "--no-audit", "--no-fund", "--loglevel", "error"], "installing the packages")
    missing = [p for p in WEB_PACKAGES if not (modules / p).is_dir()]
    if missing:
        run(["install", "--no-save", "--no-audit", "--no-fund", "--loglevel", "error", *_web_specs(modules, missing)],
            "adding the web libraries")


class NativeApp:
    """`with NativeApp(native_dir, server_base) as base:` — `base` is the address to open."""

    def __init__(self, native_dir: str | Path, server_base: str, *, boot_timeout_s: int = 240):
        self.root = Path(native_dir)
        self.server = urlparse(server_base)
        self.boot_timeout_s = boot_timeout_s
        self._procs: list[subprocess.Popen] = []
        self.base = ""

    def __enter__(self) -> str:
        if not (self.root / "package.json").is_file() or not (self.root / "app").is_dir():
            raise NativeUnavailable("The app has no phone screens to open.")
        ensure_packages(self.root)
        metro, front = _free_port(), _free_port()
        self.base = f"http://localhost:{front}"
        try:
            self._start_metro(metro)
            self._start_proxy(front, metro)
            self._wait_for_screens(metro)
            self._warm_up()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self.base

    def __exit__(self, *exc: Any) -> bool:
        for proc in reversed(self._procs):
            try:
                kill_group(proc, force=True)
            except Exception:  # noqa: BLE001 — best effort; a leftover is reported by the caller's checks
                logger.warning("[native] could not stop pid %s", getattr(proc, "pid", "?"))
        self._procs.clear()
        return False

    # ── the parts ──────────────────────────────────────────────────────────

    def _start_metro(self, port: int) -> None:
        # The project's own environment (`phone_env`), not the platform's: Metro runs the project's `app.config.js` and Expo's routes.
        env = {k: v for k, v in phone_env(self.root).items() if k != "CI"}   # a set CI turns file watching off
        env.update({"EXPO_OFFLINE": "1", "BROWSER": "none", "EXPO_NO_TELEMETRY": "1",
                    "EXPO_PUBLIC_APP_URL": self.base})
        self._procs.append(subprocess.Popen(
            [tool("npx"), "expo", "start", "--web", "--port", str(port)],
            cwd=self.root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, **group_kwargs(),
        ))

    def _start_proxy(self, port: int, metro: int) -> None:
        host = f"{self.server.hostname}:{self.server.port or 80}"
        self._procs.append(subprocess.Popen(
            [tool("node"), str(_PROXY), str(port), f"127.0.0.1:{metro}", host],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=phone_env(self.root), **group_kwargs(),
        ))

    def _wait_for_screens(self, metro: int) -> None:
        deadline = time.monotonic() + self.boot_timeout_s
        while time.monotonic() < deadline:
            if any(p.poll() is not None for p in self._procs):
                raise NativeUnavailable("The phone app's web server stopped as it started.")
            if _up(f"http://127.0.0.1:{metro}/") and _up(self.base + "/"):
                return
            time.sleep(2)
        raise NativeUnavailable(f"The phone app's web build did not come up in {self.boot_timeout_s}s.")

    def _warm_up(self) -> None:
        """The first request for the bundle builds it (about ten seconds, more on a slow machine):
        ask for it now, so a journey's sign-in is not the thing that waits."""
        try:
            with urllib.request.urlopen(self.base + "/", timeout=30) as r:
                page = r.read().decode("utf-8", "replace")
            for src in re.findall(r'<script[^>]+src="([^"]+)"', page)[:1]:
                urllib.request.urlopen(self.base + src, timeout=240).read(1)
        except Exception as exc:  # noqa: BLE001 — the journeys will say so if it matters
            logger.warning("[native] warm-up did not finish: %s", exc)
