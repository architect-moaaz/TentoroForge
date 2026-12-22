"""Data Studio alerts (plan 2026-12-22-data-studio-bi.md, part 3): a schedule (`what = "alert"`) that watches one
number — a report's, a board tile's or an agreed Term's — and tells people when it goes above or below a value,
changes by more than a share against the previous period, or stops getting new data.

The number is worked out as the person who set the alert up, on the rows they may see, as an export is. An alert is
OK or Firing; it tells once when it starts firing and once when it is back to normal (or at every check while it fires,
when asked), never while snoozed. Every check is kept (`studio_runs`, kind "alert"). The words are written here, by
code, from the numbers: "Open claims went above 50 (now 63; it was 41 at the last check)".
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from typing import Any

from sqlalchemy import func, select

from services.data_studio import query as Q

logger = logging.getLogger(__name__)

WHEN = ("above", "below", "change", "stale")
CHECKS = ("after_copy", "hourly", "daily")
REPEAT = ("once", "every")
SNOOZE = {"day": dt.timedelta(days=1), "week": dt.timedelta(days=7)}
#: How often the clock looks whether a new copy came in, for alerts checked after each copy.
AFTER_COPY_LOOK = dt.timedelta(minutes=5)


class AlertProblem(ValueError):
    """Why an alert can't be made or checked, in words for the person."""


# ── the number ─────────────────────────────────────────────────────────────

def number_query(cat: Any, item: Any, *, tile: str | None, measure: str | None,
                 reports: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, Any], str]:
    """The one-number query an alert watches, and the number's name. A report or tile that groups is totalled (its
    grouping is taken off); one with several numbers needs `measure` to say which."""
    from services.data_studio import boards as B

    body = item.body or {}
    if item.kind == "term":
        from services.data_studio import terms as T
        if T.status(item.body) != "agreed":
            raise AlertProblem("Only an agreed Term can be watched.")
        q: dict[str, Any] = {"from": {"record": body.get("record")}, "measures": [{"key": "n", "term": item.name}]}
        name = item.name
    elif item.kind == "report":
        q, name = dict(body.get("query") or {}), item.name
    elif item.kind == "board":
        t = next((x for x in body.get("tiles") or [] if str(x.get("id")) == str(tile or "")), None)
        if t is None:
            raise AlertProblem("Say which tile of the board to watch.")
        q = dict(B.tile_query(t, reports or {}) or {})
        name = t.get("title") or item.name
    else:
        raise AlertProblem("An alert watches a report, a board tile or a Term.")
    if not q:
        raise AlertProblem("That has no number to watch.")
    if q.get("columns"):
        raise AlertProblem("A list of records has no number to watch; make a report that counts or adds them up.")
    ms = [m for m in q.get("measures") or [] if isinstance(m, dict)]
    if measure:
        ms = [m for m in ms if str(m.get("key")) == measure]
    if not ms:
        raise AlertProblem("That number is not in the report any more.")
    if len(ms) > 1:
        raise AlertProblem("The report has several numbers; say which one to watch.")
    if ms[0].get("as") == "share":
        raise AlertProblem("A share of the total has no total to watch; watch the number itself.")
    one = {k: v for k, v in q.items() if k in ("from", "where", "period", "calcs")}
    one["measures"] = [{k: v for k, v in ms[0].items() if k != "as"}]
    checked = Q.check(cat, one)
    if len(q.get("measures") or []) > 1:
        name = f"{name}: {Q.measure_label(checked.record, checked.q['measures'][0], checked.q)}"
    return checked.q, name


