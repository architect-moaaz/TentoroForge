"""Two-step sign-in for Forge itself (missing-features list, 2026-12-23). Once it is on, the right password alone
gives a five-minute ticket, not a session; the code from the authenticator app (or a recovery code) finishes the
sign-in. A code works once, a recovery code works once, and it is turned off only with a code."""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from main import app
from services import two_step as TS

LOGIN = {"email": "test@example.com", "password": "Testpass123"}


@pytest.fixture(autouse=True)
def _sealing_key(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "x" * 32)


def test_codes_follow_rfc_6238():
    # RFC 6238 appendix B, SHA-1, secret "12345678901234567890", eight digits truncated to the last six
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert TS.code_at(secret, 59 // 30) == "287082"
    assert TS.code_at(secret, 1111111109 // 30) == "081804"
    assert TS.check(secret, "287082", last_step=None, at=59) == 1
    assert TS.check(secret, "287082", last_step=1, at=59) is None, "a code works once"
    assert TS.check(secret, "287082", last_step=None, at=59 + 90) is None, "an old code is refused"


async def _turn_on(c: AsyncClient) -> tuple[str, list[str]]:
    setup = (await c.post("/api/auth/two-step/setup")).json()
    assert setup["link"].startswith("otpauth://totp/Forge%3Atest%40example.com?secret=")
    assert (await c.post("/api/auth/two-step/on", json={"code": "000000"})).status_code == 422
    on = await c.post("/api/auth/two-step/on", json={"code": TS.code_at(setup["secret"], TS.step_now())})
    assert on.status_code == 200, on.text
    return setup["secret"], on.json()["recovery_codes"]


@pytest.mark.asyncio
async def test_with_it_on_a_password_alone_does_not_sign_in(auth_client):
    secret, codes = await _turn_on(auth_client)
    assert len(codes) == 10 and (await auth_client.get("/api/auth/me")).json()["two_step"] is True
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anyone:
        first = (await anyone.post("/api/auth/login", json=LOGIN)).json()
        assert first["two_step_required"] and first["access_token"] is None
        assert (await anyone.get("/api/auth/me", headers={"Authorization": f"Bearer {first['two_step_token']}"})).status_code == 401, \
            "the ticket is not a session"
        wrong = await anyone.post("/api/auth/login/two-step", json={"two_step_token": first["two_step_token"], "code": "123456"})
        assert wrong.status_code == 401
        # the setup's code was spent turning it on, so the next step's code is the one that signs in
        code = TS.code_at(secret, TS.step_now() + 1)
        done = await anyone.post("/api/auth/login/two-step", json={"two_step_token": first["two_step_token"], "code": code})
        assert done.status_code == 200 and done.json()["access_token"], done.text
        again = (await anyone.post("/api/auth/login", json=LOGIN)).json()
        replay = await anyone.post("/api/auth/login/two-step", json={"two_step_token": again["two_step_token"], "code": code})
        assert replay.status_code == 401, "the same code does not work twice"
        rec = await anyone.post("/api/auth/login/two-step", json={"two_step_token": again["two_step_token"], "code": codes[0].upper()})
        assert rec.status_code == 200, "a recovery code works, whatever its case"
        third = (await anyone.post("/api/auth/login", json=LOGIN)).json()
        assert (await anyone.post("/api/auth/login/two-step", json={"two_step_token": third["two_step_token"], "code": codes[0]})).status_code == 401
    assert (await auth_client.get("/api/auth/two-step")).json()["recovery_left"] == 9


@pytest.mark.asyncio
async def test_it_is_turned_off_only_with_a_code(auth_client):
    secret, codes = await _turn_on(auth_client)
    assert (await auth_client.post("/api/auth/two-step/off", json={"code": "000000"})).status_code == 422
    assert (await auth_client.post("/api/auth/two-step/setup")).status_code == 409
    off = await auth_client.post("/api/auth/two-step/off", json={"code": codes[3]})
    assert off.status_code == 200 and off.json() == {"on": False}
    first = (await auth_client.post("/api/auth/login", json=LOGIN)).json()
    assert first["access_token"] and not first["two_step_required"]


@pytest.mark.asyncio
async def test_new_recovery_codes_replace_the_old(auth_client):
    secret, codes = await _turn_on(auth_client)
    fresh = await auth_client.post("/api/auth/two-step/recovery-codes", json={"code": TS.code_at(secret, TS.step_now() + 1)})
    assert fresh.status_code == 200 and set(fresh.json()["recovery_codes"]).isdisjoint(codes)
    assert (await auth_client.post("/api/auth/two-step/off", json={"code": codes[0]})).status_code == 422


def test_recovery_codes_are_kept_only_as_hashes():
    codes, hashes = TS.new_recovery_codes()
    assert all(c not in h for c, h in zip(codes, hashes)) and len(set(codes)) == 10
    assert TS.use_recovery(hashes, codes[2]) == hashes[:2] + hashes[3:]
    assert TS.use_recovery(hashes, "nope-nope") is None
