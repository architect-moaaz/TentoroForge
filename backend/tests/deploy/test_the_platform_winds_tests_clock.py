"""Vercel calls an app's tick only on its production deployment, so the test
side's schedules never ran (DITANS, 2026-11-24). The platform calls each live
test side's tick itself, with the key the app keeps — only for apps that have
something on the clock."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.deploy import test_clock
from services.deploy.test_clock import Site
from tests.deploy.test_vercel_provider import db_session, sample_project_id  # noqa: F401 — fixtures


def _app(tmp_path: Path, name: str, workflows: list, key: str | None = "k-") -> Site:
    root = tmp_path / name
    (root / ".forge" / "blueprint").mkdir(parents=True)
    (root / ".forge" / "blueprint" / "current.json").write_text(json.dumps({"workflows": workflows}))
    (root / "app").mkdir()
    if key:
        (root / "app" / ".env.local").write_text(f"CRON_SECRET={key}{name}\n")
    return Site(short_id=name, url=f"https://{name}-test.vercel.app", app_dir=str(root / "app"))


class _Client:
    def __init__(self, answers: dict[str, int]):
        self.answers, self.calls = answers, []

    async def get(self, url, headers=None):
        self.calls.append((url, dict(headers or {})))
        status = self.answers.get(url.split("//")[1].split("-test")[0], 200)
        if status == 0:
            raise OSError("no answer")
        return type("R", (), {"status_code": status})()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


SCHEDULED = [{"id": "FLOW-1", "name": "Nightly", "trigger": {"kind": "schedule", "cron": "0 7 * * *"}}]
WAITING = [{"id": "FLOW-2", "name": "Remind", "trigger": {"kind": "manual"},
            "steps": [{"id": "w", "type": "wait", "config": {"duration": "P2D"}}]}]
MANUAL = [{"id": "FLOW-3", "name": "Report", "trigger": {"kind": "manual"}}]


@pytest.mark.asyncio
async def test_each_live_test_side_with_a_clock_is_ticked_with_its_own_key(tmp_path, monkeypatch):
    a, b, c = _app(tmp_path, "aaa", SCHEDULED), _app(tmp_path, "bbb", MANUAL), _app(tmp_path, "ccc", WAITING)
    monkeypatch.setenv("VERCEL_TOKEN", "t")

    async def sites():
        return [a, b, c]
    monkeypatch.setattr(test_clock, "sites", sites)
    client = _Client({})
    monkeypatch.setattr("httpx.AsyncClient", lambda **k: client)
    assert await test_clock.sweep() == {"aaa": 200, "ccc": 200}, "an app with nothing on the clock is left alone"
    assert sorted(client.calls) == [
        ("https://aaa-test.vercel.app/api/cron/tick", {"authorization": "Bearer k-aaa"}),
        ("https://ccc-test.vercel.app/api/cron/tick", {"authorization": "Bearer k-ccc"}),
    ]


@pytest.mark.asyncio
async def test_a_refusal_or_silence_is_said_once_and_never_stops_the_others(tmp_path, monkeypatch, caplog):
    a, b = _app(tmp_path, "aaa", SCHEDULED), _app(tmp_path, "bbb", SCHEDULED)
    monkeypatch.setenv("VERCEL_TOKEN", "t")
    test_clock._last.clear()

    async def sites():
        return [a, b]
    monkeypatch.setattr(test_clock, "sites", sites)
    client = _Client({"aaa": 401, "bbb": 0})
    monkeypatch.setattr("httpx.AsyncClient", lambda **k: client)
    caplog.set_level("INFO", logger="services.deploy.test_clock")
    assert await test_clock.sweep() == {"aaa": 401, "bbb": 0}
    await test_clock.sweep()
    said = [r.getMessage() for r in caplog.records]
    assert sum("aaa: Test refused the app's key" in m for m in said) == 1
    assert sum("bbb: Test's tick answered nothing" in m for m in said) == 1


@pytest.mark.asyncio
async def test_an_app_without_a_key_is_called_without_one(tmp_path, monkeypatch):
    a = _app(tmp_path, "aaa", SCHEDULED, key=None)
    client = _Client({})
    assert await test_clock.call(a, client) == 200
    assert client.calls == [("https://aaa-test.vercel.app/api/cron/tick", {})]


@pytest.mark.asyncio
async def test_without_publishing_set_up_nothing_is_called(monkeypatch):
    monkeypatch.delenv("VERCEL_TOKEN", raising=False)

    async def sites():
        raise AssertionError("not even looked up")
    monkeypatch.setattr(test_clock, "sites", sites)
    assert await test_clock.sweep() == {}


@pytest.mark.asyncio
async def test_the_latest_live_test_version_of_each_app_is_the_one_called(db_session, sample_project_id, monkeypatch):
    from contextlib import asynccontextmanager

    from models.deployment import Deployment
    from sqlalchemy import text
    # The shared fixture writes the project's id as text with dashes; the ORM
    # keeps a uuid without them (SQLite), so the join needs the ORM's form.
    await db_session.execute(text("UPDATE projects SET output_dir = '/data/output/acme', id = :hex WHERE id = :id"),
                             {"id": str(sample_project_id), "hex": sample_project_id.hex})
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for i, (env, status, url) in enumerate([("test", "succeeded", "https://old-test.vercel.app"),
                                            ("production", "succeeded", "https://acme.vercel.app"),
                                            ("test", "succeeded", "https://acme-test.vercel.app/"),
                                            ("test", "failed", "https://broken-test.vercel.app")]):
        db_session.add(Deployment(project_id=sample_project_id, target="vercel", environment=env,
                                  status=status, url=url, created_at=t0 + timedelta(hours=i)))
        await db_session.commit()

    @asynccontextmanager
    async def session():
        yield db_session
    monkeypatch.setattr("database.async_session", session)
    (site,) = await test_clock.sites()
    assert site.url == "https://acme-test.vercel.app" and site.app_dir == "/data/output/acme"
