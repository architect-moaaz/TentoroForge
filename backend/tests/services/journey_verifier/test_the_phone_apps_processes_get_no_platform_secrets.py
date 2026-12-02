"""PR #28 review: the platform's environment reached Metro, Expo and npm, so `DATABASE_URL`, `SECRET_KEY` and the model keys reached code a
project controls (a package's install script, `app.config.js`). The phone app the journeys walk starts the same three processes
(`journey_verifier/native_app.py`); each gets the project's own environment (`phone_env`), never the platform's."""
from __future__ import annotations

import subprocess

import pytest

from services.journey_verifier import native_app

SECRETS = {"DATABASE_URL": "postgres://platform:pw@db/forge", "SECRET_KEY": "platform-secret", "ANTHROPIC_API_KEY": "sk-ant-platform",
           "KIMI_API_KEY": "kimi-platform", "FORGE_SOMETHING_TOKEN": "tok"}


@pytest.fixture
def secrets_set(monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)


def _clean(env: dict | None) -> None:
    assert env is not None, "the process was started with no environment given: it inherits the platform's"
    leaked = {k for k in SECRETS if k in env}
    assert not leaked, f"the platform's secrets reached the process: {sorted(leaked)}"
    assert "PATH" in env or "Path" in env                       # and it still has what a toolchain needs


def test_metro_and_its_proxy_start_without_the_platforms_secrets(secrets_set, monkeypatch, tmp_path):
    seen = []

    class Fake:
        def __init__(self, argv, **kw):
            seen.append((argv, kw.get("env")))

        def poll(self):
            return None

    monkeypatch.setattr(native_app.subprocess, "Popen", Fake)
    app = native_app.NativeApp(tmp_path, "http://127.0.0.1:6500")
    app.base = "http://localhost:1"
    app._start_metro(8199)
    app._start_proxy(8200, 8199)
    assert len(seen) == 2
    for _argv, env in seen:
        _clean(env)


def test_npm_install_runs_without_the_platforms_secrets(secrets_set, monkeypatch, tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "app").mkdir()
    seen = []

    def fake_run(argv, **kw):
        seen.append(kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(native_app.subprocess, "run", fake_run)
    native_app.ensure_packages(tmp_path)
    assert seen, "npm was never run"
    for env in seen:
        _clean(env)
