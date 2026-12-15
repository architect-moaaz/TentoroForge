"""Claude is the model; Kimi answers only when Claude cannot.

Every agent call (`blueprint.executors.AnthropicModel`) and every Smith chat call (`llm_client`) goes to Claude. When
Claude cannot serve the call at all — the account has no credit, the key is refused, the service is overloaded or down,
the network or the wait failed — the same request goes to Kimi, through Moonshot's Claude-compatible endpoint, so the
same code, schema and streaming work unchanged (the endpoint `scripts/todo/run_backend_kimi.py` already runs the whole
backend on). A refusal, a malformed request or an answer that does not fit is NOT a reason: Kimi would fail the same
way, and the real error must be seen.

On when `KIMI_API_KEY` is set; `FORGE_MODEL_FALLBACK=off` turns it off.
`FORGE_FALLBACK_MODEL` (default `kimi-k3`) and `FORGE_FALLBACK_BASE_URL` choose where it goes.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "kimi-k3"
DEFAULT_BASE_URL = "https://api.moonshot.ai/anthropic"
#: Words in a 400 that mean "this account cannot pay", not "this request is wrong".
_NO_CREDIT = ("credit balance", "billing", "insufficient", "quota")


@dataclass(frozen=True)
class Fallback:
    model: str
    base_url: str
    api_key: str


def fallback() -> Fallback | None:
    """Where a call goes when Claude cannot take it, or None when there is nowhere."""
    if os.environ.get("FORGE_MODEL_FALLBACK", "").strip().lower() in ("off", "0", "false", "no"):
        return None
    key = (os.environ.get("KIMI_API_KEY") or os.environ.get("MOONSHOT_API_KEY") or "").strip()
    if not key:
        return None
    return Fallback(model=os.environ.get("FORGE_FALLBACK_MODEL", "").strip() or DEFAULT_MODEL,
                    base_url=os.environ.get("FORGE_FALLBACK_BASE_URL", "").strip() or DEFAULT_BASE_URL,
                    api_key=key)


def is_claude(model: str) -> bool:
    return str(model or "").startswith("claude")


def unavailable_errors() -> tuple[type[BaseException], ...]:
    """The SDK's errors that say Claude could not serve the call (not that the call was wrong)."""
    import anthropic

    names = ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "InternalServerError",
             "OverloadedError", "APIConnectionError", "APITimeoutError")
    return tuple(getattr(anthropic, n) for n in names if hasattr(anthropic, n))


def should_fall_back(exc: BaseException) -> bool:
    """Whether this failure means Claude cannot serve the call, so Kimi should try."""
    import anthropic

    if isinstance(exc, unavailable_errors()):
        return True
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and status >= 500:
        return True
    if isinstance(exc, getattr(anthropic, "BadRequestError", ())):
        return any(w in str(exc).lower() for w in _NO_CREDIT)
    return False


class _NoCreditCheck(type):
    def __instancecheck__(cls, exc: object) -> bool:
        import anthropic

        return isinstance(exc, getattr(anthropic, "BadRequestError", ())) and any(
            w in str(exc).lower() for w in _NO_CREDIT)


class NoCredit(Exception, metaclass=_NoCreditCheck):
    """`isinstance(exc, NoCredit)`: a 400 that says the account cannot pay. For a fallback chain that takes exception
    TYPES (langchain's `with_fallbacks`): any other 400 is the request's fault and must be seen, not sent to Kimi."""


def note(exc: BaseException, to: Fallback) -> None:
    logger.warning("[model] Claude could not serve the call (%s: %s); asking %s instead",
                   type(exc).__name__, str(exc)[:200], to.model)


def anthropic_client(to: Fallback, **kwargs: Any) -> Any:
    """An Anthropic SDK client pointed at the fallback endpoint."""
    import anthropic

    return anthropic.Anthropic(api_key=to.api_key, base_url=to.base_url, **kwargs)
