"""The public link is the one door with no sign-in, so it is attacked here the way a stranger would (2026-12-16):
guessing a password or a six-digit code, flooding it, using it to send mail, and putting markup in the email.

Found by reading the route, not by a user: no limit on wrong tries, a slow password hash blocking the whole server,
an unlimited email sender, and a typed name going into an email as markup."""
from __future__ import annotations

import threading

import pytest
from httpx import ASGITransport, AsyncClient

from main import app
from services.data_studio import links as L
from tests.routers.test_data_studio_saved_items_and_sharing import REPORT, studio  # noqa: F401 — the fixture


@pytest.fixture(autouse=True)
def _fresh_counts():
    L.forget_all_tries()
    yield
    L.forget_all_tries()


# ── the counter itself ──────────────────────────────────────────────────────

def test_tries_slide_off_after_their_window_and_never_cross_keys():
    now = [0.0]
    t = L.Tries(3, 60, clock=lambda: now[0])
    for _ in range(3):
        assert not t.spent("a")
        t.add("a")
    assert t.spent("a") and not t.spent("b")
    assert t.wait("a") == 1
    now[0] = 61
    assert not t.spent("a")                                   # the window moved on


def test_the_table_is_capped_so_an_attacker_cannot_grow_it_with_made_up_addresses():
    t = L.Tries(1, 600, keys=50)
    for i in range(500):
        t.add(f"x{i}@example.com")
    assert len(t._seen) <= 50


# ── the route ───────────────────────────────────────────────────────────────

async def _link(studio, **kw):
    o, b = studio.owner, studio.base
    rid = (await o.post(f"{b}/items", json={"kind": "report", "name": "By <b>status</b>", "body": REPORT})).json()["id"]
    made = await o.post(f"{b}/items/{rid}/links", json=kw)
    assert made.status_code == 201, made.text
    return made.json()["token"], made.json()["id"], rid


@pytest.mark.asyncio
async def test_guessing_a_password_is_stopped_and_stopped_for_that_link_only(studio):
    t1, _, _ = await _link(studio, password="s3cret")
    t2, _, _ = await _link(studio, password="other")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for _ in range(20):
            assert (await anyone.post(f"/api/studio-links/{t1}/open", json={"password": "nope"})).status_code == 401
        stopped = await anyone.post(f"/api/studio-links/{t1}/open", json={"password": "s3cret"})   # even the right one waits
        assert stopped.status_code == 429 and "Wait about" in stopped.json()["detail"]
        assert (await anyone.post(f"/api/studio-links/{t2}/open", json={"password": "other"})).status_code == 200
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_a_burst_of_tries_sent_at_once_is_counted_like_tries_sent_one_by_one(studio):
    """2026-12-19 review: the try was counted after the slow hash, so tries sent together all passed the check."""
    import asyncio
    token, _, _ = await _link(studio, password="s3cret")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        got = await asyncio.gather(*[anyone.post(f"/api/studio-links/{token}/open", json={"password": f"guess{i}"}) for i in range(40)])
        codes = [r.status_code for r in got]
        assert codes.count(401) <= 20 and codes.count(429) >= 20, codes
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_the_right_password_does_not_use_up_a_try(studio):
    token, _, _ = await _link(studio, password="s3cret")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for _ in range(25):
            assert (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "s3cret"})).status_code == 200
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_a_few_slips_do_not_lock_out_the_right_person(studio):
    token, _, _ = await _link(studio, password="s3cret")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for _ in range(5):
            await anyone.post(f"/api/studio-links/{token}/open", json={"password": "typo"})
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "s3cret"})).status_code == 200
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_the_password_hash_never_runs_on_the_event_loop(studio, monkeypatch):
    token, _, _ = await _link(studio, password="s3cret")
    ran_on = []
    real = L.password_ok

    def spy(stored, given):
        ran_on.append(threading.current_thread() is threading.main_thread())
        return real(stored, given)

    monkeypatch.setattr(L, "password_ok", spy)
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"password": "s3cret"})).status_code == 200
    finally:
        await anyone.aclose()
    assert ran_on == [False]                                  # a worker thread, so a flood of tries cannot freeze the server


@pytest.mark.asyncio
async def test_guessing_the_six_digit_code_is_stopped_per_address(studio, monkeypatch):
    token, _, _ = await _link(studio, email_domain="example.com")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for i in range(10):
            r = await anyone.post(f"/api/studio-links/{token}/open", json={"email": "boss@example.com", "code": f"{i:06d}"})
            assert r.status_code == 401
        blocked = await anyone.post(f"/api/studio-links/{token}/open", json={"email": "boss@example.com", "code": "000000"})
        assert blocked.status_code == 429
        # the same address in other capitals/spaces is the same address
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"email": "  BOSS@example.com ", "code": "1"})).status_code == 429
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_a_right_code_opens_and_a_wrong_domain_is_refused_without_counting(studio):
    token, lid, rid = await _link(studio, email_domain="example.com")
    code = L.code_for(lid, "kim@example.com")
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"email": "kim@example.com", "code": code})).status_code == 200
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"email": "kim@evil.com", "code": code})).status_code == 401
    finally:
        await anyone.aclose()