def clean(cat: Any, item: Any, raw: dict[str, Any], *, reports: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """An alert's rule from what the person chose, checked."""
    when = raw.get("when") if isinstance(raw.get("when"), dict) else {}
    kind = when.get("kind")
    if kind not in WHEN:
        raise AlertProblem("Say when to tell: above a value, below a value, a change against the previous period, "
                           "or no new data.")
    q, name = number_query(cat, item, tile=raw.get("tile"), measure=raw.get("measure"), reports=reports)
    w: dict[str, Any] = {"kind": kind}
    if kind in ("above", "below"):
        w["value"] = _number(when.get("value"), "The value to compare with")
    elif kind == "change":
        w["percent"] = _number(when.get("percent"), "The change")
        if w["percent"] <= 0:
            raise AlertProblem("Say a change bigger than 0%.")
        p = q.get("period") or {}
        if not p or (p.get("window") in (None, "all") and not p.get("range")):
            raise AlertProblem("To watch a change against the previous period, the number needs a period "
                               "(for example last 7 days). Give the report one first.")
    else:
        w["hours"] = int(_number(when.get("hours"), "The hours"))
        if not 1 <= w["hours"] <= 24 * 90:
            raise AlertProblem("Say between 1 hour and 90 days.")
        record = cat.record(q["from"]["record"])
        tf = when.get("field") or (q.get("period") or {}).get("field") or next(
            (f.name for f in record.fields if f.kind in ("date", "time")), None)
        f = record.field(tf) if tf else None
        if f is None or f.kind not in ("date", "time"):
            raise AlertProblem(f"{record.label} has no date to tell new records by; pick one.")
        w["field"] = f.name
    check = raw.get("check") if raw.get("check") in CHECKS else "after_copy"
    repeat = raw.get("repeat") if raw.get("repeat") in REPEAT else "once"
    channels = [str(c) for c in raw.get("channels") or [] if c][:5]
    return {"watch": {"query": q, "name": name, "tile": raw.get("tile"), "measure": q["measures"][0]["key"]},
            "when": w, "check": check, "repeat": repeat, "email": bool(raw.get("email", True)), "channels": channels}


def _number(v: Any, what: str) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise AlertProblem(f"{what} has to be a number.") from None
    if n != n or abs(n) == float("inf"):
        raise AlertProblem(f"{what} has to be a number.")
    return n


def every_for(check: str, raw_every: dict[str, Any] | None) -> dict[str, Any]:
    """The schedule's `every`: after each copy, hourly, or daily at an hour (the clock's own words)."""
    from services.data_studio import schedules as S
    if check == "after_copy":
        return {"kind": "after_copy"}
    return S.clean({**(raw_every or {}), "kind": check})


def next_check(every: dict[str, Any], after: dt.datetime) -> dt.datetime:
    from services.data_studio import schedules as S
    if (every or {}).get("kind") == "after_copy":
        return after + AFTER_COPY_LOOK
    return S.next_after(every, after)


def words(rule: dict[str, Any]) -> str:
    """The rule in words: "when it goes above 50"."""
    w = rule.get("when") or {}
    k = w.get("kind")
    if k == "above":
        return f"when it goes above {_fmt(w.get('value'))}"
    if k == "below":
        return f"when it goes below {_fmt(w.get('value'))}"
    if k == "change":
        return f"when it changes by more than {_fmt(w.get('percent'))}% against the previous period"
    return f"when no new record has come in for {w.get('hours')} hours"


def check_words(every: dict[str, Any]) -> str:
    from services.data_studio import schedules as S
    if (every or {}).get("kind") == "after_copy":
        return "After each copy of the data"
    return S.words(every)


def _fmt(v: Any) -> str:
    if v is None:
        return "nothing"
    if isinstance(v, (int, float)):
        return f"{v:,.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"
    return str(v)


# ── one check ──────────────────────────────────────────────────────────────

def measure(org_id: Any, cat: Any, rule: dict[str, Any], *, allowed: Any) -> dict[str, Any]:
    """The number now (and, for a change, the previous period's), from the Studio copy: {value, previous, latest}."""
    q = dict(rule["watch"]["query"])
    w = rule["when"]
    if w["kind"] == "change":
        q["compare"] = "previous_period"
    if w["kind"] == "stale":
        q = {"from": q["from"], "where": q.get("where") or [], "measures": [{"key": "latest", "aggregation": "max", "field": w["field"]}]}
    out = Q.run(org_id, cat, q, allowed=allowed)
    if out.get("error"):
        raise AlertProblem(out["error"])
    row = (out.get("rows") or [[None]])[0]
    cols = [c["key"] for c in out.get("columns") or []]
    get = (lambda k: row[cols.index(k)] if k in cols else None)
    key = q["measures"][0]["key"]
    if w["kind"] == "stale":
        return {"value": None, "latest": get("latest"), "how": out.get("how") or ""}
    return {"value": get(key), "previous": get(f"{key}__prev") if w["kind"] == "change" else None,
            "how": out.get("how") or ""}


def judge(rule: dict[str, Any], got: dict[str, Any], *, now: dt.datetime) -> tuple[bool, str]:
    """Whether it fires, and the sentence that says so (or what the number is)."""
    name, w = rule["watch"]["name"], rule["when"]
    v = got.get("value")
    if w["kind"] == "stale":
        latest = _when(got.get("latest"))
        if latest is None:
            return True, f"{name}: no record has a date yet."
        hours = (now - latest).total_seconds() / 3600
        ago = f"{int(hours)} hours" if hours < 72 else f"{int(hours // 24)} days"
        return hours > w["hours"], (f"No new {name} for {ago} (the newest is from {latest:%d %b %Y %H:%M})."
                                    if hours > w["hours"] else f"{name}: the newest is from {latest:%d %b %Y %H:%M}.")
    n = float(v) if isinstance(v, (int, float)) else 0.0
    if w["kind"] in ("above", "below"):
        fired = n > w["value"] if w["kind"] == "above" else n < w["value"]
        side = "above" if w["kind"] == "above" else "below"
        return fired, (f"{name} went {side} {_fmt(w['value'])} (now {_fmt(n)})." if fired
                       else f"{name} is {_fmt(n)}, not {side} {_fmt(w['value'])}.")
    prev = got.get("previous")
    p = float(prev) if isinstance(prev, (int, float)) else 0.0
    if p == 0:
        fired = n != 0
        return fired, (f"{name} is {_fmt(n)}, up from nothing in the previous period." if fired
                       else f"{name} is 0, as in the previous period.")
    change = (n - p) / abs(p) * 100
    fired = abs(change) > w["percent"]
    way = "up" if change > 0 else "down"
    return fired, (f"{name} is {way} {_fmt(round(abs(change), 1))}% on the previous period (now {_fmt(n)}, was {_fmt(p)})."
                   if fired else f"{name} moved {_fmt(round(change, 1))}% on the previous period (now {_fmt(n)}).")


def _when(v: Any) -> dt.datetime | None:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day, tzinfo=dt.timezone.utc)
    try:
        d = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


