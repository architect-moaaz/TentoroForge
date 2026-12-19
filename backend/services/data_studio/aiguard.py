"""When the AI provider fails, a person is told so calmly; the provider's own words stay in the log.

Found in the browser (2026-12-16): Ask returned a 500 whose message was the vendor's raw error, with the provider's
account and key identifiers in it. Everything in Data Studio that asks a model goes through `ai_guard`.
"""
from __future__ import annotations

import contextlib
import logging
from typing import Iterator

from fastapi import HTTPException

logger = logging.getLogger(__name__)

WORDS = "The AI helper is not available right now, so I could not turn that into an answer. Try again in a few minutes."


def _is_provider_failure(exc: BaseException) -> bool:
    mod = type(exc).__module__.split(".")[0]
    name = type(exc).__name__
    return mod in ("anthropic", "openai", "httpx", "httpcore", "google", "boto3", "botocore") or any(
        w in name for w in ("RateLimit", "APIError", "APIStatus", "APIConnection", "Overloaded", "Timeout", "Quota"))


@contextlib.contextmanager
def ai_guard() -> Iterator[None]:
    try:
        yield
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        if not _is_provider_failure(exc):
            raise
        logger.warning("[studio] the AI provider failed: %s: %s", type(exc).__name__, str(exc)[:300])
        raise HTTPException(status_code=503, detail=WORDS) from None


async def ai_thread(fn, *args, **kwargs):
    """`asyncio.to_thread(fn, …)` for a call that asks a model: a provider failure becomes a calm 503."""
    import asyncio

    def run():
        with ai_guard():
            return fn(*args, **kwargs)
    return await asyncio.to_thread(run)
