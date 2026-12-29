"""The journeys could not open a browser through the platform's own runner on a
machine whose Chrome is not the exact build the installed Playwright pins:
Playwright 1.59 wants chromium-1217; Gather's machine had 1140, 1148 and 1208.
And the run knew nothing of the database copy it should read row counts from.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.journey_verifier import harness
from services.journey_verifier.emitter import PLAYWRIGHT_CONFIG_TS as CONFIG


def _playwright(tmp_path: Path, expects: int) -> Path:
    core = tmp_path / "repo" / "node_modules" / "playwright-core"
    core.mkdir(parents=True)
    (core / "browsers.json").write_text(json.dumps(
        {"browsers": [{"name": "chromium", "revision": str(expects)}, {"name": "firefox", "revision": "9"}]}))
    return tmp_path / "repo"


def _browsers(tmp_path: Path, monkeypatch, revisions: dict[str, str | None]) -> Path:
    root = tmp_path / "ms-playwright"
    for name, exe in revisions.items():
        d = root / name
        d.mkdir(parents=True)
        if exe:
            (d / exe).parent.mkdir(parents=True, exist_ok=True)
            (d / exe).write_text("")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(root))
    return root


EXE = "chrome-win64/chrome.exe"


def test_the_build_playwright_expects_is_left_to_playwright(tmp_path, monkeypatch):
    repo = _playwright(tmp_path, 1217)
    _browsers(tmp_path, monkeypatch, {"chromium-1217": EXE, "chromium-1208": EXE})

    assert harness.installed_chromium(repo) is None


def test_when_it_is_missing_the_newest_installed_chrome_is_used(tmp_path, monkeypatch):
    repo = _playwright(tmp_path, 1217)
    root = _browsers(tmp_path, monkeypatch, {"chromium-1140": EXE, "chromium-1208": EXE, "chromium-1148": EXE})

    assert harness.installed_chromium(repo) == str(root / "chromium-1208" / EXE)


def test_a_headless_shell_or_an_empty_build_is_not_a_chrome_to_use(tmp_path, monkeypatch):
    repo = _playwright(tmp_path, 1217)
    root = _browsers(tmp_path, monkeypatch, {
        "chromium_headless_shell-1208": "chrome-win/headless_shell.exe",   # not a full Chrome
        "chromium-1300": None,                                              # a folder with no executable
        "chromium-1140": EXE,
    })

    assert harness.installed_chromium(repo) == str(root / "chromium-1140" / EXE)


def test_no_installed_chrome_is_none_not_a_crash(tmp_path, monkeypatch):
    repo = _playwright(tmp_path, 1217)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "nothing-here"))

    assert harness.installed_chromium(repo) is None


def test_the_run_is_given_the_database_copy_the_sizes_and_the_chrome(tmp_path, monkeypatch):
    journeys = tmp_path / "journeys"
    journeys.mkdir()
    (journeys / "driver.spec.ts").write_text("// x", encoding="utf-8")
    seen = {}
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness, "_env", lambda: {"PATH": "x"})
    monkeypatch.setattr(harness, "installed_chromium", lambda cwd: "C:/chrome/chrome.exe")
    monkeypatch.setattr(harness.check_browsers, "run",
                        lambda argv, **kw: seen.update(env=kw["env"]) or SimpleNamespace(stdout="", stderr="", returncode=1))

    harness.run_journey_suite(tmp_path, base_url="http://127.0.0.1:5000",
                              db_url="postgres://u:p@h/app_review_ab12", viewports="desktop")

    env = seen["env"]
    assert env["JOURNEY_BASE_URL"] == "http://127.0.0.1:5000"
    assert env["JOURNEY_DB_URL"] == "postgres://u:p@h/app_review_ab12"   # the copy, never the person's own
    assert env["JOURNEY_VIEWPORTS"] == "desktop"
    assert env["JOURNEY_CHROMIUM"] == "C:/chrome/chrome.exe"


def test_an_explicit_chrome_beats_the_one_that_was_found(tmp_path, monkeypatch):
    journeys = tmp_path / "journeys"
    journeys.mkdir()
    (journeys / "driver.spec.ts").write_text("// x", encoding="utf-8")
    seen = {}
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness, "_env", lambda: {})
    monkeypatch.setattr(harness, "installed_chromium", lambda cwd: "found")
    monkeypatch.setattr(harness.check_browsers, "run",
                        lambda argv, **kw: seen.update(env=kw["env"]) or SimpleNamespace(stdout="", stderr="", returncode=1))

    harness.run_journey_suite(tmp_path, chromium="mine")

    assert seen["env"]["JOURNEY_CHROMIUM"] == "mine"
    assert "JOURNEY_DB_URL" not in seen["env"]      # nothing asked for, nothing set


def test_the_generated_config_reads_the_chrome_from_the_environment():
    assert "executablePath: process.env.JOURNEY_CHROMIUM || undefined" in CONFIG