async def check(db: Any, sched: Any, *, tell: bool = True, now: dt.datetime | None = None) -> dict[str, Any]:
    """Check one alert as the person who set it up; tell people on a change of state (or every time, when asked).
    Returns {state, said, value, told, skipped}. `tell=False` is "Check now" from the page: nothing is sent or kept."""
    from models.data_studio import StudioItem, StudioRun
    from services.data_studio import items as I
    from services.data_studio import runner as R
    from services.data_studio import store

    now = now or dt.datetime.now(dt.timezone.utc)
    rule = dict(sched.rule or {})
    if tell and (sched.every or {}).get("kind") == "after_copy":
        copied = float(store.manifest(sched.org_id).get("finished_at") or 0)
        if copied and copied <= float(rule.get("copy_seen") or 0):
            return {"skipped": True, "said": "No new copy since the last check."}
        rule["copy_seen"] = copied or time.time()
    item = await db.get(StudioItem, sched.item_id)
    if item is None or item.deleted_at is not None:
        await stop(db, sched, "What it watched was deleted.")
        return {"state": None, "said": sched.stopped_why}
    reader = await R.reader_for_user(db, sched.org_id, sched.created_by)
    if reader.who is None:
        await stop(db, sched, "The person who set it up is no longer in the organisation.", tell_admins=True)
        return {"state": None, "said": sched.stopped_why}
    ctx = await R.context(db, sched.org_id)
    allowed = await R.slice_for(db, ctx, reader, [rule["watch"]["query"]])
    got = await asyncio.to_thread(measure, sched.org_id, ctx.cat, rule, allowed=allowed)
    fired, said = judge(rule, got, now=now)
    before = sched.state
    state = "firing" if fired else "ok"
    out = {"state": state, "said": said, "value": got.get("value"), "previous": got.get("previous"),
           "how": got.get("how"), "told": 0}
    if not tell:
        return out
    snoozed = sched.snoozed_until is not None and _when(sched.snoozed_until) > now
    speak = (fired and (before != "firing" or rule.get("repeat") == "every")) or (not fired and before == "firing")
    text = said if fired else f"Back to normal: {said}"
    if speak and not snoozed:
        out["told"] = await notify(db, sched, item, title=("Alert: " if fired else "Alert over: ") + rule["watch"]["name"],
                                   text=text, rule=rule)
    rule["last"] = {"value": got.get("value"), "at": now.isoformat()}
    sched.rule, sched.state = rule, state
    problems = rule.pop("problems", None) or []
    sched.last_result = said + (" (snoozed: nobody was told)" if speak and snoozed else "") + \
        "".join(f" — {p}" for p in problems)
    db.add(StudioRun(org_id=sched.org_id, item_id=item.id, kind="alert", status=state, message=said,
                     detail={"schedule": str(sched.id), "value": _plain(got.get("value")),
                             "previous": _plain(got.get("previous")), "told": out["told"], "snoozed": snoozed},
                     started_at=now, ended_at=now))
    if before != state and before is not None:
        await I.event(db, sched.org_id, item.id, "Data Studio", "alert_" + state, {"said": said[:200]})
    return out


