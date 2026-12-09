"""The report builder's calculations over the API (2026-12-09): the function
list, a formula tried on a few rows, and a calculation written from words —
the words' formula read like anything a person types."""
from __future__ import annotations

import json

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture


@pytest.mark.asyncio
async def test_the_builder_lists_functions_and_tries_a_formula(studio):
    o, b = studio.owner, studio.base
    fns = (await o.get(f"{b}/functions")).json()
    assert any(f["name"] == "IF" for f in fns["functions"]) and fns["operators"]
    ok = await o.post(f"{b}/formula/check", json={"record": "ab12.claims", "label": "Big",
                                                  "expression": 'IF([Approved payout amount] > 500, "Big", "Small")'})
    assert ok.status_code == 200, ok.text
    assert ok.json()["kind"] == "text" and set(ok.json()["sample"]) <= {"Big", "Small"}
    bad = await o.post(f"{b}/formula/check", json={"record": "ab12.claims", "expression": "[Payot] * 2"})
    assert bad.status_code == 422 and "There is no field" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_a_calculation_is_written_from_words(studio, monkeypatch):
    import services.llm_client as llm
    replies = iter([json.dumps({"label": "Payout with tax", "expression": "[Payot] * 1.2"}),          # a near miss is sent back
                    json.dumps({"label": "Payout with tax", "expression": "[Approved payout amount] * 1.2"})])
    monkeypatch.setattr(llm, "complete", lambda **k: next(replies))

    async def free(*a, **k):
        return None
    import services.credits as credits
    monkeypatch.setattr(credits, "gate", free)
    o, b = studio.owner, studio.base
    r = await o.post(f"{b}/formula/words", json={"record": "ab12.claims", "words": "the payout with 20% tax"})
    assert r.status_code == 200, r.text
    assert r.json()["expression"] == "[Approved payout amount] * 1.2" and r.json()["kind"] == "number"
