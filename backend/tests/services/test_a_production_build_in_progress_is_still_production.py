"""DITANS (wzml1sa6, 2026-12-18): a production redeploy was still building
when a Test publish asked whether the app had a production version. Vercel's
project said its production target was BUILDING, the publish read that as
"never published", wrote the Test settings for both sides and deleted every
production row: the live database address, the live payment keys, the
sign-in secret. A production version that ever built is production.
"""
from __future__ import annotations

import asyncio
import types
import uuid

from services.deploy.vercel_provider import VercelDeployProvider


class _Rows:
    def __init__(self, hit):
        self.hit = hit

    def first(self):
        return ("row",) if self.hit else None


class _DB:
    def __init__(self, hit):
        self.hit = hit
        self.asked = 0

    async def execute(self, stmt):
        self.asked += 1
        return _Rows(self.hit)


class _Vercel:
    def __init__(self, latest_state, ever_ready):
        self.latest_state, self.ever_ready = latest_state, ever_ready

    async def get_project(self, pid):
        return {"targets": {"production": {"readyState": self.latest_state}}}

    async def has_ready_production_deployment(self, pid):
        return self.ever_ready


def _provider(db, vercel):
    p = VercelDeployProvider.__new__(VercelDeployProvider)
    p.db, p.vercel = db, vercel
    return p


SNAP = types.SimpleNamespace(project_id=str(uuid.uuid4()))


def test_a_succeeded_production_publish_answers_first():
    p = _provider(_DB(hit=True), _Vercel("BUILDING", ever_ready=False))
    assert asyncio.run(p._production_ready("prj", SNAP)) is True


def test_a_newer_build_in_progress_does_not_hide_an_older_ready_one():
    p = _provider(_DB(hit=False), _Vercel("BUILDING", ever_ready=True))
    assert asyncio.run(p._production_ready("prj", SNAP)) is True


def test_a_project_never_published_to_production_is_not_ready():
    p = _provider(_DB(hit=False), _Vercel("BUILDING", ever_ready=False))
    assert asyncio.run(p._production_ready("prj", SNAP)) is False


def test_the_test_publish_passes_its_snapshot():
    import inspect
    import services.deploy.vercel_provider as vp
    assert "await self._production_ready(vercel_project_id, snapshot)" in inspect.getsource(vp)