def _plain(v: Any) -> Any:
    return v if isinstance(v, (int, float, str, type(None))) else str(v)


# ── telling ────────────────────────────────────────────────────────────────

async def recipients(db: Any, sched: Any) -> set[str]:
    from services.data_studio import clock
    d = sched.deliver or {}
    return set(d.get("emails") or []) | await clock.emails_for(db, sched.org_id, d.get("principals") or [])


async def notify(db: Any, sched: Any, item: Any, *, title: str, text: str, rule: dict[str, Any]) -> int:
    """In the app always; by email when asked; into each chosen Teams or Slack channel. Returns how many were told."""
    from models.auth import PlatformUser
    from services.notification_service import NotificationService

    link = _link(sched.org_id, item, rule)
    emails = await recipients(db, sched)
    users = (await db.execute(select(PlatformUser).where(func.lower(PlatformUser.email).in_(sorted(emails))))).scalars().all() \
        if emails else []
    svc = NotificationService(db)
    for u in users:
        await svc.create(u.id, "studio_alert", title, text, link=link, metadata={"schedule": str(sched.id)})
    told = len(users)
    problems: list[str] = []
    if rule.get("email", True) and emails:
        from config import FORGE_PUBLIC_URL
        from services.email_service import send_with_files
        for e in sorted(emails):
            try:
                await send_with_files(e, title, f"<p>{_html(text)}</p><p><a href='{FORGE_PUBLIC_URL}{link}'>Open it in Data Studio</a></p>"
                                           f"<p style='color:#666'>{_html(words(rule).capitalize())}. "
                                           f"You get this because you were added to this alert.</p>")
            except Exception as exc:  # noqa: BLE001 — the in-app note stands; said on the alert
                logger.warning("[studio] alert email to one person failed: %s", type(exc).__name__)
    for cid in rule.get("channels") or []:
        ok, said = await post_to_channel(db, sched.org_id, cid, f"{title}\n{text}")
        told += 1 if ok else 0
        if not ok:
            problems.append(said)
    rule["problems"] = problems
    return told


def _link(org_id: Any, item: Any, rule: dict[str, Any]) -> str:
    kind = {"report": "reports", "board": "boards"}.get(item.kind)
    if kind:
        return f"/org/{org_id}/data-studio/{kind}/{item.id}"
    return f"/org/{org_id}/data-studio/terms?term={item.id}"


def _html(s: str) -> str:
    import html
    return html.escape(s)


