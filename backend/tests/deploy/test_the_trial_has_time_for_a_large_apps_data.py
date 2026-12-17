"""The migration trial has the time a large app's live data needs.

DITANS PRODUCTION, 2026-12-17. The trial ran the publish chain on a copy of the
live data with Smith's 150-second limit per step. prepare-schema alone takes
383 s on that data, so the trial "could not run" on both publishes that day —
and a trial that cannot run lets the publish go on. It never caught the push
that applied nothing (the rename question), the very failure it exists for.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from services.blueprint import schema_push
from services.deploy import migration_trial as mt
from services.deploy import runs


def test_the_trial_allows_minutes_per_step_while_smiths_push_keeps_its_limit():
    assert schema_push.TIMEOUT_S == 150
    assert mt.STEP_TIMEOUT_S >= 20 * 60, "DITANS's prepare step alone took 383 s on Production"


def test_run_chain_runs_each_step_under_the_limit_it_is_given(tmp_path, monkeypatch):
    import subprocess
    app = tmp_path / "app"
    (app / "src/db").mkdir(parents=True)
    for f in ("prepare-schema.ts", "verify-schema.ts", "seed.ts"):
        (app / "src/db" / f).write_text("")
    limits = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def fake(cmd, **kw):
        limits.append(kw.get("timeout"))
        return Done()
    monkeypatch.setattr(subprocess, "run", fake)
    assert schema_push.run_chain(app, "postgres://x", timeout_s=1234)["applied"]
    assert limits and set(limits) == {1234}
    limits.clear()
    schema_push.run_chain(app, "postgres://x")
    assert set(limits) == {schema_push.TIMEOUT_S}


class _Neon:
    def __init__(self):
        self.deleted = []

    async def create_branch(self, project_id, name):
        return {"branch_id": "br_1", "database_url": "postgres://copy"}

    async def delete_branch(self, project_id, branch_id):
        self.deleted.append(branch_id)


@pytest.mark.asyncio
async def test_the_publish_trial_gives_the_real_chain_its_own_limit(tmp_path, monkeypatch):
    seen = {}

    def fake_run_chain(app_root, url, *, extra_env=None, timeout_s=schema_push.TIMEOUT_S):
        seen["timeout_s"] = timeout_s
        seen["env"] = dict(extra_env or {})
        return {"applied": True, "reason": "", "lines": []}
    monkeypatch.setattr(schema_push, "run_chain", fake_run_chain)
    neon = _Neon()
    out = await mt.trial(neon, "np_1", tmp_path)
    assert out["ran"] and out["ok"]
    assert seen["timeout_s"] == mt.STEP_TIMEOUT_S
    assert seen["env"] == {"FORGE_KEEP_DB_STATE": "1"}
    assert neon.deleted == ["br_1"]


def test_a_slow_healthy_publish_is_not_closed_as_interrupted():
    # Every step of one trial at its limit, plus the build's own 45-minute watch.
    from services.deploy.vercel_provider import _POLL_CEILING_S
    one_trial = 4 * mt.STEP_TIMEOUT_S
    assert runs.STALE_AFTER >= timedelta(seconds=one_trial + _POLL_CEILING_S)
