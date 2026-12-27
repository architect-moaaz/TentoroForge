"""Data Studio alerts and Health (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md part 3).

The stand-in claims app's copy (k1 Settled 1000 three days ago, k2 Settled 2500 forty days ago, k3 Open two days
ago, k4 Settled 400 last year). The clock really runs; mail and the channel post are stood in.
"""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

OPEN = {"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                  "where": [{"field": "status", "op": "is", "value": "Open"}]}}
RECENT = {"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                    "period": {"field": "dateFiled", "window": "last_30_days"}}}


@pytest.fixture
def mail(monkeypatch):
    sent = []

    async def fake(to, subject, html, files=None):
        sent.append((to, subject, html))
        return True
    monkeypatch.setattr("services.email_service.send_with_files", fake)
    return sent


async def _report(c, base, name, body):
    r = await c.post(f"{base}/items", json={"kind": "report", "name": name, "body": body})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _notes(kind: str) -> list:
    from database import async_session
    from models.notification import Notification
    async with async_session() as db:
        return list((await db.execute(select(Notification).where(Notification.type == kind)
                                      .order_by(Notification.created_at))).scalars().all())


async def _check(sid: str, **kw):
    from database import async_session
    from models.data_studio import StudioSchedule
    from services.data_studio import alerts as AL
    async with async_session() as db:
        s = await db.get(StudioSchedule, uuid.UUID(sid))
        for k, v in kw.items():
            setattr(s, k, v)
        out = await AL.check(db, s)
        await db.commit()
        return out


@pytest.mark.asyncio
async def test_an_alert_fires_once_tells_in_words_and_says_when_it_is_over(studio, mail):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Open claims", OPEN)
    r = await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["words"] == "when it goes above 0" and a["check"] == "After each copy of the data" and a["state"] is None
    me = (await o.get("/api/auth/me")).json()
    assert a["deliver"]["emails"] == [me["email"].lower()], "nobody named: it tells the person who set it up"

    # the clock checks it after the copy
    from database import async_session
    from models.data_studio import StudioSchedule
    from services.data_studio import clock
    async with async_session() as db:
        s = await db.get(StudioSchedule, uuid.UUID(a["id"]))
        s.next_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        await db.commit()
    await clock.due_schedules()
    [note] = await _notes("studio_alert")
    assert note.title == "Alert: Open claims" and note.content == "Open claims went above 0 (now 1)."
    assert note.link == f"/org/{studio.org}/data-studio/reports/{rid}"
    assert [m[1] for m in mail] == ["Alert: Open claims"] and "Open it in Data Studio" in mail[0][2]
    listed = (await o.get(f"{b}/alerts")).json()["alerts"]
    assert listed[0]["state"] == "firing" and listed[0]["last_result"] == "Open claims went above 0 (now 1)."

    # the same copy again: nothing new to check
    assert (await _check(a["id"]))["skipped"] is True
    # a new copy, still above: it told once and stays quiet
    out = await _check(a["id"], rule={**listed[0]["rule"], "copy_seen": 0})
    assert out["state"] == "firing" and out["told"] == 0 and len(await _notes("studio_alert")) == 1
    # back under the line (the rule moved, the state kept): it says it is over
    rule = {**listed[0]["rule"], "copy_seen": 0, "when": {"kind": "above", "value": 5}}
    out = await _check(a["id"], rule=rule)
    assert out["state"] == "ok" and out["told"] == 1
    assert (await _notes("studio_alert"))[-1].content == "Back to normal: Open claims is 1, not above 5."
    hist = (await o.get(f"{b}/alerts/{a['id']}/history")).json()
    assert [h["state"] for h in hist] == ["ok", "firing", "firing"] and hist[-1]["told"] == 1


@pytest.mark.asyncio
async def test_every_check_snooze_and_check_now(studio, mail):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Open claims", OPEN)
    a = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}, "repeat": "every",
                                                     "email": False, "check": "hourly", "every": {"minute": 15}})).json()
    assert a["check"] == "Every hour at :15"
    now = (await o.post(f"{b}/alerts/{a['id']}/check")).json()
    assert now["state"] == "firing" and now["said"] == "Open claims went above 0 (now 1)."
    assert await _notes("studio_alert") == [] and (await o.get(f"{b}/alerts/{a['id']}/history")).json() == [], \
        "check now tells nobody and keeps nothing"
    await _check(a["id"])
    await _check(a["id"])
    assert len(await _notes("studio_alert")) == 2 and mail == [], "every check while it fires; no email when not asked"
    snoozed = (await o.patch(f"{b}/schedules/{a['id']}", json={"snooze": "day"})).json()
    assert snoozed["snoozed_until"]
    out = await _check(a["id"])
    assert out["told"] == 0 and len(await _notes("studio_alert")) == 2
    assert (await o.get(f"{b}/alerts")).json()["alerts"][0]["last_result"].endswith("(snoozed: nobody was told)")
    assert (await o.patch(f"{b}/schedules/{a['id']}", json={"snooze": "year"})).status_code == 422


