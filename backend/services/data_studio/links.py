"""Anyone-with-the-link (spec §4.3).

A link opens one board or report, never a source, dataset or feed. It has no
app role, so it always shows the cut chosen when it was made ("Hotel A only"),
the same rows to everyone who opens it; sensitive fields are never in the copy
at all. It may expire, ask for a password, or ask for a one-time code sent to
an address at one email domain. Only its hash is kept; turning it off works at
once; every open and export through it is in the trail.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import math
import os
import secrets
import time
from collections import deque
from typing import Any

LINKABLE = ("board", "report")
CODE_MINUTES = 10


def mint() -> tuple[str, str, str]:
    """(token, its hash, its last four) — the token is shown once and never kept."""
    token = secrets.token_urlsafe(24)
    return token, digest(token), token[-4:]


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(key).decode()


def password_ok(stored: str | None, given: str | None) -> bool:
    if not stored:
        return True
    try:
        _, salt, key = stored.split("$")
        got = hashlib.scrypt((given or "").encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(key))
    except (ValueError, TypeError):
        return False


def _secret() -> bytes:
    s = os.environ.get("FORGE_INTEGRATIONS_SECRET") or os.environ.get("JWT_SECRET") or os.environ.get("SECRET_KEY") or ""
    if not s:
        raise RuntimeError("The platform has no secret to sign one-time codes with.")
    return s.encode()


def code_for(link_id: Any, email: str, at: float | None = None) -> str:
    """A six-digit code for one address and one link, good for about ten minutes.
    Nothing is stored: the code is a signature of the link, the address and the time."""
    window = int((at or time.time()) // (CODE_MINUTES * 60))
    mac = hmac.new(_secret(), f"{link_id}|{email.lower().strip()}|{window}".encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(mac[:4], 'big') % 1_000_000:06d}"


def code_ok(link_id: Any, email: str, code: str) -> bool:
    now = time.time()
    return any(hmac.compare_digest(code_for(link_id, email, now - k * CODE_MINUTES * 60), (code or "").strip())
               for k in (0, 1))


def email_fits(domain: str | None, email: str | None) -> bool:
    if not domain:
        return True
    e = (email or "").strip().lower()
    return "@" in e and e.rsplit("@", 1)[1] == domain.strip().lower().lstrip("@")


def usable(link: Any) -> str | None:
    """Why a link cannot open now, or None."""
    if link is None or link.revoked_at is not None:
        return "This link was turned off."
    ends = link.expires_at
    if ends is not None and ends.tzinfo is None:       # a database that drops the zone stored UTC
        ends = ends.replace(tzinfo=dt.timezone.utc)
    if ends is not None and ends < dt.datetime.now(dt.timezone.utc):
        return "This link has expired. Ask the person who sent it for a new one."
    return None


def describe(link: Any) -> dict[str, Any]:
    return {"id": str(link.id), "last4": link.last4, "cut": link.cut or [], "cut_label": link.cut_label,
            "mode": link.mode, "expires_at": link.expires_at.isoformat() if link.expires_at else None,
            "password": bool(link.password_hash), "email_domain": link.email_domain,
            "allow_export": link.allow_export, "opens": link.opens,
            "revoked": link.revoked_at is not None, "created_at": link.created_at.isoformat() if link.created_at else None}


class Tries:
    """A sliding count of recent events per key.

    Guessing a password or a six-digit code is the one way into a link without the owner's say, so wrong
    tries are counted per link (and per address for codes), never per IP: a caller chooses its own
    `X-Forwarded-For`, but cannot choose which link it is guessing at. Keys come from the caller (an
    email address), so the in-process table is capped: the oldest keys go first.

    The image runs more than one worker, and a count kept in one worker's memory lets a guesser have the limit
    again in every other worker. So a counter given a `name` also keeps its tries in Redis, shared by all
    workers; the larger of the two counts decides. With no Redis (or one that stops answering) each worker
    counts alone, as before: the limit never fails open to "no limit"."""

    def __init__(self, limit: int, seconds: float, *, keys: int = 20_000, clock: Any = time.monotonic,
                 name: str | None = None) -> None:
        self.limit, self.seconds, self.keys, self._clock = limit, seconds, keys, clock
        self._seen: dict[str, deque[float]] = {}
        # a counter with its own clock is a test's; only the real one is shared
        self._name = name if clock is time.monotonic else None
        self._down_until = 0.0

    # -- the shared part -------------------------------------------------------------------------
    _client: Any = None

    @classmethod
    def _redis(cls) -> Any:
        if cls._client is None:
            import redis

            from config import REDIS_URL

            cls._client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=0.3, socket_timeout=0.3)
        return cls._client

    def _shared(self, do: Any, default: Any = None) -> Any:
        """Run `do(redis, key_prefix)`; if Redis does not answer, say so once and use this process's count for 30 s."""
        if not self._name or time.time() < self._down_until:
            return default
        try:
            return do(self._redis(), f"studio:tries:{self._name}:")
        except Exception:  # noqa: BLE001
            self._down_until = time.time() + 30
            return default

    # -- the count -------------------------------------------------------------------------------
    def _fresh(self, key: str) -> deque[float]:
        q = self._seen.get(key)
        if q is None:
            return deque()
        cutoff = self._clock() - self.seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            self._seen.pop(key, None)
        return q

    def _shared_count(self, key: str) -> int:
        def do(r: Any, p: str) -> int:
            r.zremrangebyscore(p + key, 0, time.time() - self.seconds)
            return int(r.zcard(p + key))
        return self._shared(do, 0) or 0

    def spent(self, key: str) -> bool:
        """Whether this key has used up its tries for now."""
        return max(len(self._fresh(key)), self._shared_count(key)) >= self.limit

    def give_back(self, key: str) -> None:
        """Take back the latest try under this key (one counted before it could be judged, then found right)."""
        q = self._seen.get(key)
        if q:
            q.pop()
        self._shared(lambda r, p: r.zpopmax(p + key))

    def add(self, key: str) -> None:
        q = self._fresh(key)
        q.append(self._clock())
        self._seen[key] = q
        while len(self._seen) > self.keys:
            self._seen.pop(next(iter(self._seen)))

        def do(r: Any, p: str) -> None:
            now = time.time()
            r.zadd(p + key, {f"{now}:{secrets.token_hex(4)}": now})
            r.expire(p + key, int(self.seconds) + 5)
        self._shared(do)

    def wait(self, key: str) -> int:
        """Whole minutes until the oldest try ages out (at least one)."""
        q = self._fresh(key)
        mine = (q[0] + self.seconds - self._clock()) if q else 0.0

        def do(r: Any, p: str) -> float:
            oldest = r.zrange(p + key, 0, 0, withscores=True)
            return (oldest[0][1] + self.seconds - time.time()) if oldest else 0.0
        theirs = self._shared(do, 0.0) or 0.0
        left = max(mine, theirs)
        return max(1, math.ceil(left / 60)) if left > 0 else 1

    def forget(self) -> None:
        self._seen.clear()

        def do(r: Any, p: str) -> None:
            for k in r.scan_iter(p + "*"):
                r.delete(k)
        self._shared(do)


#: Wrong passwords on one link; wrong codes on one link and on one address of it; codes sent to one address and by one link.
WRONG_PASSWORDS = Tries(20, 600, name="wrong_passwords")
WRONG_CODES_LINK = Tries(60, 600, name="wrong_codes_link")
WRONG_CODES_ADDRESS = Tries(10, 600, name="wrong_codes_address")
CODES_TO_ADDRESS = Tries(3, 600, name="codes_to_address")
CODES_BY_LINK = Tries(30, 3600, name="codes_by_link")


def forget_all_tries() -> None:
    for t in (WRONG_PASSWORDS, WRONG_CODES_LINK, WRONG_CODES_ADDRESS, CODES_TO_ADDRESS, CODES_BY_LINK):
        t.forget()
