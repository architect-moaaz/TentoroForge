"""Tamara, the fourth gateway: buy now, pay later in Saudi Arabia, the UAE,
Kuwait, Bahrain and Oman. One-time payments only, so an app that sells plans
needs a gateway that holds them too; its keys reach each side by name (sandbox
keys to previews and the test version, live keys to production, with the side
in TAMARA_ENV); its webhook is registered by Forge at publish; and the build's
agents are told it is offered only where a step names it."""
from __future__ import annotations

import json
import types
import uuid

import httpx
import pytest

from services.blueprint.service import BlueprintService
from services.payments import app_payments as AP
from services.payments import providers as P
from services.payments import webhooks as W


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-secret-for-payment-gateways-0123")
    monkeypatch.delenv("FORGE_PAYMENTS_EMULATOR", raising=False)


def _svc(tmp_path, currency: str = "SAR") -> BlueprintService:
    svc = BlueprintService.create(output_dir=tmp_path, app_id="a", name="App", domain="d", description="Licensing fees.")
    svc.doc.setdefault("product", {})["currency"] = currency
    svc.validate()
    svc.save()
    return BlueprintService.load(output_dir=tmp_path)


def _row(provider: str, *, currencies=("SAR",), test=None, live=None, home=None, coverage="both"):
    from services.payments.gateways import seal
    gid = uuid.uuid4()
    r = types.SimpleNamespace(id=gid, provider=provider, label=provider.title(), coverage=coverage, home_country=home,
                              currencies=list(currencies), deleted_at=None, checks={}, is_default=False)
    r.test_ct = r.test_iv = r.live_ct = r.live_iv = None
    if test:
        r.test_ct, r.test_iv = seal(gid, "test", test)
    if live:
        r.live_ct, r.live_iv = seal(gid, "live", live)
    return r


TAMARA_TEST = {"api_token": "tamara-sandbox-token", "notification_token": "tamara-sandbox-notify"}
TAMARA_LIVE = {"api_token": "tamara-live-token", "notification_token": "tamara-live-notify"}


def test_tamara_is_one_time_payments_in_gulf_currencies():
    t = P.provider("tamara")
    assert t.currencies == ("SAR", "AED", "KWD", "BHD", "OMR") and t.subscriptions is False and t.webhooks == "auto"
    assert all(p.subscriptions for pid, p in P.PROVIDERS.items() if pid != "tamara")
    # The notification token is optional: without it, payments are confirmed on the payer's return and re-checked hourly.
    assert P.clean_keys("tamara", P.TEST, {"api_token": "only-this"})["api_token"] == "only-this"
    with pytest.raises(P.KeyProblem) as exc:
        P.clean_keys("tamara", P.TEST, {"notification_token": "only-this"})
    assert "api token" in str(exc.value)


def test_a_tamara_token_is_a_whole_jwt(tmp_path):
    # Tamara's sandbox API token is a signed JWT of about 600 characters; a 300-character cap refused it.
    jwt = "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiJ9." + "e" * 220 + "." + "s" * 349
    assert len(jwt) > 600
    assert P.clean_keys("tamara", P.TEST, {"api_token": jwt})["api_token"] == jwt
    with pytest.raises(P.KeyProblem):
        P.clean_keys("tamara", P.TEST, {"api_token": jwt[:300] + " " + jwt[300:]})
    with pytest.raises(P.KeyProblem):
        P.clean_keys("stripe", P.TEST, {"secret_key": "sk_test_" + "x" * 400, "publishable_key": "pk_test_x"})


def test_plans_need_a_gateway_that_holds_them(tmp_path):
    svc = _svc(tmp_path)
    plans = [{"name": "Premium", "interval": "month", "prices": {"SAR": 49}}]
    with pytest.raises(AP.ChoiceError) as exc:
        AP.choose(svc, gateways=[_row("tamara", currencies=["SAR", "AED"])], needed=True, models=["subscription"], plans=plans)
    assert "Tamara takes one-time payments only" in str(exc.value) and "Stripe" in str(exc.value)
    AP.choose(BlueprintService.load(output_dir=tmp_path),
              gateways=[_row("stripe", currencies=["SAR", "USD"]), _row("tamara", currencies=["SAR"])],
              needed=True, models=["subscription", "one_time"], plans=plans)
    p = BlueprintService.load(output_dir=tmp_path).doc["payments"]
    assert [g["provider"] for g in p["gateways"]] == ["stripe", "tamara"] and p["plans"][0]["name"] == "Premium"


def test_tamara_alone_takes_one_time_payments(tmp_path):
    AP.choose(_svc(tmp_path), gateways=[_row("tamara", currencies=["SAR", "AED"])], needed=True, models=["one_time"])
    doc = BlueprintService.load(output_dir=tmp_path).doc
    assert doc["payments"]["gateways"][0]["provider"] == "tamara"
    row = next(r for r in doc["integrations"] if r.get("serves") == "take_payment")
    assert row["provider"] == "tamara" and row["inbound"]["signingSecretRef"] == "TAMARA_NOTIFICATION_TOKEN"