@pytest.mark.asyncio
async def test_a_change_against_the_previous_period_and_no_new_data(studio, mail):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Claims filed", RECENT)
    a = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "change", "percent": 50}})).json()
    out = await _check(a["id"])
    assert out["state"] == "firing" and out["said"] == "Claims filed is up 100% on the previous period (now 2, was 1)."
    no_period = await _report(o, b, "Open claims", OPEN)
    r = await o.post(f"{b}/items/{no_period}/alerts", json={"when": {"kind": "change", "percent": 10}})
    assert r.status_code == 422 and "needs a period" in r.json()["detail"]

    stale = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "stale", "hours": 24}})).json()
    assert stale["rule"]["when"]["field"] == "dateFiled"
    out = await _check(stale["id"])
    assert out["state"] == "firing" and out["said"].startswith("No new Claims filed for ")
    fresh = (await o.patch(f"{b}/schedules/{stale['id']}", json={"when": {"kind": "stale", "hours": 24 * 7}})).json()
    assert fresh["state"] is None, "a new rule starts from a fresh check"
    assert (await _check(stale["id"]))["state"] == "ok"
    bad = await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": "lots"}})
    assert bad.status_code == 422 and "has to be a number" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_a_board_tile_and_a_term_can_be_watched(studio, mail):
    o, b = studio.owner, studio.base
    board = {"tiles": [{"id": "t1", "kind": "report", "title": "Open", "query": OPEN["query"], "w": 4, "h": 2},
                       {"id": "t2", "kind": "report", "title": "Paid by status", "w": 4, "h": 2,
                        "query": {"from": {"record": "ab12.claims"}, "dimensions": [{"field": "status"}],
                                  "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"},
                                               {"key": "n", "aggregation": "count"}]}}]}
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": board})).json()["id"]
    r = await o.post(f"{b}/items/{bid}/alerts", json={"when": {"kind": "above", "value": 3000}, "tile": "t2"})
    assert r.status_code == 422 and "several numbers" in r.json()["detail"]
    a = (await o.post(f"{b}/items/{bid}/alerts", json={"when": {"kind": "above", "value": 3000}, "tile": "t2",
                                                     "measure": "paid"})).json()
    assert a["name"].startswith("Paid by status: ")
    out = await _check(a["id"])
    assert out["state"] == "firing" and out["value"] == 3900.0, "a tile that groups is watched as its total"
    t = (await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim count", "body": {
        "definition": "Claims still being worked", "record": "ab12.claims", "measure": {"aggregation": "count"},
        "where": [{"field": "status", "op": "is", "value": "Open"}]}})).json()
    r = await o.post(f"{b}/items/{t['id']}/alerts", json={"when": {"kind": "below", "value": 2}})
    assert r.status_code == 201, r.text
    ta = r.json()
    out = await _check(ta["id"])
    assert out["said"] == "Open claim count went below 2 (now 1)."
    assert (await _notes("studio_alert"))[-1].link == f"/org/{studio.org}/data-studio/terms?term={t['id']}"


@pytest.mark.asyncio
async def test_rows_are_the_setters_and_telling_others_needs_an_editor(studio, mail):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    # the member may read k1 and k2 (both Settled): open claims are 0 for them
    mine = await _report(m, b, "My open claims", OPEN)
    a = (await m.post(f"{b}/items/{mine}/alerts", json={"when": {"kind": "above", "value": 0}})).json()
    assert (await _check(a["id"]))["said"] == "My open claims is 0, not above 0."
    rid = await _report(o, b, "Open claims", OPEN)
    r = await o.put(f"{b}/items/{rid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    assert r.status_code == 200, r.text
    assert (await m.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}})).status_code == 201
    others = await m.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0},
                                                         "recipients": ["boss@example.com"]})
    assert others.status_code == 403
    # someone else's alert: not theirs to change, and not shown to them
    ao = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 9}})).json()
    assert (await m.patch(f"{b}/schedules/{ao['id']}", json={"enabled": False})).status_code == 403
    assert ao["id"] not in {x["id"] for x in (await m.get(f"{b}/alerts")).json()["alerts"]}
    assert ao["id"] in {x["id"] for x in (await o.get(f"{b}/alerts")).json()["alerts"]}, "a data owner sees every alert"


