"""Rate limiting middleware — in-memory token bucket with per-IP tracking."""

import re
import time
import logging
from collections import defaultdict
from dataclasses import dataclass, field

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from middleware.phone_paths import is_phone_picture

_TEMPLATE_SHOT = re.compile(r"^/api/project-templates/[0-9a-f]{32}/screenshots/[0-9a-f]{32}$")
logger = logging.getLogger(__name__)


def _signed_in(request: Request) -> bool:
    """A bearer that verifies: a made-up header is no one."""
    from middleware.live_activity import _identify
    return _identify(request) is not None

#: What one caller may ask of one project's phone picture. A page is a dozen files at once and an iframe cannot wait and retry, so the
#: burst is generous; but it is a limit (PR #28 review, 2026-10-22: the picture was exempt from any).
PICTURE_PER_MINUTE = 900
PICTURE_BURST = 240


@dataclass
class TokenBucket:
    rate: float  # tokens per second
    capacity: float
    tokens: float = field(init=False)
    last_refill: float = field(init=False)

    def __post_init__(self):
        self.tokens = self.capacity
        self.last_refill = time.monotonic()

    def consume(self) -> bool:
        now = time.monotonic()
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self.last_refill = now

        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


def _is_remote_run(token: str) -> bool:
    """Whether a remote verify run with this token exists (on disk, so on any worker). Never raises."""
    try:
        from services import remote_verify
        return (remote_verify._dir(token) / "state.json").is_file()
    except Exception:  # noqa: BLE001 — not a run: the general limit applies
        return False


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-IP rate limiting using an in-memory token bucket.

    Args:
        app: ASGI application
        requests_per_minute: Max requests per minute per IP (default 120)
        burst: Max burst size (default 20)
    """

    def __init__(self, app, requests_per_minute: int = 1200, burst: int = 200):
        super().__init__(app)
        self.rate = requests_per_minute / 60.0
        self.capacity = burst
        self._buckets: dict[str, TokenBucket] = defaultdict(
            lambda: TokenBucket(rate=self.rate, capacity=self.capacity)
        )
        self._cleanup_counter = 0

    async def dispatch(self, request: Request, call_next):
        # Skip rate limiting for health checks
        if request.url.path in ("/health", "/ready", "/metrics"):
            return await call_next(request)
        # An app's event batches arrive from one server address at up to hundreds of requests a second: the per-IP bucket here would
        # refuse them. That route has its own per-KEY limit, and a per-IP limit on FAILED keys only (services/agent_insights_ingest.py).
        if request.url.path == "/api/insights/ingest":
            return await call_next(request)
        # SSE streams: one connection lives for minutes but the browser
        # frequently reopens them (nav, HMR, StrictMode double-mount).
        # Counting each reopen against the bucket starves the whole chat
        # UI when the user only pinged the tab a few times. Skip.
        p = request.url.path
        # The phone preview's pictures: a page is a dozen files at once, and an iframe has no way to wait and retry. Its own, larger
        # bucket per caller and project, not the exemption it was.
        if is_phone_picture(p):
            key = f"picture:{self._get_client_ip(request)}:{p.split('/')[3]}"
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = self._buckets[key] = TokenBucket(rate=PICTURE_PER_MINUTE / 60.0, capacity=PICTURE_BURST)
            if not bucket.consume():
                logger.warning("Rate limit exceeded for a phone picture: %s", key)
                return JSONResponse(status_code=429, content={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests."}},
                                    headers={"Retry-After": "5"})
            return await call_next(request)
        # A run handed to the person's computer: its browser loads a page as dozens of files and every one comes through here.
        # Its own, larger bucket per caller AND run, and only for a run that exists: keyed by the path's token alone, any caller
        # who changed that segment got a fresh bucket each time and was never counted at all (PR #39 review, 2026-12-02).
        # Anything else under the prefix (the runner's download, a token that is no run) counts like any other request.
        token = p.split("/")[3] if p.startswith("/api/remote-verify/") and p.count("/") >= 4 else ""
        if token and _is_remote_run(token):
            key = f"remote-verify:{self._get_client_ip(request)}:{token}"
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = self._buckets[key] = TokenBucket(rate=PICTURE_PER_MINUTE / 60.0, capacity=PICTURE_BURST)
            if not bucket.consume():
                logger.warning("Rate limit exceeded for a remote verify run: %s", key[:30])
                return JSONResponse(status_code=429, content={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests."}},
                                    headers={"Retry-After": "2"})
            return await call_next(request)
        if p.endswith("/events") or p.endswith("/verify/events") or p.endswith("/stream"):
            return await call_next(request)
        # A template's screenshots: one per card on the Templates page, so a
        # Gallery of twenty templates spent the whole burst on its pictures
        # and the rest drew as broken images (2026-10-17). Each is a signed-in,
        # visibility-checked read of one small file the browser then caches.
        # Only a caller who says who they are: an anonymous one counts like
        # any other request (PR #29 review).
        if (request.method == "GET" and _TEMPLATE_SHOT.match(p)
                and _signed_in(request)):
            return await call_next(request)

        client_ip = self._get_client_ip(request)
        bucket = self._buckets[client_ip]

        if not bucket.consume():
            logger.warning("Rate limit exceeded for IP %s on %s", client_ip, request.url.path)
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests. Please try again later."}},
                headers={"Retry-After": str(int(60 / self.rate))},
            )

        # Periodic cleanup of old buckets
        self._cleanup_counter += 1
        if self._cleanup_counter >= 1000:
            self._cleanup_old_buckets()
            self._cleanup_counter = 0

        return await call_next(request)

    def _get_client_ip(self, request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _cleanup_old_buckets(self):
        now = time.monotonic()
        stale_keys = [
            k for k, v in self._buckets.items()
            if now - v.last_refill > 300  # 5 minutes idle
        ]
        for k in stale_keys:
            del self._buckets[k]
