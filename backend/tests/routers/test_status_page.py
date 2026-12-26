"""Forge's status page (missing-features list, 2026-12-23): parts checked once a minute into a file a day, uptime by
day, notices a super admin posts; open to anyone, and never an error's text, an address or who posted."""
from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from main import app
from services import status_page as SP


@pytest.fixture(autouse=True)
def _status_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STATUS_DIR", str(tmp_path / "status"))
    monkeypatch.delenv("JACKSON_URL", raising=False)
    SP._last_model.update(n=0, ok=None)


def _lines(ts_list, **parts):
    for ts in ts_list:
        SP.write({"ts": ts, "api": True, **parts})


def test_a_gap_is_downtime_and_a_failed_check_is_the_part_down():
    now = time.time()
    start = now - 100 * 60                                    # checks began 100 minutes ago
    minutes = [start + i * 60 for i in range(100) if not 40 <= i < 50]   # Forge was not running for ten
    _lines(minutes[:-5], database=True, model=True)
    _lines(minutes[-5:], database=False, model=True)
    v = SP.view(days=2, now=now)
    by = {c["id"]: c for c in v["components"]}
    assert set(by) == {"api", "database", "model"}, "a part the platform does not have is not shown"
    assert by["api"]["state"] == "operational" and by["database"]["state"] == "down"
    today = [d for d in by["api"]["days"] if d["uptime"] is not None]
    assert 85 <= today[-1]["uptime"] <= 92                    # ~90 of ~100 minutes, split over days at midnight
    assert v["overall"] == "degraded"


def test_a_stuck_checker_says_forge_is_down():
    _lines([time.time() - 600], database=True)
    v = SP.view(days=1)
    assert {c["id"]: c["state"] for c in v["components"]}["api"] == "down" and v["overall"] == "down"


@pytest.mark.asyncio
async def test_one_check_writes_one_line(monkeypatch):
    async def ok_db():
        return True
    monkeypatch.setattr(SP, "_database", ok_db)
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "k")
    seen = []

    def handler(request: httpx.Request):
        seen.append(str(request.url))
        return httpx.Response(529 if "anthropic" in str(request.url) else 200)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        line = await SP.check_once(http)
        await SP.check_once(http)
    assert line["database"] is True and line["model"] is False and "sso" not in line
    assert len([u for u in seen if "anthropic" in u]) == 1, "the model service is asked every five minutes"
    day = next(SP._dir().glob("checks-*.jsonl")).read_text().splitlines()
    assert len(day) == 2 and json.loads(day[1])["model"] is False


@pytest.mark.asyncio
async def test_anyone_reads_it_and_only_a_super_admin_posts(auth_client):
    _lines([time.time() - 30], database=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anyone:
        r = await anyone.get("/api/status")
        assert r.status_code == 200 and r.json()["overall"] == "operational"
    assert (await auth_client.post("/api/admin/status/notices", json={"title": "Slow builds"})).status_code == 403
    from database import async_session
    from models.auth import PlatformUser
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    async with async_session() as db:
        (await db.get(PlatformUser, uuid.UUID(me))).platform_role = "super_admin"
        await db.commit()
    n = await auth_client.post("/api/admin/status/notices", json={"title": "Slow builds", "body": "Looking into it."})
    assert n.status_code == 201, n.text
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anyone:
        page = (await anyone.get("/api/status")).json()
    assert page["overall"] == "degraded" and page["notices"][0]["title"] == "Slow builds"
    assert "by" not in page["notices"][0] and "test@example.com" not in json.dumps(page)
    done = await auth_client.patch(f"/api/admin/status/notices/{n.json()['id']}", json={"state": "resolved", "body": "Fixed."})
    assert done.status_code == 200 and done.json()["resolved_at"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anyone:
        page = (await anyone.get("/api/status")).json()
    assert page["overall"] == "operational" and page["notices"][0]["state"] == "resolved"


def test_ninety_days_are_kept():
    old = time.time() - 120 * 86400
    _lines([old], database=True)
    _lines([time.time()], database=True)
    SP.prune()
    assert len(list(SP._dir().glob("checks-*.jsonl"))) == 1
