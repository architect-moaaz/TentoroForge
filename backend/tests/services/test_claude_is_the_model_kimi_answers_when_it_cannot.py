"""Claude is the model; Kimi answers only when Claude cannot serve the call (2026-12-07).

When the account has no credit, the key is refused, or the service is overloaded or down, the same request goes to Kimi
through Moonshot's Claude-compatible endpoint. A malformed request or a refusal is never handed on: Kimi would fail the
same way and the real error would be hidden.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from services import model_fallback
from services.blueprint.executors import AnthropicModel


def _error(cls, status: int, message: str):
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return cls(message, response=response, body=None)


NO_CREDIT = lambda: _error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the API")  # noqa: E731
BAD_REQUEST = lambda: _error(anthropic.BadRequestError, 400, "messages: field required")  # noqa: E731


@pytest.fixture
def kimi(monkeypatch):
    monkeypatch.setenv("KIMI_API_KEY", "test-kimi-key")
    monkeypatch.delenv("FORGE_MODEL_FALLBACK", raising=False)


def test_it_is_on_only_with_a_kimi_key_and_can_be_turned_off(monkeypatch):
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)
    assert model_fallback.fallback() is None
    monkeypatch.setenv("KIMI_API_KEY", "k")
    to = model_fallback.fallback()
    assert to and to.model == "kimi-k3" and to.base_url == "https://api.moonshot.ai/anthropic"
    monkeypatch.setenv("FORGE_MODEL_FALLBACK", "off")
    assert model_fallback.fallback() is None


def test_only_claude_being_unable_hands_the_call_on():
    assert model_fallback.should_fall_back(NO_CREDIT())
    assert model_fallback.should_fall_back(_error(anthropic.AuthenticationError, 401, "invalid x-api-key"))
    assert model_fallback.should_fall_back(_error(anthropic.RateLimitError, 429, "rate limited"))
    assert model_fallback.should_fall_back(_error(anthropic.InternalServerError, 500, "boom"))
    assert not model_fallback.should_fall_back(BAD_REQUEST()), "a wrong request is wrong at Kimi too"
    assert not model_fallback.should_fall_back(ValueError("not the service"))


class _Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _reply(text: str):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                                 cache_creation_input_tokens=0))


class _Client:
    def __init__(self, fail=None, text: str = "{}"):
        self.fail, self.text, self.asked = fail, text, []
        self.messages = self

    def stream(self, **kwargs):
        self.asked.append(kwargs)
        if self.fail is not None:
            raise self.fail
        return _Stream(_reply(self.text))


def _model(monkeypatch, claude: _Client, kimi_client: _Client) -> AnthropicModel:
    m = AnthropicModel(model="claude-sonnet-5", enforces_schema=True)
    m._client = claude
    monkeypatch.setattr(model_fallback, "anthropic_client", lambda to, **kw: kimi_client)
    monkeypatch.setattr(AnthropicModel, "_drain", lambda self, stream: stream.response)
    return m


def test_an_agent_call_claude_cannot_pay_for_is_answered_by_kimi(monkeypatch, kimi):
    claude, backup = _Client(fail=NO_CREDIT()), _Client(text=json.dumps({"answer": "from kimi"}))
    reply = _model(monkeypatch, claude, backup)(system="s", user="u", schema={"type": "object"})
    assert json.loads(reply.text) == {"answer": "from kimi"}
    assert backup.asked[0]["model"] == "kimi-k3" and claude.asked[0]["model"] == "claude-sonnet-5"
    assert reply.usage.model == "kimi-k3", "the spend is recorded against the model that answered"


def test_a_wrong_request_is_not_handed_to_kimi(monkeypatch, kimi):
    claude, backup = _Client(fail=BAD_REQUEST()), _Client()
    with pytest.raises(anthropic.BadRequestError):
        _model(monkeypatch, claude, backup)(system="s", user="u", schema={"type": "object"})
    assert backup.asked == []


def test_without_a_kimi_key_claude_s_error_is_the_answer(monkeypatch):
    monkeypatch.delenv("KIMI_API_KEY", raising=False)
    monkeypatch.delenv("MOONSHOT_API_KEY", raising=False)
    claude, backup = _Client(fail=NO_CREDIT()), _Client()
    with pytest.raises(anthropic.BadRequestError):
        _model(monkeypatch, claude, backup)(system="s", user="u", schema={"type": "object"})
    assert backup.asked == []


def test_smith_s_chat_has_kimi_behind_claude(monkeypatch, kimi):
    from services.llm_client import _chat_model
    chat = _chat_model("claude-key", model="claude-opus-5", max_tokens=100, temperature=None, timeout=30)
    assert type(chat).__name__ == "RunnableWithFallbacks"
    assert chat.runnable.model == "claude-opus-5"
    assert chat.fallbacks[0].model == "kimi-k3"
    monkeypatch.setenv("FORGE_MODEL_FALLBACK", "off")
    assert type(_chat_model("claude-key", model="claude-opus-5", max_tokens=100, temperature=None,
                            timeout=30)).__name__ == "ChatAnthropic"


def test_smith_s_chat_hands_on_a_400_only_when_it_says_no_credit(monkeypatch, kimi):
    """A wrong Smith request is reported as Claude said it, never re-sent to Kimi (code review, 2026-12-15)."""
    from services.llm_client import _chat_model
    chat = _chat_model("claude-key", model="claude-opus-5", max_tokens=100, temperature=None, timeout=30)
    handled = chat.exceptions_to_handle
    assert isinstance(NO_CREDIT(), handled)
    assert not isinstance(BAD_REQUEST(), handled)
