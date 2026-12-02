"""Child processes that behave the same on Windows as on POSIX.

Three things differ and each one failed a build on a Windows host:

* ``npm`` / ``npx`` are ``.cmd`` shims there. ``subprocess`` does no PATHEXT lookup
  without ``shell=True``, so a bare ``"npx"`` raised ``FileNotFoundError: [WinError 2]``
  — :func:`tool` resolves the real file.
* ``start_new_session`` does not exist; the equivalent is a new process group —
  :func:`group_kwargs`.
* ``os.killpg`` / ``os.getpgid`` / ``signal.SIGKILL`` do not exist, and ending the
  ``npm`` shim leaves its ``node`` children holding the output pipe open —
  :func:`kill_group` ends the whole tree (``taskkill /T``).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
from typing import Any

IS_WINDOWS = os.name == "nt"


def tool(name: str) -> str:
    """The executable to run for ``name`` (``npm`` -> ``...\\npm.cmd`` on Windows)."""
    return shutil.which(name) or name


def bash() -> str:
    """The bash to run a shell script with.

    On Windows a bare ``"bash"`` is found by ``CreateProcess`` in System32 before anywhere on PATH, and
    that is the WSL launcher: it has no Docker, so ``start.sh`` of a NEW app (the first thing that runs it:
    an app whose database is already up never does) failed with "docker could not be found in this WSL 2
    distro". Git's bash is the one that runs these scripts, so it is looked for first, and a WSL or Store
    launcher is never taken. Anywhere else it is just ``bash``.
    """
    if not IS_WINDOWS:
        return "bash"
    candidates: list[str] = []
    git = shutil.which("git")
    if git:
        root = os.path.dirname(os.path.dirname(os.path.realpath(git)))
        candidates += [os.path.join(root, "bin", "bash.exe"), os.path.join(root, "usr", "bin", "bash.exe")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [os.path.join(base, "Git", "bin", "bash.exe"), os.path.join(base, "Programs", "Git", "bin", "bash.exe")]
    found = shutil.which("bash")
    if found and not _is_wsl_launcher(found):
        candidates.append(found)
    return next((c for c in candidates if os.path.isfile(c) and not _is_wsl_launcher(c)), "bash")


def _is_wsl_launcher(path: str) -> bool:
    low = os.path.normcase(os.path.realpath(path)).lower()        # normcase lowercases on Windows only; the check is the same anywhere
    return (os.sep + "system32" + os.sep) in low or (os.sep + "windowsapps" + os.sep) in low


def resolve(argv: list[str]) -> list[str]:
    """``argv`` with its program resolved."""
    return [tool(argv[0]), *argv[1:]] if argv else argv


def group_kwargs() -> dict[str, Any]:
    """``Popen`` keywords that make the child the leader of its own group, so the
    whole tree it starts can be ended together."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_group(proc: subprocess.Popen, *, force: bool = False) -> None:
    """End ``proc`` and everything it started. Never raises: a process that is
    already gone is the goal."""
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL if force else signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError, subprocess.SubprocessError):
        try:
            proc.kill() if force or IS_WINDOWS else proc.terminate()
        except OSError:
            pass