def test_sandbox_keys_for_previews_live_keys_for_production(tmp_path):
    svc = _svc(tmp_path)
    tamara = _row("tamara", currencies=["SAR"], test=TAMARA_TEST, live=TAMARA_LIVE)
    AP.choose(svc, gateways=[tamara], needed=True, models=["one_time"])
    doc = BlueprintService.load(output_dir=tmp_path).doc
    local = AP.env_for_side(doc, [tamara], "local")
    assert (local["TAMARA_API_TOKEN"], local["TAMARA_NOTIFICATION_TOKEN"], local["TAMARA_ENV"]) == \
        ("tamara-sandbox-token", "tamara-sandbox-notify", "sandbox")
    # A webhook registered for the side carries no secret of its own: the notification token stays.
    test = AP.env_for_side(doc, [tamara], "test", webhooks={"tamara": "some-webhook-id"})
    assert test["TAMARA_NOTIFICATION_TOKEN"] == "tamara-sandbox-notify"
    prod = AP.env_for_side(doc, [tamara], "production")
    assert (prod["TAMARA_API_TOKEN"], prod["TAMARA_ENV"]) == ("tamara-live-token", "live")
    assert "sandbox" not in json.dumps({k: v for k, v in prod.items() if k != "TAMARA_ENV"}), "a sandbox key never reaches production"
    stripe_only = AP.env_for_side(doc, [], "local")
    assert stripe_only["TAMARA_API_TOKEN"] is None and stripe_only["TAMARA_ENV"] is None, "a gateway not there leaves nothing behind"
    from services.deploy.environments import TEST_NEVER
    assert {"TAMARA_API_TOKEN", "TAMARA_NOTIFICATION_TOKEN"} <= set(TEST_NEVER)


def test_the_build_is_told_tamara_is_offered_where_a_step_names_it(tmp_path):
    AP.choose(_svc(tmp_path), gateways=[_row("stripe", currencies=["SAR", "USD"]), _row("tamara", currencies=["SAR"])],
              needed=True, models=["one_time"])
    wf = AP.agent_note(BlueprintService.load(output_dir=tmp_path).doc, "workflows")
    assert 'provider: "tamara"' in wf and "customerPhone" in wf and "its own choice" in wf
    AP.choose(BlueprintService.load(output_dir=tmp_path), gateways=[_row("stripe", currencies=["SAR"])], needed=True, models=["one_time"])
    assert "tamara" not in AP.agent_note(BlueprintService.load(output_dir=tmp_path).doc, "workflows")


@pytest.mark.asyncio
async def test_forge_registers_the_apps_webhook_with_tamara(monkeypatch):
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"webhook_id": f"wh-{len(sent)}", "url": json.loads(request.content)["url"]})
    monkeypatch.setattr(W, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    hook = types.SimpleNamespace(id=uuid.uuid4(), provider_ref=None, url="", status="manual", detail="", secret_ct=None, secret_iv=None)
    await W._tamara(hook, TAMARA_TEST, "https://app-test.vercel.app/api/webhooks/tamara", P.TEST)
    (req,) = sent
    body = json.loads(req.content)
    assert req.url == "https://api-sandbox.tamara.co/webhooks" and req.method == "POST"
    assert req.headers["authorization"] == "Bearer tamara-sandbox-token"
    assert body["type"] == "order" and "order_approved" in body["events"] and body["url"].endswith("/api/webhooks/tamara")
    assert (hook.provider_ref, hook.status) == ("wh-1", "registered")
    assert hook.secret_ct is None, "Tamara's webhook has no secret of its own to keep"
    await W._tamara(hook, TAMARA_TEST, "https://app-test.vercel.app/api/webhooks/tamara", P.TEST)
    assert len(sent) == 1, "registered once; the same address again is not sent again"
    await W._tamara(hook, TAMARA_LIVE, "https://app.example.com/api/webhooks/tamara", P.LIVE)
    assert sent[-1].url == "https://api.tamara.co/webhooks" and hook.provider_ref == "wh-2"
    assert "old address is still registered" in hook.detail, "a moved address says what is left at Tamara"


@pytest.mark.asyncio
async def test_a_refused_registration_says_tamaras_words(monkeypatch):
    monkeypatch.setattr(W, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(400, json={"message": "url must be https"}))))
    hook = types.SimpleNamespace(id=uuid.uuid4(), provider_ref=None, url="", status="manual", detail="", secret_ct=None, secret_iv=None)
    with pytest.raises(RuntimeError) as exc:
        await W._tamara(hook, TAMARA_TEST, "http://localhost/api/webhooks/tamara", P.TEST)
    assert "Tamara answered 400: url must be https" in str(exc.value)


@pytest.mark.asyncio
async def test_without_a_notification_token_nothing_is_registered(monkeypatch):
    sent: list[httpx.Request] = []
    monkeypatch.setattr(W, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: (sent.append(r), httpx.Response(200, json={"webhook_id": "wh-1"}))[1])))
    hook = types.SimpleNamespace(id=uuid.uuid4(), provider_ref=None, url="", status="manual", detail="", secret_ct=None, secret_iv=None)
    url = "https://app-test.vercel.app/api/webhooks/tamara"
    await W._tamara(hook, {"api_token": "tamara-sandbox-token"}, url, P.TEST)
    assert sent == [], "nothing Tamara sends could be checked, so no address is registered"
    assert (hook.status, hook.url) == ("off", url) and "every hour" in hook.detail
    await W._tamara(hook, TAMARA_TEST, url, P.TEST)
    assert len(sent) == 1 and (hook.status, hook.provider_ref) == ("registered", "wh-1"), "the token added later registers it at the next publish"


def test_without_a_notification_token_the_side_carries_none(tmp_path):
    svc = _svc(tmp_path, currency="AED")
    tamara = _row("tamara", currencies=["AED"], test={"api_token": "tamara-sandbox-token"})
    AP.choose(svc, gateways=[tamara], needed=True, models=["one_time"])
    env = AP.env_for_side(BlueprintService.load(output_dir=tmp_path).doc, [tamara], "test")
    assert (env["TAMARA_API_TOKEN"], env["TAMARA_NOTIFICATION_TOKEN"], env["TAMARA_ENV"]) == ("tamara-sandbox-token", None, "sandbox")
