"""A freshly built app could not be started on Windows: `start.sh` was written through `write_text`, which turns every
newline into CR+LF there, and bash stopped on the first line ("$'\r': command not found"). Verify & fix on a new
app said "I couldn't start the app to check it" before it had checked anything."""
from __future__ import annotations

from services import runtime_injector


def test_the_startup_script_has_no_carriage_returns(tmp_path):
    runtime_injector._generate_startup_script(tmp_path)

    raw = (tmp_path / "start.sh").read_bytes()
    assert raw.startswith(b"#!/usr/bin/env bash\n")
    assert b"\r" not in raw


# ── which bash runs it ─────────────────────────────────────────────────────────────────────────
# A bare "bash" on Windows is System32's WSL launcher, which has no Docker: the first app whose
# database was not already up (a NEW one) could not be started by Verify & fix.

def test_a_windows_run_never_takes_the_wsl_launcher_for_bash(tmp_path, monkeypatch):
    import os

    from services import proc_compat

    git = tmp_path / "Git"
    (git / "cmd").mkdir(parents=True)
    (git / "bin").mkdir()
    (git / "cmd" / "git.exe").write_text("", encoding="utf-8")
    (git / "bin" / "bash.exe").write_text("", encoding="utf-8")
    wsl = tmp_path / "Windows" / "System32" / "bash.exe"
    wsl.parent.mkdir(parents=True)
    wsl.write_text("", encoding="utf-8")

    monkeypatch.setattr(proc_compat, "IS_WINDOWS", True)
    which = {"git": str(git / "cmd" / "git.exe"), "bash": str(wsl)}
    monkeypatch.setattr(proc_compat.shutil, "which", lambda name: which.get(name))
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(tmp_path / "nowhere"))

    assert proc_compat.bash() == str(git / "bin" / "bash.exe")
    which["git"] = None                                         # no Git to find: the launcher is still not taken
    assert proc_compat.bash() == "bash"
    monkeypatch.setattr(proc_compat, "IS_WINDOWS", False)
    assert proc_compat.bash() == "bash"


def test_every_script_that_boots_an_apps_database_asks_for_that_bash():
    import inspect

    from routers import app_actions
    from services import seed_smoke, validate_harness
    from services.blueprint import page_review

    for module in (page_review, seed_smoke, validate_harness, app_actions):
        assert 'bash()' in inspect.getsource(module) and '["bash"' not in inspect.getsource(module), module.__name__
