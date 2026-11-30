"""`start.sh` is a file of the generated project, and it runs code the project controls. Four places ran it with no environment given, so it
inherited the platform's: DATABASE_URL, SECRET_KEY and the model keys (PR #28 review; found again by the independent review of the
verify-and-fix branch, 2026-11-30). `preview.py` already gave its own `start.sh` run the project's environment (`app_env`); these do now too."""
from __future__ import annotations

import subprocess

import pytest

SECRETS = {"DATABASE_URL": "postgres://platform:pw@db/forge", "SECRET_KEY": "platform-secret", "ANTHROPIC_API_KEY": "sk-ant-platform",
           "KIMI_API_KEY": "kimi-platform", "FORGE_X_TOKEN": "tok"}


@pytest.fixture
def secrets_set(monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)


def _clean(env):
    assert env is not None, "no environment was given: the child inherits the platform's"
    assert not {k for k in SECRETS if k in env}, f"platform secrets reached start.sh: {sorted(k for k in SECRETS if k in env)}"
    assert "PATH" in env or "Path" in env                                   # and it keeps what a toolchain needs


def _app(tmp_path):
    (tmp_path / "start.sh").write_text("#!/bin/bash\necho SEEDED_OK\n", encoding="utf-8")
    return tmp_path


def test_the_seed_smoke_run_gets_the_projects_environment(secrets_set, monkeypatch, tmp_path):
    from services import seed_smoke

    seen = []
    monkeypatch.setattr(seed_smoke, "is_enabled", lambda: True)
    monkeypatch.setattr(seed_smoke.subprocess, "run",
                        lambda argv, **kw: seen.append(kw.get("env")) or subprocess.CompletedProcess(argv, 0, "SEEDED_OK", ""))
    seed_smoke.run_seed_smoke(str(_app(tmp_path)))
    assert len(seen) == 1
    _clean(seen[0])


def test_the_validation_boot_gets_the_projects_environment(secrets_set, monkeypatch, tmp_path):
    from services import validate_harness

    seen = []

    class Fake:
        stdout = None

        def __init__(self, argv, **kw):
            seen.append(kw.get("env"))

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, *a, **k):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(validate_harness.subprocess, "Popen", Fake)
    monkeypatch.setattr(validate_harness, "_wait_for_ready", lambda url, timeout: False)
    validate_harness.run_validation(_app(tmp_path))
    assert len(seen) == 1
    _clean(seen[0])


def test_the_reviews_seed_run_and_the_seed_endpoint_name_the_projects_environment():
    # Both sit inside long flows (a Docker database, a request with sign-in): checked where the call is made.
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2]
    for rel, needle in (("services/blueprint/page_review.py", '"start.sh", "--seed-only"], cwd=self.root, env=app_env(self.root)'),
                        ("routers/app_actions.py", '"start.sh", "--seed-only"], env=app_env(out)')):
        assert needle in (backend / rel).read_text(encoding="utf-8"), rel
