"""The platform keeps each app's clock key on its project row, so a lost or
replaced `.env.local` no longer locks Test's schedules out (DITANS, 2026-11-30
and 2026-12-07): a Test publish sends the kept key and writes it back into the
app's files; the clock calls with it; an app with no kept key yet keeps its
own, adopted at its next Test publish or the first time Test accepts it."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy import text

from services.deploy import test_clock, tick_key
from services.deploy.test_clock import Site
from services.env_writer import _MANAGED_MARKER
from tests.deploy.test_test_and_production import _mk_app_tree, _neon, _publish, _pushed, _vercel
from tests.deploy.test_vercel_provider import db_session, sample_project_id  # noqa: F401 — fixtures


@pytest.fixture(autouse=True)
def _master(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "a-platform-master-secret-for-tests")


@pytest_asyncio.fixture
async def project(db_session, sample_project_id):
    # The shared fixture writes the id as dashed text; the ORM looks it up in
    # its own form (SQLite), so the row is given that form.
    await db_session.execute(text("UPDATE projects SET id = :hex WHERE id = :id"),
                             {"id": str(sample_project_id), "hex": sample_project_id.hex})
    await db_session.commit()
    return sample_project_id


async def _stored(db, pid) -> str:
    db.expire_all()
    row = (await db.execute(text("SELECT tick_key_sealed FROM projects WHERE id = :id"), {"id": pid.hex})).first()
    assert row and row[0] and "the-apps-own" not in row[0], "sealed, never the key itself"
    return tick_key.unseal(row[0])


def test_a_sealed_key_opens_only_under_the_platforms_secret(monkeypatch):
    sealed = tick_key.seal("k1")
    assert tick_key.unseal(sealed) == "k1"
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "another-master-secret-entirely")
    assert tick_key.unseal(sealed) == "", "unreadable is no key, never a crash"
    assert tick_key.unseal(None) == ""


@pytest.mark.asyncio
async def test_a_test_publish_adopts_the_apps_own_key(db_session, project, tmp_path):
    _mk_app_tree(tmp_path)
    (tmp_path / ".env.local").write_text("CRON_SECRET=the-apps-own\n")
    vercel = _vercel()
    await _publish(db_session, project, tmp_path, vercel, _neon(), environment="test")
    assert _pushed(vercel)["CRON_SECRET"] == ("the-apps-own", ["preview"]), "a live key never changes"
    assert await _stored(db_session, project) == "the-apps-own"


@pytest.mark.asyncio
async def test_a_lost_env_file_gets_the_kept_key_back(db_session, project, tmp_path):
    _mk_app_tree(tmp_path)
    (tmp_path / ".env.local").write_text("CRON_SECRET=the-apps-own\n")
    await _publish(db_session, project, tmp_path, _vercel(), _neon(), environment="test")
    # A hand upload replaces the file with one that has no key, or another one.
    for replaced in (f"AUTH_SECRET=a\n{_MANAGED_MARKER}\nRESEND_API_KEY=r\n", "CRON_SECRET=a-laptops-key\n"):
        (tmp_path / ".env.local").write_text(replaced)
        vercel = _vercel()
        await _publish(db_session, project, tmp_path, vercel, _neon(), environment="test")
        assert _pushed(vercel)["CRON_SECRET"] == ("the-apps-own", ["preview"])
        assert tick_key.in_app(tmp_path) == "the-apps-own", "the app runs with the key Test holds"
        body = (tmp_path / ".env.local").read_text()
        assert body.count("CRON_SECRET=") == 1
        if _MANAGED_MARKER in body:
            assert body.index("CRON_SECRET=") < body.index(_MANAGED_MARKER), "outside the block a sync rewrites"


@pytest.mark.asyncio
async def test_an_app_with_no_key_anywhere_gets_one_kept_in_both(db_session, project, tmp_path):
    _mk_app_tree(tmp_path)
    (tmp_path / ".env.local").write_text("AUTH_SECRET=a\n")
    vercel = _vercel()
    await _publish(db_session, project, tmp_path, vercel, _neon(), environment="test")
    minted = await _stored(db_session, project)
    assert minted and _pushed(vercel)["CRON_SECRET"] == (minted, ["preview"]) and tick_key.in_app(tmp_path) == minted


@pytest.mark.asyncio
async def test_without_the_platforms_secret_the_file_keeps_the_key(db_session, project, tmp_path, monkeypatch):
    monkeypatch.delenv("FORGE_INTEGRATIONS_SECRET")
    _mk_app_tree(tmp_path)
    (tmp_path / ".env.local").write_text("CRON_SECRET=the-apps-own\n")
    vercel = _vercel()
    await _publish(db_session, project, tmp_path, vercel, _neon(), environment="test")
    assert _pushed(vercel)["CRON_SECRET"] == ("the-apps-own", ["preview"]), "the publish goes on as before"


class _Client:
    def __init__(self, status: int):
        self.status, self.calls = status, []

    async def get(self, url, headers=None):
        self.calls.append(dict(headers or {}))
        return type("R", (), {"status_code": self.status})()


@pytest.mark.asyncio
async def test_the_clock_calls_with_the_kept_key_over_the_files(tmp_path):
    (tmp_path / ".env.local").write_text("CRON_SECRET=a-laptops-key\n")
    site = Site(short_id="aaa", url="https://aaa-test.vercel.app", app_dir=str(tmp_path), project_id="p", key="kept")
    client = _Client(200)
    assert await test_clock.call(site, client) == 200
    assert client.calls == [{"authorization": "Bearer kept"}]


@pytest.mark.asyncio
async def test_the_clock_keeps_an_apps_own_key_once_test_accepts_it(db_session, project, tmp_path, monkeypatch):
    @asynccontextmanager
    async def session():
        yield db_session
    monkeypatch.setattr("database.async_session", session)
    (tmp_path / ".env.local").write_text("CRON_SECRET=the-apps-own\n")
    site = Site(short_id="aaa", url="https://aaa-test.vercel.app", app_dir=str(tmp_path), project_id=str(project))
    assert await test_clock.call(site, _Client(401)) == 401
    db_session.expire_all()
    assert (await db_session.execute(text("SELECT tick_key_sealed FROM projects WHERE id = :id"),
                                     {"id": project.hex})).scalar() is None, "a refused key is not kept"
    assert await test_clock.call(site, _Client(200)) == 200
    assert await _stored(db_session, project) == "the-apps-own"
    assert not await tick_key.adopt(project, "another"), "a kept key is never replaced"