async def post_to_channel(db: Any, org_id: Any, connection_id: str, text: str) -> tuple[bool, str]:
    """One message into a Teams or Slack channel connection. Its address must be the provider's own."""
    from urllib.parse import urlparse

    from services.connections import connectors as C
    from services.connections import runner
    from services.connections import store as S
    from services.connections.builtin import CHANNEL_HOSTS

    try:
        row = await S.get(db, org_id, connection_id)
    except Exception:  # noqa: BLE001
        return False, "Its channel connection was removed."
    connector = C.get(row.connector)
    if connector is None or row.connector not in CHANNEL_HOSTS:
        return False, "That connection is not a Teams or Slack channel."
    keys = await S.keys_of(db, row, "live")
    host = (urlparse(str(keys.get("webhook_url") or "")).hostname or "").lower()
    if urlparse(str(keys.get("webhook_url") or "")).scheme != "https" or not any(
            host == h or (h.startswith(".") and host.endswith(h)) for h in CHANNEL_HOSTS[row.connector]):
        return False, f"{connector.name}'s address is not one of {connector.name.split()[0]}'s own, so Forge did not post there."
    sent = await runner.send(connector, connector.action("post_message").request, keys, {"text": text[:3000]})
    return bool(sent.get("ok")), sent.get("said") or ""


async def stop(db: Any, sched: Any, why: str, *, tell_admins: bool = False) -> None:
    """A schedule turns itself off: it says why, and its owner (or, when they left, the organisation's admins) is told."""
    from models.auth import PlatformUser
    from models.data_studio import StudioItem
    from services.data_studio import clock
    from services.data_studio import items as I
    from services.notification_service import NotificationService

    sched.enabled = False
    sched.stopped_why = why
    sched.last_result = f"Stopped: {why}"
    item = await db.get(StudioItem, sched.item_id)
    name = item.name if item is not None else "a deleted item"
    what = {"alert": "alert", "feed": "scheduled feed"}.get(sched.what, "scheduled export")
    if tell_admins:
        emails = await clock.emails_for(db, sched.org_id, [{"principal_kind": "member_role", "principal_id": "owner"},
                                                           {"principal_kind": "member_role", "principal_id": "admin"}])
        users = (await db.execute(select(PlatformUser).where(func.lower(PlatformUser.email).in_(sorted(emails))))).scalars().all() \
            if emails else []
    else:
        u = await db.get(PlatformUser, sched.created_by)
        users = [u] if u is not None else []
    svc = NotificationService(db)
    link = f"/org/{sched.org_id}/data-studio/health"
    for u in users:
        await svc.create(u.id, "studio_schedule_stopped", f"Your {what} on {name} stopped",
                         f"{why} Turn it back on from Health in Data Studio once it is fixed.", link=link,
                         metadata={"schedule": str(sched.id)})
    if users and not tell_admins:
        from services.email_service import send_with_files
        try:
            await send_with_files(users[0].email, f"Your {what} on {name} stopped",
                             f"<p>{_html(why)}</p><p>Turn it back on from Health in Data Studio once it is fixed.</p>")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[studio] stop email failed: %s", type(exc).__name__)
    await I.event(db, sched.org_id, sched.item_id, "Data Studio", "schedule_stopped", {"why": why[:200], "what": sched.what})


def view(sched: Any, item: Any | None = None) -> dict[str, Any]:
    rule = sched.rule or {}
    return {"id": str(sched.id), "what": sched.what, "item_id": str(sched.item_id),
            "item": None if item is None else {"id": str(item.id), "name": item.name, "kind": item.kind},
            "name": (rule.get("watch") or {}).get("name"), "rule": {k: v for k, v in rule.items() if k not in ("copy_seen",)},
            "words": words(rule) if rule else None, "check": check_words(sched.every), "every": sched.every,
            "state": sched.state, "enabled": sched.enabled, "deliver": sched.deliver,
            "snoozed_until": sched.snoozed_until.isoformat() if sched.snoozed_until else None,
            "next_at": sched.next_at.isoformat() if sched.next_at else None,
            "last_at": sched.last_at.isoformat() if sched.last_at else None,
            "last_result": sched.last_result, "stopped_why": sched.stopped_why, "created_by": str(sched.created_by)}


__all__ = ["AlertProblem", "check", "clean", "every_for", "judge", "measure", "next_check", "notify", "number_query",
           "post_to_channel", "stop", "view", "words"]
