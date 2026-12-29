"""The first real run of the journey tests (Gather, 8a74dt4a, on Windows) stopped
at four things that were the test's fault, not the app's. Each is pinned here.

* the emit crashed encoding the driver (a code page, not UTF-8);
* the runner started a bare ``npx`` (``WinError 2`` — it is ``npx.cmd`` there);
* the smoke journey signed in as ``test@test.com``, which no seed creates;
* the start script's free-port check called every port free without ``lsof``/``nc``.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from services.journey_verifier import harness
from services.journey_verifier.emitter import DRIVER_SPEC_TS, emit
from services.journey_verifier.extractor import extract
from services.journey_verifier.spec import JourneySpec


def test_the_driver_is_written_as_utf8_whatever_the_machines_code_page(tmp_path):
    emit(JourneySpec(app_slug="x", archetype="unknown"), tmp_path)

    written = (tmp_path / "journeys" / "driver.spec.ts").read_bytes()
    # Decoding as UTF-8 is the point; Windows also writes \r\n for \n.
    assert written.decode("utf-8").replace("\r\n", "\n") == DRIVER_SPEC_TS
    # The characters that cannot be encoded in cp1252 are really in it.
    assert any(ord(c) > 255 for c in DRIVER_SPEC_TS)


def test_the_runner_starts_the_resolved_npx_not_a_bare_name(tmp_path, monkeypatch):
    journeys = tmp_path / "journeys"
    journeys.mkdir()
    (journeys / "driver.spec.ts").write_text("// x", encoding="utf-8")
    seen: dict = {}

    monkeypatch.setattr(harness, "tool", lambda name: f"C:/node/{name}.cmd")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness, "_env", lambda: {})

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return SimpleNamespace(stdout="", stderr="", returncode=1)

    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    harness.run_journey_suite(tmp_path, base_url="http://localhost:3000")

    # Resolved, never a bare name (a bare "npx" raises WinError 2): Playwright's own program under Node when it is
    # installed, `npx` otherwise.
    assert seen["argv"][0] in ("C:/node/node.cmd", "C:/node/npx.cmd")


def _app(tmp_path: Path, *, env: str | None = None, seed: str | None = None) -> Path:
    app = tmp_path / "app"
    (app / "src" / "db").mkdir(parents=True)
    if seed is not None:
        (app / "src" / "db" / "seed.ts").write_text(seed, encoding="utf-8")
    if env is not None:
        (app / ".env.local").write_text(env, encoding="utf-8")
    return app


_SEED = (
    'const ADMIN_EMAIL = process.env.SEED_ADMIN_EMAIL || "boss@gather.test";\n'
    'const ADMIN_PASSWORD = process.env.SEED_ADMIN_PASSWORD || "s3cret-pass";\n'
)


def _logins(spec: JourneySpec) -> set[tuple[str, str]]:
    return {(s.email, s.password) for j in spec.journeys for s in j.steps if s.kind == "login_as"}


def test_the_journey_signs_in_as_the_user_the_seed_creates(tmp_path):
    spec = extract(_app(tmp_path, seed=_SEED))

    assert spec.seed_users == [{"email": "boss@gather.test", "password": "s3cret-pass", "role": "admin"}]
    assert _logins(spec) == {("boss@gather.test", "s3cret-pass")}  # not test@test.com


def test_an_environment_setting_beats_the_seeds_default(tmp_path):
    env = 'SEED_ADMIN_EMAIL="ops@gather.test"\nSEED_ADMIN_PASSWORD=from-env\n'
    spec = extract(_app(tmp_path, env=env, seed=_SEED))

    assert _logins(spec) == {("ops@gather.test", "from-env")}


def test_an_app_whose_seed_cannot_be_read_keeps_the_platform_default(tmp_path):
    spec = extract(_app(tmp_path))

    assert spec.seed_users[0]["email"] == "admin@example.com"
    assert _logins(spec) == {("admin@example.com", "admin1234")}
    json.dumps(spec.to_dict())  # still serialisable


def test_the_start_script_can_tell_a_port_is_taken_without_lsof_or_nc(tmp_path):
    import shutil
    import socket
    import subprocess

    import pytest

    from services.runtime_injector import _generate_startup_script

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("no bash here")
    _generate_startup_script(tmp_path)
    script = (tmp_path / "start.sh").read_text(encoding="utf-8").replace("\r\n", "\n")
    func ="is_free() {" + script.split("is_free() {", 1)[1].split("\n}", 1)[0] + "\n}"

    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(1)
    taken = held.getsockname()[1]
    spare = socket.socket()
    spare.bind(("127.0.0.1", 0))
    free = spare.getsockname()[1]
    spare.close()  # nothing listens on `free`

    def ask(port: int) -> int:
        # PATH emptied: no lsof, no nc — the Git Bash on Windows situation.
        return subprocess.run([bash, "-c", f"PATH=/nonexistent; {func}; is_free {port}"],
                              capture_output=True).returncode
    try:
        assert ask(taken) != 0   # something listens: not free
        assert ask(free) == 0    # nothing does: free
    finally:
        held.close()


def test_the_command_line_prints_its_summary_on_a_narrow_console(tmp_path):
    import subprocess
    import sys

    app = _app(tmp_path, seed=_SEED)
    r = subprocess.run(
        [sys.executable, "-m", "services.journey_verifier", str(app), "--emit-only"],
        capture_output=True, cwd=Path(__file__).resolve().parents[3],
        env={**__import__("os").environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
    )

    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-400:]
