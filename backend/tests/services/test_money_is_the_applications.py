"""Money is shown in one currency, the application's, decided once.

Claimsdesk showed US$628 on one page, £1,130 on the next and "GBP 125.50" on
a third (2026-11-06). `product.currency` was in the contract and nobody was
asked to set it, so `src/lib/money.ts` said USD by default; the kit — not
allowed to import it — wrote `formatMoney(amount, currency = 'GBP')`; and
each page picked one of the two or wrote its own.
"""
from __future__ import annotations

from services.blueprint.component_kit import findings, kit_prompts
from services.blueprint.executors import NODE_TASKS
from services.blueprint.ui_engineer import _static_findings, foreign_money


def test_the_application_model_decides_it():
    t = NODE_TASKS["application_model"]
    assert "On `currency` — DECIDE IT" in t and "ISO 4217" in t
    assert "never let a later choice of example data decide it" in t


def test_a_currency_written_into_code_is_found():
    assert foreign_money("export function m(a: number, c: string = 'GBP') {}") == ["GBP"]
    assert foreign_money("<span>£{total}</span>") == ["£"]
    assert foreign_money("`€${amount}`") == ["€"]


def test_the_applications_own_currency_is_not():
    assert foreign_money('new Intl.NumberFormat("en-GB", { style: "currency", currency: CURRENCY })') == []
    assert foreign_money('const tag = "ABC"; const rank = "API";') == []


def test_a_page_that_writes_one_is_sent_back():
    hits = [f for f in _static_findings("", '"use client";\nconst s = `£${x}`;') if "currency" in f]
    assert hits and "CURRENCY" in hits[0]


def test_a_drawn_page_is_held_to_its_drawing_instead():
    assert not [f for f in _static_findings("", '"use client";\nconst s = "£4,200";', exact=True)
                if "currency" in f]


def test_the_kit_is_told_the_currency_and_may_import_it():
    _, user = kit_prompts({"application": {"name": "x"}, "designSystem": {}, "pages": [],
                           "product": {"currency": "AUD"}})
    assert "MONEY IS IN AUD" in user and '`CURRENCY` from "@/lib/money"' in user


def test_a_kit_that_writes_one_is_sent_back():
    out = findings({}, [{"file": "format.ts", "code": "export const f = (a: number, c = 'GBP') => a;"}])
    assert any("writes the currency `GBP` itself" in f for f in out)
