"""A failing AI provider is a calm 503 in words, never a 500 carrying the vendor's account details (2026-12-16)."""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401


class AnthropicRateLimitError(Exception):
    pass


AnthropicRateLimitError.__module__ = "anthropic"
SECRET = "org-02aa2469fb13478b88baca7cb998721f <ak-fcikr563nm4i11fia5j1>"


@pytest.mark.asyncio
async def test_ask_and_the_other_ai_routes_say_it_calmly(studio, monkeypatch):
    from services.data_studio import ask as AI

    def boom(*a, **k):
        raise AnthropicRateLimitError(f"429 account {SECRET} is suspended")

    for name in ("ask", "formula_from_words", "draft_board"):
        monkeypatch.setattr(AI, name, boom)
    o, b = studio.owner, studio.base
    for method, path, body in (("POST", "/ask", {"question": "how many claims?"}),
                               ("POST", "/formula/words", {"record": "ab12.claims", "words": "double the payout"}),
                               ("POST", "/boards/draft", {"for_whom": "managers"})):
        r = await o.request(method, b + path, json=body)
        assert r.status_code == 503, (path, r.status_code, r.text[:150])
        assert "not available right now" in r.json()["detail"] and "org-02aa" not in r.text and "ak-" not in r.text


def test_only_provider_failures_are_softened():
    from services.data_studio.aiguard import ai_guard

    with pytest.raises(KeyError):
        with ai_guard():
            raise KeyError("a real bug stays a real bug")
