"""History through the routes (plan 2026-12-27, part 3): the days kept, a report or Explore as at a day, what
changed and one record's story — each said in words when the day asked is before the first one kept."""
from __future__ import annotations

import datetime as dt

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

YESTERDAY = (dt.date.today() - dt.timedelta(days=1)).isoformat()


@pytest.mark.asyncio
async def test_the_first_refresh_starts_the_history_and_earlier_days_are_said(studio):
    o, b = studio.owner, studio.base
    kept = (await o.get(f"{b}/history/records/ab12.claims")).json()
    assert kept["days"] == [dt.datetime.now(dt.timezone.utc).date().isoformat()] and kept["keeps"]["every_day_for"] == 90
    ch = await o.post(f"{b}/history/changes", json={"record": "ab12.claims", "since": YESTERDAY})
    assert ch.status_code == 422 and "since" in ch.json()["detail"]
    q = await o.post(f"{b}/query", json={"query": {"from": {"record": "ab12.claims"},
                                                   "measures": [{"key": "n", "aggregation": "count"}], "as_at": YESTERDAY}})
    assert q.status_code == 422 and "pick that day or later" in q.json()["detail"]
    ex = await o.post(f"{b}/explore", json={"record": "ab12.claims", "as_at": YESTERDAY})
    assert ex.status_code == 422
    story = (await o.post(f"{b}/history/record", json={"record": "ab12.claims", "id": "k1"})).json()
    assert story["steps"][0]["first"] is True
    assert (await o.post(f"{b}/history/record", json={"record": "ab12.nothing", "id": "k1"})).status_code == 404