@pytest.mark.asyncio
async def test_the_code_sender_cannot_be_used_to_flood_an_inbox_and_escapes_the_name(studio, monkeypatch):
    token, _, _ = await _link(studio, email_domain="example.com")
    sent = []

    async def fake_send(to, subject, body, *a, **k):
        sent.append((to, subject, body))

    monkeypatch.setattr("services.email_service.send_with_files", fake_send)
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for _ in range(3):
            assert (await anyone.post(f"/api/studio-links/{token}/code", json={"email": "kim@example.com"})).status_code == 202
        again = await anyone.post(f"/api/studio-links/{token}/code", json={"email": "Kim@example.com"})
        assert again.status_code == 429                      # a fourth in ten minutes, however it is capitalised
        assert (await anyone.post(f"/api/studio-links/{token}/code", json={"email": "lee@example.com"})).status_code == 202
        assert (await anyone.post(f"/api/studio-links/{token}/code", json={"email": "x@evil.com"})).status_code == 403
    finally:
        await anyone.aclose()
    assert len(sent) == 4
    body = sent[0][2]
    assert "<b>status</b>" not in body and "&lt;b&gt;status&lt;/b&gt;" in body     # the name is text, not markup


@pytest.mark.asyncio
async def test_a_huge_email_is_cut_before_it_is_kept(studio):
    token, _, rid = await _link(studio)
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await anyone.post(f"/api/studio-links/{token}/open", json={"email": "a" * 5000 + "@example.com"})).status_code == 200
    finally:
        await anyone.aclose()
    trail = (await studio.owner.get(f"{studio.base}/items/{rid}/activity")).json()
    opened = [e for e in (trail if isinstance(trail, list) else trail.get("events", [])) if e.get("what") == "link_opened" or e.get("kind") == "link_opened"]
    assert all(len(str((e.get("detail") or e.get("meta") or {}).get("email") or "")) <= 254 for e in opened)


@pytest.mark.asyncio
async def test_hostile_filters_on_an_editable_link_are_refused_in_words_never_run(studio):
    token, _, _ = await _link(studio, mode="edit")
    evil = [{"field": "status'); DROP TABLE x;--", "op": "is", "value": "Open"},
            {"field": "status", "op": "is; DELETE", "value": "Open"},
            {"label": "Status", "value": {"$ne": 1}},
            "not even an object"]
    anyone = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        for f in evil:
            r = await anyone.post(f"/api/studio-links/{token}/open", json={"filters": [f]})
            assert r.status_code < 500, (f, r.text)
        r = await anyone.post(f"/api/studio-links/{token}/open", json={"period": "'; DROP TABLE x;--"})
        assert r.status_code < 500
    finally:
        await anyone.aclose()


# ── two workers share one count ─────────────────────────────────────────────────────────────────

class _SortedSets:
    """Just enough of Redis's sorted sets for `Tries` (one shared instance = one Redis server)."""

    def __init__(self):
        self.data = {}

    def zadd(self, k, m):
        self.data.setdefault(k, {}).update(m)

    def zremrangebyscore(self, k, lo, hi):
        self.data[k] = {m: sc for m, sc in self.data.get(k, {}).items() if not (lo <= sc <= hi)}

    def zcard(self, k):
        return len(self.data.get(k, {}))

    def zpopmax(self, k):
        d = self.data.get(k, {})
        if d:
            d.pop(max(d, key=d.get))

    def zrange(self, k, a, b, withscores=False):
        return sorted(self.data.get(k, {}).items(), key=lambda x: x[1])[a:b + 1]

    def expire(self, k, s):
        pass

    def scan_iter(self, pattern):
        return [k for k in list(self.data) if k.startswith(pattern.rstrip("*"))]

    def delete(self, k):
        self.data.pop(k, None)


def test_a_second_worker_does_not_get_the_limit_again(monkeypatch):
    """The image runs two workers. Tries counted in one worker's memory must stop the other worker's too."""
    L.Tries._client = _SortedSets()
    try:
        worker_a = L.Tries(3, 600, name="t_shared")
        worker_b = L.Tries(3, 600, name="t_shared")  # a second process: its own memory, the same Redis
        for _ in range(3):
            worker_a.add("link-1")
        assert worker_a.spent("link-1")
        assert worker_b.spent("link-1"), "the other worker started counting from zero"
        assert not worker_b.spent("link-2")
        worker_b.give_back("link-1")
        assert not worker_b.spent("link-1")
        worker_a.forget()
        assert not worker_b.spent("link-1")
    finally:
        L.Tries._client = None


def test_a_redis_that_does_not_answer_leaves_each_worker_counting_alone(monkeypatch):
    class Dead:
        def __getattr__(self, name):
            raise ConnectionError("no redis")

    L.Tries._client = Dead()
    try:
        t = L.Tries(2, 600, name="t_dead")
        t.add("k")
        t.add("k")
        assert t.spent("k")  # still limited, from this process's own count
    finally:
        L.Tries._client = None