@pytest.mark.asyncio
async def test_a_teams_channel_is_posted_to_only_at_teams_own_address(studio, mail, monkeypatch):
    from database import async_session
    from services.connections import runner
    from services.connections import store as CS
    from services.data_studio import alerts as AL

    posted = []

    async def fake_send(connector, request, keys, inputs=None, **k):
        posted.append((connector.id, keys.get("webhook_url"), inputs))
        return {"ok": True, "status": 200, "answer": None, "said": "", "fix": "", "refreshed": None}
    monkeypatch.setattr(runner, "send", fake_send)
    o, b = studio.owner, studio.base
    async with async_session() as db:
        good = await CS.create(db, uuid.UUID(studio.org), "teams_channel", label="Claims team", shared=True)
        await CS.set_keys(db, good, "live", {"webhook_url": "https://acme.webhook.office.com/webhookb2/abc"})
        bad = await CS.create(db, uuid.UUID(studio.org), "slack_channel", label="Elsewhere", shared=True)
        await CS.set_keys(db, bad, "live", {"webhook_url": "https://169.254.169.254/latest"})
        await db.commit()
        good_id, bad_id = str(good.id), str(bad.id)
    chans = (await o.get(f"{b}/channels")).json()
    assert {c["label"] for c in chans} == {"Claims team", "Elsewhere"} and all("webhook" not in str(c) for c in chans)
    rid = await _report(o, b, "Open claims", OPEN)
    a = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}, "channels": [good_id, bad_id]})).json()
    out = await _check(a["id"])
    assert out["told"] == 2, "the person, and the one channel at its provider's own address"
    assert posted == [("teams_channel", "https://acme.webhook.office.com/webhookb2/abc",
                       {"text": "Alert: Open claims\nOpen claims went above 0 (now 1)."})]
    assert "not one of Slack's own" in (await o.get(f"{b}/alerts")).json()["alerts"][0]["last_result"]
    async with async_session() as db:
        ok, said = await AL.post_to_channel(db, uuid.UUID(studio.org), str(uuid.uuid4()), "x")
    assert ok is False and "removed" in said
    r = await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}, "channels": [str(uuid.uuid4())]})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_a_schedule_that_stops_tells_its_owner_and_is_turned_back_on(studio, mail):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Open claims", OPEN)
    a = (await o.post(f"{b}/items/{rid}/alerts", json={"when": {"kind": "above", "value": 0}})).json()
    from database import async_session
    from models.data_studio import StudioItem
    async with async_session() as db:
        (await db.get(StudioItem, uuid.UUID(rid))).deleted_at = dt.datetime.now(dt.timezone.utc)
        await db.commit()
    await _check(a["id"])
    [note] = await _notes("studio_schedule_stopped")
    assert note.title == "Your alert on Open claims stopped" and note.link.endswith("/data-studio/health")
    assert any(m[1] == "Your alert on Open claims stopped" for m in mail)
    h = (await o.get(f"{b}/health")).json()
    [s] = [x for x in h["schedules"] if x["id"] == a["id"]]
    assert s["enabled"] is False and s["stopped_why"] == "What it watched was deleted."
    on = (await o.patch(f"{b}/schedules/{a['id']}", json={"enabled": True})).json()
    assert on["enabled"] is True and on["stopped_why"] is None
    # exports are edited and paused the same way
    sch = (await o.post(f"{b}/items/{await _report(o, b, 'Weekly', OPEN)}/schedules",
                        json={"every": {"kind": "weekly", "weekday": 0, "hour": 9}, "format": "csv", "recipients": ["a@example.com"]})).json()
    ch = (await o.patch(f"{b}/schedules/{sch['id']}", json={"every": {"kind": "daily", "hour": 7}, "format": "xlsx", "enabled": False})).json()
    assert ch["check"] == "Every day at 07:00" and ch["enabled"] is False
    assert (await o.delete(f"{b}/schedules/{sch['id']}")).status_code == 204


@pytest.mark.asyncio
async def test_health_is_for_data_owners(studio, mail):
    o, m, b = studio.owner, studio.member, studio.base
    assert (await m.get(f"{b}/health")).status_code == 403
    h = (await o.get(f"{b}/health")).json()
    [app] = h["apps"]
    assert app["short_id"] == "ab12" and app["rows"] > 0 and app["copied_at"]
    assert h["copy"]["refresh_minutes"] == 60 and set(h["ask"]) == {"usd", "calls"}
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Quiet board", "body": {"tiles": []}})).json()["id"]
    h = (await o.get(f"{b}/health")).json()
    assert bid in {x["id"] for x in h["boards"]["unused"]}
    # two boards of one name are told apart by when each was made (2026-12-23)
    assert all(x["created_at"] for x in h["boards"]["unused"])
    listed = (await o.get(f"{b}/items", params={"kind": "board"})).json()
    assert all(i["created_at"] for i in (listed["items"] if isinstance(listed, dict) else listed))
    from services.data_studio import items as I
    assert {"alert_made", "alert_firing", "schedule_stopped", "schedule_changed"} <= I.AUDITED
