"""A local emulator of the three payment gateways Forge builds in — for the
end-to-end check of a generated app's payments, with no real account.

It answers the endpoints Forge and the app's runtime call, in the gateways'
documented shapes, at:

    http://127.0.0.1:6599/stripe/...           (Stripe's /v1 API)
    http://127.0.0.1:6599/razorpay/...         (Razorpay's /v1 API)
    http://127.0.0.1:6599/paypal/sandbox/...   (PayPal's sandbox API)
    http://127.0.0.1:6599/tamara/sandbox/...   (Tamara's sandbox API)

and serves stand-ins for each gateway's own page (Stripe Checkout, PayPal's
approval) where the tester presses "Pay" or "Cancel". Stripe's page takes
Stripe's test cards (4242 4242 4242 4242 pays, 4000 0000 0000 0002 is
declined, …); Tamara's declines its sandbox's decline number, 536422337. Paying signs a webhook
exactly as the gateway does — Stripe-Signature (HMAC over `t.body`),
X-Razorpay-Signature (HMAC of the body), PayPal's transmission headers
(verified by `verify-webhook-signature` here) — and sends it to every
endpoint registered for that gateway. `POST /razorpay/_checkout` plays
Razorpay's Checkout window: it captures a payment and answers with the
`razorpay_signature` the handler would get. Tamara's page approves or
declines an order; its notification carries `Authorization: Bearer <JWT>`,
HS256 with the notification token — `EMULATOR_TAMARA_NOTIFICATION_TOKEN`
(default "emulated-tamara-notification"), which the app's
TAMARA_NOTIFICATION_TOKEN must match.

Keys: any key works except one containing "bad" (answered 401).
State is in memory. Run:  .venv/bin/python scripts/payments_emulator.py
Point the platform at it with FORGE_PAYMENTS_EMULATOR and an app with
FORGE_PAY_EMULATOR. Never set either in production.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import json
import os
import threading
import time
import uuid
from typing import Any
from urllib.parse import parse_qs

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI(title="Forge payments emulator")
# The Checkout window's stand-in is called from the app's own page.
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
BASE = os.environ.get("EMULATOR_BASE", "http://127.0.0.1:6599")
# Ids never come round again, across restarts too, as a gateway's never do:
# counted from 1000, an id from before a restart named another subscription,
# and an app holding the old one read the new one into it.
_ids = itertools.count(int(time.time() * 1000))
S: dict[str, dict[str, Any]] = {"sessions": {}, "subs": {}, "prices": {}, "hooks": {}, "customers": {}, "setup_intents": {},
                                 "pms": {}, "pis": {}, "pi_keys": {}, "rz_orders": {}, "rz_payments": {},
                                 "rz_plans": {}, "rz_subs": {}, "pp_orders": {}, "pp_products": {}, "pp_plans": {}, "pp_subs": {},
                                 "sent": {}, "rz_keys": {}, "tm_orders": {}}
LOG: list[dict] = []


def nid(prefix: str) -> str:
    return f"{prefix}{next(_ids)}"


def now() -> int:
    return int(time.time())


def refused(request: Request) -> bool:
    auth = request.headers.get("authorization", "")
    try:
        if auth.startswith("Basic "):
            auth = base64.b64decode(auth[6:]).decode()
    except Exception:  # noqa: BLE001
        pass
    return "bad" in auth.lower()


def deny(gateway: str) -> JSONResponse:
    if gateway == "stripe":
        return JSONResponse({"error": {"message": "Invalid API Key provided", "type": "invalid_request_error"}}, 401)
    if gateway == "razorpay":
        return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}}, 401)
    return JSONResponse({"error": "invalid_client", "error_description": "Client Authentication failed"}, 401)


async def body_of(request: Request) -> dict:
    raw = (await request.body()).decode()
    if not raw:
        return {}
    if request.headers.get("content-type", "").startswith("application/json"):
        return json.loads(raw)
    flat = {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}
    return flat


def record(kind: str, **data: Any) -> None:
    LOG.append({"at": time.time(), "kind": kind, **data})


# ---------------------------------------------------------------- webhooks ---

def deliver(gateway: str, event: dict) -> None:
    """Send a signed event to every endpoint registered for `gateway` (after a beat, like a gateway)."""
    raw = json.dumps(event)

    def go() -> None:
        time.sleep(0.4)
        for hook in list(S["hooks"].values()):
            if hook["gateway"] != gateway:
                continue
            headers = {"content-type": "application/json"}
            if gateway == "stripe":
                t = now()
                sig = hmac.new(hook["secret"].encode(), f"{t}.{raw}".encode(), hashlib.sha256).hexdigest()
                headers["stripe-signature"] = f"t={t},v1={sig}"
            elif gateway == "razorpay":
                headers["x-razorpay-signature"] = hmac.new(hook["secret"].encode(), raw.encode(), hashlib.sha256).hexdigest()
                headers["x-razorpay-event-id"] = nid("evt_")
            elif gateway == "tamara":
                headers["authorization"] = f"Bearer {tamara_token()}"
            else:
                tid = nid("tx-")
                S["sent"][tid] = raw
                headers.update({"paypal-auth-algo": "SHA256withRSA", "paypal-cert-url": f"{BASE}/paypal/certs/CERT",
                                "paypal-transmission-id": tid, "paypal-transmission-sig": "emulated",
                                "paypal-transmission-time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            try:
                r = httpx.post(hook["url"], content=raw, headers=headers, timeout=20)
                record("webhook", gateway=gateway, url=hook["url"], type=event.get("type") or event.get("event") or event.get("event_type"),
                       status=r.status_code, answer=r.text[:200])
            except Exception as exc:  # noqa: BLE001
                record("webhook", gateway=gateway, url=hook["url"], error=str(exc))
    threading.Thread(target=go, daemon=True).start()


@app.post("/_hooks")
async def add_hook(request: Request):
    """For a test: register an endpoint by hand (Razorpay's dashboard step)."""
    b = await request.json()
    hid = nid("hook_")
    S["hooks"][hid] = {"gateway": b["gateway"], "url": b["url"], "secret": b["secret"]}
    return {"id": hid}


@app.get("/_log")
async def log():
    return {"log": LOG[-200:], "hooks": list(S["hooks"].values())}


# ------------------------------------------------------------------ Stripe ---

@app.get("/stripe/v1/account")
async def st_account(request: Request):
    if refused(request):
        return deny("stripe")
    return {"id": "acct_emulated", "country": "AE", "default_currency": "aed", "settings": {"dashboard": {"display_name": "Emulated Merchant LLC"}}}


@app.get("/stripe/v1/balance")
async def st_balance(request: Request):
    if refused(request):
        return deny("stripe")
    key = request.headers.get("authorization", "")
    return {"object": "balance", "livemode": "_live_" in key}


@app.post("/stripe/v1/webhook_endpoints")
async def st_hook(request: Request):
    if refused(request):
        return deny("stripe")
    raw = (await request.body()).decode()
    url = parse_qs(raw)["url"][0]
    hid, secret = nid("we_"), "whsec_" + hashlib.sha256(url.encode()).hexdigest()[:24]
    S["hooks"][hid] = {"gateway": "stripe", "url": url, "secret": secret}
    return {"id": hid, "url": url, "secret": secret, "status": "enabled"}


@app.post("/stripe/v1/webhook_endpoints/{hid}")
async def st_hook_move(hid: str, request: Request):
    b = await body_of(request)
    if hid not in S["hooks"]:
        return JSONResponse({"error": {"message": "No such webhook endpoint"}}, 404)
    S["hooks"][hid]["url"] = b.get("url", S["hooks"][hid]["url"])
    return {"id": hid, "url": S["hooks"][hid]["url"]}


@app.get("/stripe/v1/prices")
async def st_prices(request: Request):
    keys = [v for k, v in request.query_params.multi_items() if k.startswith("lookup_keys")]
    found = [p for p in S["prices"].values() if p["lookup_key"] in keys]
    return {"object": "list", "data": found}


@app.post("/stripe/v1/prices")
async def st_price(request: Request):
    b = await body_of(request)
    pid = nid("price_")
    S["prices"][pid] = {"id": pid, "lookup_key": b.get("lookup_key"), "unit_amount": int(b["unit_amount"]), "currency": b["currency"],
                        "interval": b.get("recurring[interval]"), "interval_count": int(b.get("recurring[interval_count]", 1))}
    return S["prices"][pid]


@app.post("/stripe/v1/checkout/sessions")
async def st_session(request: Request):
    if refused(request):
        return deny("stripe")
    b = await body_of(request)
    cs = nid("cs_test_")
    mode = b.get("mode", "payment")
    if mode == "subscription":
        if b.get("line_items[0][price]") not in S["prices"]:
            # As Stripe: an unknown price is the caller's error, named.
            return JSONResponse({"error": {"type": "invalid_request_error", "code": "resource_missing", "param": "line_items[0][price]",
                                           "message": f"No such price: '{b.get('line_items[0][price]')}'"}}, 400)
        price = S["prices"][b["line_items[0][price]"]]
        amount, currency = price["unit_amount"], price["currency"]
    elif mode == "setup":
        # As Stripe: a card saved for later charges nothing, and is kept under the customer given.
        amount, currency = 0, b.get("currency", "usd")
    else:
        amount = sum(int(v) * int(b.get(k.replace("[price_data][unit_amount]", "[quantity]"), 1))
                     for k, v in b.items() if k.endswith("[price_data][unit_amount]"))
        currency = next((v for k, v in b.items() if k.endswith("[price_data][currency]")), "usd")
    meta = {k[len("metadata["):-1]: v for k, v in b.items() if k.startswith("metadata[")}
    sub_meta = {k[len("subscription_data[metadata]["):-1]: v for k, v in b.items() if k.startswith("subscription_data[metadata][")}
    S["sessions"][cs] = {"id": cs, "object": "checkout.session", "mode": mode, "status": "open", "payment_status": "unpaid",
                         "amount_total": amount, "currency": currency, "metadata": meta, "client_reference_id": b.get("client_reference_id"),
                         "success_url": b["success_url"], "cancel_url": b["cancel_url"], "subscription": None, "payment_intent": None,
                         "price": b.get("line_items[0][price]"), "sub_meta": sub_meta,
                         "trial": int(b.get("subscription_data[trial_period_days]", 0) or 0), "url": f"{BASE}/stripe/pay/{cs}",
                         "customer": b.get("customer"), "setup_intent": None,
                         "setup_meta": {k[len("setup_intent_data[metadata]["):-1]: v for k, v in b.items() if k.startswith("setup_intent_data[metadata][")}}
    record("stripe.session", id=cs, mode=mode, amount=amount, currency=currency)
    return _session_view(S["sessions"][cs])


@app.post("/stripe/v1/checkout/sessions/{cs}/expire")
async def st_expire_session(cs: str):
    s = S["sessions"].get(cs)
    if not s:
        return JSONResponse({"error": {"message": "No such checkout.session"}}, 404)
    if s.get("status") != "open":
        return JSONResponse({"error": {"type": "invalid_request_error",
                                       "message": "Only Checkout Sessions with a status in [\"open\"] can be expired."}}, 400)
    s["status"] = "expired"
    return {k: v for k, v in s.items() if k not in ("price", "sub_meta", "trial")}


def _session_view(s: dict, expand: list[str] | None = None) -> dict:
    out = {k: v for k, v in s.items() if k not in ("price", "sub_meta", "trial", "setup_meta")}
    if out.get("setup_intent") and "setup_intent" in "".join(expand or []):
        si = dict(S["setup_intents"][out["setup_intent"]])
        if "setup_intent.payment_method" in (expand or []) and si.get("payment_method"):
            si["payment_method"] = _pm_view(si["payment_method"])
        out["setup_intent"] = si
    return out


@app.get("/stripe/v1/checkout/sessions/{cs}")
async def st_get_session(cs: str, request: Request):
    s = S["sessions"].get(cs)
    if not s:
        return JSONResponse({"error": {"message": "No such checkout.session"}}, 404)
    return _session_view(s, request.query_params.getlist("expand[]"))


# ---- A card kept to charge later: Customers, SetupIntents, PaymentMethods, off-session PaymentIntents ----

@app.post("/stripe/v1/customers")
async def st_customer(request: Request):
    if refused(request):
        return deny("stripe")
    b = await body_of(request)
    key = request.headers.get("idempotency-key")
    if key and key in S["pi_keys"]:
        return S["customers"][S["pi_keys"][key]]
    cid = nid("cus_")
    S["customers"][cid] = {"id": cid, "object": "customer", "email": b.get("email"), "name": b.get("name"),
                           "metadata": {k[len("metadata["):-1]: v for k, v in b.items() if k.startswith("metadata[")}}
    if key:
        S["pi_keys"][key] = cid
    return S["customers"][cid]


def _pm_view(pm_id: str) -> dict:
    return {k: v for k, v in S["pms"][pm_id].items() if k != "number"}


@app.get("/stripe/v1/setup_intents/{si}")
async def st_get_setup_intent(si: str, request: Request):
    if si not in S["setup_intents"]:
        return JSONResponse({"error": {"message": "No such setupintent"}}, 404)
    out = dict(S["setup_intents"][si])
    if "payment_method" in request.query_params.getlist("expand[]") and out.get("payment_method"):
        out["payment_method"] = _pm_view(out["payment_method"])
    return out


@app.get("/stripe/v1/payment_methods/{pm}")
async def st_get_pm(pm: str):
    if pm not in S["pms"]:
        return JSONResponse({"error": {"message": f"No such PaymentMethod: '{pm}'"}}, 404)
    return _pm_view(pm)


@app.post("/stripe/v1/payment_methods/{pm}/detach")
async def st_detach_pm(pm: str):
    if pm not in S["pms"] or not S["pms"][pm].get("customer"):
        return JSONResponse({"error": {"type": "invalid_request_error", "message": "The payment method is not attached to a customer."}}, 400)
    S["pms"][pm]["customer"] = None
    return _pm_view(pm)


#: Stripe's off-session test cards: saved, then every charge declined — or the bank wants the payer there.
TEST_CARDS_SAVE_THEN = {"4000000000000341": ("card_declined", "Your card was declined."),
                        "4000002760003184": ("authentication_required", "Your card was declined. This transaction requires authentication.")}


@app.post("/stripe/v1/payment_intents")
async def st_payment_intent(request: Request):
    if refused(request):
        return deny("stripe")
    b = await body_of(request)
    key = request.headers.get("idempotency-key")
    if key and key in S["pi_keys"] and S["pi_keys"][key] in S["pis"]:
        return S["pis"][S["pi_keys"][key]]
    pm = S["pms"].get(b.get("payment_method", ""))
    if not pm:
        return JSONResponse({"error": {"type": "invalid_request_error", "message": f"No such PaymentMethod: '{b.get('payment_method')}'"}}, 400)
    if pm.get("customer") != b.get("customer"):
        return JSONResponse({"error": {"type": "invalid_request_error",
                                       "message": "The provided PaymentMethod was previously used with a PaymentIntent without Customer attachment, "
                                                  "shared with a connected account without Customer attachment, or was detached from a Customer."}}, 400)
    pid = nid("pi_")
    meta = {k[len("metadata["):-1]: v for k, v in b.items() if k.startswith("metadata[")}
    pi = {"id": pid, "object": "payment_intent", "amount": int(b["amount"]), "amount_received": 0, "currency": b.get("currency", "usd"),
          "customer": b.get("customer"), "payment_method": pm["id"], "metadata": meta, "status": "requires_payment_method",
          "description": b.get("description")}
    S["pis"][pid] = pi
    if key:
        S["pi_keys"][key] = pid
    refusal = TEST_CARDS_SAVE_THEN.get(pm["number"])
    if refusal:
        code, message = refusal
        pi["last_payment_error"] = {"code": code, "message": message, **({"decline_code": "generic_decline"} if code == "card_declined" else {})}
        if code == "authentication_required":
            pi["status"] = "requires_payment_method"
        record("stripe.offsession_refused", id=pid, code=code)
        deliver("stripe", {"id": nid("evt_"), "type": "payment_intent.payment_failed", "data": {"object": pi}})
        return JSONResponse({"error": {"type": "card_error", "code": code, "message": message,
                                       **({"decline_code": "generic_decline"} if code == "card_declined" else {}),
                                       "payment_intent": {"id": pid, "status": pi["status"]}}}, 402)
    pi["status"], pi["amount_received"] = "succeeded", pi["amount"]
    record("stripe.offsession_paid", id=pid, amount=pi["amount"])
    deliver("stripe", {"id": nid("evt_"), "type": "payment_intent.succeeded", "data": {"object": pi}})
    return pi


@app.get("/stripe/v1/payment_intents/{pid}")
async def st_get_payment_intent(pid: str):
    if pid not in S["pis"]:
        return JSONResponse({"error": {"message": f"No such payment_intent: '{pid}'"}}, 404)
    return S["pis"][pid]


def _sub_view(sid: str) -> dict:
    return S["subs"][sid]


# A subscription the gateway does not know (another account's, or from before
# a restart here): each gateway's own answer.
def st_no_sub(sid: str) -> JSONResponse:
    return JSONResponse({"error": {"type": "invalid_request_error", "code": "resource_missing", "param": "id",
                                   "message": f"No such subscription: '{sid}'"}}, 404)


def rz_no_sub() -> JSONResponse:
    return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": "The id provided does not exist"}}, 400)


def pp_no_sub() -> JSONResponse:
    return JSONResponse({"name": "RESOURCE_NOT_FOUND", "message": "The specified resource does not exist.",
                         "details": [{"issue": "INVALID_RESOURCE_ID", "description": "Requested resource ID was not found."}]}, 404)


@app.get("/stripe/v1/subscriptions/{sid}")
async def st_get_sub(sid: str):
    if sid not in S["subs"]:
        return st_no_sub(sid)
    return _sub_view(sid)


@app.post("/stripe/v1/subscriptions/{sid}")
async def st_update_sub(sid: str, request: Request):
    b = await body_of(request)
    if sid not in S["subs"]:
        return st_no_sub(sid)
    sub = S["subs"][sid]
    if sub["status"] == "canceled":
        # As Stripe: a canceled subscription can no longer be changed.
        return JSONResponse({"error": {"type": "invalid_request_error",
                                       "message": "A canceled subscription can only update its cancellation_details and metadata."}}, 400)
    if b.get("cancel_at_period_end") == "true":
        sub["cancel_at_period_end"] = True
    deliver("stripe", {"id": nid("evt_"), "type": "customer.subscription.updated", "data": {"object": sub}})
    return sub


@app.delete("/stripe/v1/subscriptions/{sid}")
async def st_delete_sub(sid: str):
    if sid not in S["subs"]:
        return st_no_sub(sid)
    sub = S["subs"][sid]
    if sub["status"] == "canceled":
        return JSONResponse({"error": {"type": "invalid_request_error", "message": "This subscription has already been canceled."}}, 400)
    # As Stripe: ended now, and it says when (`ended_at`, `canceled_at`).
    sub["status"], sub["canceled_at"], sub["ended_at"] = "canceled", now(), now()
    deliver("stripe", {"id": nid("evt_"), "type": "customer.subscription.deleted", "data": {"object": sub}})
    return sub


@app.post("/stripe/v1/refunds")
async def st_refund(request: Request):
    b = await body_of(request)
    return {"id": nid("re_"), "status": "succeeded", "payment_intent": b.get("payment_intent")}


@app.post("/stripe/v1/billing_portal/sessions")
async def st_portal(request: Request):
    b = await body_of(request)
    return {"url": f"{BASE}/stripe/portal?return={b.get('return_url', '')}"}


#: Stripe's own test cards (docs.stripe.com/testing): these succeed ...
TEST_CARDS_OK = {"4242424242424242": "Visa", "4000056655665556": "Visa (debit)", "5555555555554444": "Mastercard",
                 "2223003122003222": "Mastercard (2-series)", "378282246310005": "American Express", "6011111111111117": "Discover"}
#: ... and these are declined, with Stripe's words. The session stays open, as on Stripe, so the payer can try another card.
TEST_CARDS_DECLINED = {"4000000000000002": "Your card was declined.", "4000000000009995": "Your card has insufficient funds.",
                       "4000000000009987": "Your card was declined.", "4000000000000069": "Your card has expired.",
                       "4000000000000127": "Your card's security code is incorrect.", "4000000000000119": "An error occurred while processing your card. Try again in a little bit."}


def card_problem(form: dict) -> str | None:
    """What Stripe's test mode says about the card typed, or None when it is paid. No card typed: paid (the older checks)."""
    number = "".join(ch for ch in str(form.get("card") or "") if ch.isdigit())
    if not number:
        return None
    if number in TEST_CARDS_DECLINED:
        return TEST_CARDS_DECLINED[number]
    if number not in TEST_CARDS_OK:
        return "Your card number is invalid. In test mode, use a test card such as 4242 4242 4242 4242."
    exp = "".join(ch for ch in str(form.get("exp") or "") if ch.isdigit())
    if len(exp) not in (4, 6) or not 1 <= int(exp[:2]) <= 12:
        return "Your card's expiration date is incomplete."
    year = int(exp[2:]) + (2000 if len(exp) == 4 else 0)
    if (year, int(exp[:2])) < time.gmtime()[:2]:
        return "Your card's expiration year is in the past."
    if len("".join(ch for ch in str(form.get("cvc") or "") if ch.isdigit())) < 3:
        return "Your card's security code is incomplete."
    return None


def st_page_html(cs: str, error: str = "", form: dict | None = None) -> str:
    s = S["sessions"][cs]
    form = form or {}
    what = ("Save a card to be charged later" if s["mode"] == "setup"
            else f"{s['amount_total'] / 100:.2f} {s['currency'].upper()}" + (" / subscription" if s["mode"] == "subscription" else ""))
    err = f'<p id="error" role="alert" style="color:#b42318">{error}</p>' if error else ""
    field = 'style="display:block;width:100%;padding:10px;margin:4px 0 12px;font-size:15px;box-sizing:border-box"'
    return f"""<html><body style="font-family:sans-serif;max-width:420px;margin:60px auto" data-emulator="stripe">
      <h2>Stripe Checkout (emulated, test mode)</h2><p data-amount>{what}</p>
      <form method="post" action="/stripe/pay/{cs}">
        <label>Card number<input name="card" id="card" inputmode="numeric" autocomplete="cc-number" placeholder="4242 4242 4242 4242" value="{form.get('card', '')}" {field}></label>
        <label>Expiry (MM/YY)<input name="exp" id="exp" placeholder="12/34" value="{form.get('exp', '')}" {field}></label>
        <label>CVC<input name="cvc" id="cvc" placeholder="123" value="{form.get('cvc', '')}" {field}></label>
        {err}
        <button name="outcome" value="paid" id="pay">Pay</button>
        <button name="outcome" value="cancel" id="cancel">Cancel</button></form>
      <p style="color:#666;font-size:13px">Test cards: 4242 4242 4242 4242 pays; 4000 0000 0000 0002 is declined; 4000 0000 0000 9995 has insufficient funds. Saved for later: 4000 0000 0000 0341 is then declined, 4000 0027 6000 3184 then needs the payer. Any future expiry, any CVC.</p>
      </body></html>"""


@app.get("/stripe/pay/{cs}", response_class=HTMLResponse)
async def st_page(cs: str):
    return st_page_html(cs)


@app.post("/stripe/pay/{cs}")
async def st_pay(cs: str, request: Request):
    form = await body_of(request)
    s = S["sessions"][cs]
    if form.get("outcome") != "paid":
        # As Stripe: leaving the page leaves the session open (it expires a day later).
        return RedirectResponse(s["cancel_url"], 303)
    if s.get("status") != "open":
        return JSONResponse({"error": {"message": "This Checkout Session is no longer active."}}, 400)
    problem = None if "".join(ch for ch in str(form.get("card") or "") if ch.isdigit()) in TEST_CARDS_SAVE_THEN else card_problem(form)
    if problem:
        # As Stripe Checkout: the payer stays on the page, told why, and the session stays open.
        record("stripe.declined", id=cs, reason=problem)
        return HTMLResponse(st_page_html(cs, problem, {k: form.get(k, "") for k in ("card", "exp", "cvc")}), 402)
    if s["mode"] == "setup":
        # The card is kept under the session's customer; nothing is charged.
        number = "".join(ch for ch in str(form.get("card") or "") if ch.isdigit()) or "4242424242424242"
        brand = {"4": "visa", "5": "mastercard", "2": "mastercard", "3": "amex", "6": "discover"}.get(number[:1], "visa")
        exp = "".join(ch for ch in str(form.get("exp") or "") if ch.isdigit()) or "1234"
        pm_id, si_id = nid("pm_"), nid("seti_")
        S["pms"][pm_id] = {"id": pm_id, "object": "payment_method", "type": "card", "customer": s.get("customer"), "number": number,
                           "card": {"brand": brand, "last4": number[-4:], "exp_month": int(exp[:2]),
                                    "exp_year": int(exp[2:]) + (2000 if len(exp) == 4 else 0)}}
        S["setup_intents"][si_id] = {"id": si_id, "object": "setup_intent", "status": "succeeded", "customer": s.get("customer"),
                                     "payment_method": pm_id, "metadata": s.get("setup_meta") or {}}
        s["status"], s["payment_status"], s["setup_intent"] = "complete", "no_payment_required", si_id
        deliver("stripe", {"id": nid("evt_"), "type": "checkout.session.completed", "data": {"object": _session_view(s)}})
        record("stripe.saved", id=cs, pm=pm_id)
        return RedirectResponse(s["success_url"], 303)
    s["status"], s["payment_status"] = "complete", "paid"
    if s["mode"] == "subscription":
        sid = nid("sub_")
        start = now()
        trial = s["trial"]
        price = S["prices"][s["price"]]
        days = {"day": 1, "week": 7, "month": 30, "year": 365}[price["interval"]] * price["interval_count"]
        S["subs"][sid] = {"id": sid, "object": "subscription", "status": "trialing" if trial else "active", "customer": nid("cus_"),
                          "cancel_at_period_end": False, "metadata": s["sub_meta"], "price": price["id"],
                          "items": {"data": [{"current_period_end": start + (trial or days) * 86400}]},
                          "current_period_end": start + (trial or days) * 86400}
        s["subscription"] = sid
        deliver("stripe", {"id": nid("evt_"), "type": "checkout.session.completed",
                           "data": {"object": {k: v for k, v in s.items() if k not in ("price", "sub_meta", "trial")}}})
        deliver("stripe", {"id": nid("evt_"), "type": "invoice.paid", "data": {"object": {"id": nid("in_"), "subscription": sid,
                                                                                            "subscription_details": {"metadata": s["sub_meta"]}}}})
    else:
        s["payment_intent"] = nid("pi_")
        deliver("stripe", {"id": nid("evt_"), "type": "checkout.session.completed",
                           "data": {"object": {k: v for k, v in s.items() if k not in ("price", "sub_meta", "trial")}}})
    record("stripe.paid", id=cs)
    return RedirectResponse(s["success_url"], 303)


@app.post("/_stripe/renew/{sid}")
async def st_renew(sid: str, failed: int = 0):
    """For a test: the next period is charged (or fails)."""
    sub = S["subs"][sid]
    if failed:
        sub["status"] = "past_due"
        deliver("stripe", {"id": nid("evt_"), "type": "invoice.payment_failed", "data": {"object": {"subscription": sid}}})
    else:
        sub["current_period_end"] += 30 * 86400
        sub["items"]["data"][0]["current_period_end"] = sub["current_period_end"]
        sub["status"] = "active"
        deliver("stripe", {"id": nid("evt_"), "type": "invoice.paid", "data": {"object": {"subscription": sid}}})
    return sub


# ---------------------------------------------------------------- Razorpay ---

def _rz_key_secret(request: Request) -> tuple[str, str]:
    raw = base64.b64decode(request.headers.get("authorization", "Basic Og==")[6:]).decode()
    key_id, _, secret = raw.partition(":")
    return key_id, secret


@app.middleware("http")
async def _rz_remember_keys(request: Request, call_next):
    # Razorpay knows each key id's secret; the emulator learns it from the
    # app's own server calls, so its Checkout window can sign as Razorpay does
    # without the secret ever reaching a browser.
    if request.url.path.startswith("/razorpay/v1/") and request.headers.get("authorization", "").startswith("Basic "):
        key_id, secret = _rz_key_secret(request)
        if key_id and secret:
            S["rz_keys"][key_id] = secret
    return await call_next(request)


#: Razorpay's Checkout window, for a browser: `new Razorpay(options).open()`
#: shows the order or subscription with Pay and Cancel; Pay answers the
#: handler with what Razorpay's own window would (`/razorpay/_checkout`).
CHECKOUT_JS = """
(function () {
  var BASE = %s;
  function Razorpay(o) { this.o = o; this.h = {}; }
  Razorpay.prototype.on = function (e, f) { this.h[e] = f; };
  Razorpay.prototype.open = function () {
    var o = this.o, self = this, box = document.createElement("div");
    box.setAttribute("data-emulated-razorpay", "1");
    box.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:99999";
    box.innerHTML = '<div style="background:#fff;padding:24px;border-radius:12px;font:14px system-ui;min-width:260px">' +
      '<h2 style="margin:0 0 8px">Razorpay (emulated)</h2><p style="margin:0 0 16px">' +
      (o.subscription_id ? "Subscription " + o.subscription_id : "Order " + o.order_id + " · " + o.amount + " " + o.currency) + '</p>' +
      '<button data-pay style="margin-right:8px">Pay</button><button data-fail style="margin-right:8px">Fail</button><button data-cancel>Cancel</button></div>';
    document.body.appendChild(box);
    box.querySelector("[data-cancel]").onclick = function () { box.remove(); o.modal && o.modal.ondismiss && o.modal.ondismiss(); };
    box.querySelector("[data-fail]").onclick = function () {
      self.h["payment.failed"] && self.h["payment.failed"]({ error: { description: "The bank declined this payment (emulated)." } });
    };
    box.querySelector("[data-pay]").onclick = function () {
      fetch(BASE + "/razorpay/_checkout", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: o.key, order_id: o.order_id, subscription_id: o.subscription_id }) })
        .then(function (r) { return r.json(); }).then(function (res) { box.remove(); o.handler && o.handler(res); });
    };
  };
  window.Razorpay = Razorpay;
})();
"""


@app.get("/razorpay/checkout.js")
async def rz_checkout_js():
    return Response(CHECKOUT_JS % json.dumps(BASE), media_type="application/javascript")


@app.get("/razorpay/v1/orders")
async def rz_orders(request: Request):
    if refused(request):
        return deny("razorpay")
    return {"entity": "collection", "count": 0, "items": []}


@app.post("/razorpay/v1/orders")
async def rz_order(request: Request):
    if refused(request):
        return deny("razorpay")
    b = await request.json()
    extra = set(b) - {"amount", "currency", "receipt", "notes", "partial_payment", "first_payment_min_amount"}
    if extra:
        return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": f"{', '.join(extra)} is/are not required and should not be sent"}}, 400)
    oid = nid("order_")
    S["rz_orders"][oid] = {"id": oid, "entity": "order", "amount": b["amount"], "amount_paid": 0, "currency": b["currency"],
                           "receipt": b.get("receipt"), "status": "created", "notes": b.get("notes", {})}
    record("razorpay.order", id=oid, amount=b["amount"])
    return S["rz_orders"][oid]


@app.get("/razorpay/v1/orders/{oid}")
async def rz_get_order(oid: str):
    return S["rz_orders"][oid]


@app.get("/razorpay/v1/orders/{oid}/payments")
async def rz_order_payments(oid: str):
    return {"items": [p for p in S["rz_payments"].values() if p.get("order_id") == oid]}


@app.get("/razorpay/v1/payments/{pid}")
async def rz_payment(pid: str):
    return S["rz_payments"][pid]


@app.post("/razorpay/v1/payments/{pid}/capture")
async def rz_capture(pid: str):
    S["rz_payments"][pid]["status"] = "captured"
    return S["rz_payments"][pid]


@app.post("/razorpay/v1/payments/{pid}/refund")
async def rz_refund(pid: str):
    return {"id": nid("rfnd_"), "status": "processed", "payment_id": pid}


@app.post("/razorpay/_checkout")
async def rz_checkout(request: Request):
    """Razorpay's Checkout window: the payer pays an order (or authorises a subscription)."""
    b = await request.json()
    # A test hands the secret; the browser's window hands only the key id.
    secret = b.get("key_secret") or S["rz_keys"].get(str(b.get("key") or ""), "")
    if not secret:
        return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": "unknown key"}}, 400)
    pid = nid("pay_")
    if b.get("order_id"):
        order = S["rz_orders"][b["order_id"]]
        S["rz_payments"][pid] = {"id": pid, "entity": "payment", "order_id": order["id"], "amount": order["amount"],
                                 "currency": order["currency"], "status": "authorized", "notes": order["notes"]}
        order["status"], order["amount_paid"] = "paid", order["amount"]
        sig = hmac.new(secret.encode(), f"{order['id']}|{pid}".encode(), hashlib.sha256).hexdigest()
        deliver("razorpay", {"event": "payment.captured", "payload": {"payment": {"entity": {**S["rz_payments"][pid], "status": "captured"}}}})
        return {"razorpay_payment_id": pid, "razorpay_order_id": order["id"], "razorpay_signature": sig}
    sub = S["rz_subs"][b["subscription_id"]]
    sub["status"] = "active"
    sub["current_end"] = now() + 30 * 86400
    sig = hmac.new(secret.encode(), f"{pid}|{sub['id']}".encode(), hashlib.sha256).hexdigest()
    deliver("razorpay", {"event": "subscription.activated", "payload": {"subscription": {"entity": sub}}})
    return {"razorpay_payment_id": pid, "razorpay_subscription_id": sub["id"], "razorpay_signature": sig}


@app.post("/razorpay/v1/plans")
async def rz_plan(request: Request):
    b = await request.json()
    if b.get("period") == "daily" and int(b.get("interval", 1)) < 7:
        return JSONResponse({"error": {"description": "interval must be at least 7 for daily plans"}}, 400)
    pid = nid("plan_")
    S["rz_plans"][pid] = {"id": pid, **b}
    return S["rz_plans"][pid]


@app.post("/razorpay/v1/subscriptions")
async def rz_sub(request: Request):
    b = await request.json()
    if b.get("plan_id") not in S.get("rz_plans", {}):
        return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": "The id provided does not exist", "field": "plan_id"}}, 400)
    sid = nid("sub_")
    S["rz_subs"][sid] = {"id": sid, "entity": "subscription", "plan_id": b["plan_id"], "status": "created", "notes": b.get("notes", {}),
                         "total_count": b["total_count"], "short_url": f"{BASE}/razorpay/hosted/{sid}", "current_end": None}
    return S["rz_subs"][sid]


@app.get("/razorpay/v1/subscriptions/{sid}")
async def rz_get_sub(sid: str):
    if sid not in S["rz_subs"]:
        return rz_no_sub()
    return S["rz_subs"][sid]


@app.post("/razorpay/v1/subscriptions/{sid}/cancel")
async def rz_cancel(sid: str, request: Request):
    b = await request.json()
    if sid not in S["rz_subs"]:
        return rz_no_sub()
    if S["rz_subs"][sid]["status"] in ("cancelled", "completed", "expired"):
        return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR",
                                       "description": "Subscription is not cancellable in cancelled status."}}, 400)
    if not b.get("cancel_at_cycle_end"):
        S["rz_subs"][sid]["status"], S["rz_subs"][sid]["ended_at"] = "cancelled", now()
    deliver("razorpay", {"event": "subscription.cancelled" if not b.get("cancel_at_cycle_end") else "subscription.updated",
                         "payload": {"subscription": {"entity": S["rz_subs"][sid]}}})
    return S["rz_subs"][sid]


# ------------------------------------------------------------------ PayPal ---

@app.post("/paypal/{env}/v1/oauth2/token")
@app.post("/paypal/v1/oauth2/token")
async def pp_token(request: Request, env: str = "live"):
    if refused(request):
        return deny("paypal")
    return {"access_token": "EMULATED", "token_type": "Bearer", "app_id": "APP-EMULATED", "expires_in": 32400}


@app.post("/paypal/{env}/v1/notifications/webhooks")
async def pp_hook(env: str, request: Request):
    b = await request.json()
    hid = nid("WH-")
    S["hooks"][hid] = {"gateway": "paypal", "url": b["url"], "secret": hid}
    return JSONResponse({"id": hid, "url": b["url"]}, 201)


@app.post("/paypal/{env}/v1/notifications/verify-webhook-signature")
async def pp_verify(env: str, request: Request):
    raw = (await request.body()).decode()
    body = json.loads(raw)
    sent = S["sent"].get(body.get("transmission_id"))
    ok = sent is not None and json.loads(sent) == body.get("webhook_event") and body.get("webhook_id") in S["hooks"]
    return {"verification_status": "SUCCESS" if ok else "FAILURE"}


@app.post("/paypal/{env}/v2/checkout/orders")
async def pp_order(env: str, request: Request):
    b = await request.json()
    oid = nid("ORDER")
    ctx = b.get("payment_source", {}).get("paypal", {}).get("experience_context", {})
    S["pp_orders"][oid] = {"id": oid, "status": "PAYER_ACTION_REQUIRED", "purchase_units": b["purchase_units"], "ctx": ctx}
    return JSONResponse({"id": oid, "status": "PAYER_ACTION_REQUIRED",
                         "links": [{"rel": "payer-action", "href": f"{BASE}/paypal/approve/{oid}"}]}, 200)


@app.get("/paypal/approve/{oid}", response_class=HTMLResponse)
async def pp_page(oid: str):
    return f"""<html><body style="font-family:sans-serif;max-width:420px;margin:60px auto" data-emulator="paypal">
      <h2>PayPal (emulated sandbox)</h2><form method="post" action="/paypal/approve/{oid}">
      <button name="outcome" value="approve" id="approve">Approve</button><button name="outcome" value="cancel" id="cancel">Cancel</button></form></body></html>"""


@app.post("/paypal/approve/{oid}")
async def pp_approve(oid: str, request: Request):
    form = await body_of(request)
    if oid in S["pp_orders"]:
        o = S["pp_orders"][oid]
        if form.get("outcome") != "approve":
            return RedirectResponse(o["ctx"]["cancel_url"], 303)
        o["status"] = "APPROVED"
        sep = "&" if "?" in o["ctx"]["return_url"] else "?"
        return RedirectResponse(f"{o['ctx']['return_url']}{sep}token={oid}&PayerID=PAYER1", 303)
    sub = S["pp_subs"][oid]
    if form.get("outcome") != "approve":
        return RedirectResponse(sub["ctx"]["cancel_url"], 303)
    sub["status"] = "ACTIVE"
    sub["billing_info"] = {"next_billing_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() + 30 * 86400))}
    deliver("paypal", {"id": nid("WH-EVT-"), "event_type": "BILLING.SUBSCRIPTION.ACTIVATED", "resource": {"id": oid, "custom_id": sub["custom_id"]}})
    sep = "&" if "?" in sub["ctx"]["return_url"] else "?"
    return RedirectResponse(f"{sub['ctx']['return_url']}{sep}subscription_id={oid}&ba_token=BA1", 303)


@app.post("/paypal/{env}/v2/checkout/orders/{oid}/capture")
async def pp_capture(env: str, oid: str):
    o = S["pp_orders"][oid]
    if o["status"] == "COMPLETED":
        return JSONResponse({"name": "UNPROCESSABLE_ENTITY", "details": [{"issue": "ORDER_ALREADY_CAPTURED"}]}, 422)
    if o["status"] != "APPROVED":
        return JSONResponse({"name": "UNPROCESSABLE_ENTITY", "details": [{"issue": "ORDER_NOT_APPROVED"}]}, 422)
    o["status"] = "COMPLETED"
    unit = o["purchase_units"][0]
    cap = {"id": nid("CAP"), "status": "COMPLETED", "amount": unit["amount"], "custom_id": unit.get("custom_id"),
           "supplementary_data": {"related_ids": {"order_id": oid}}}
    unit["payments"] = {"captures": [cap]}
    record("paypal.capture", id=oid, capture=cap["id"], amount=unit["amount"])
    deliver("paypal", {"id": nid("WH-EVT-"), "event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": cap})
    return JSONResponse({"id": oid, "status": "COMPLETED", "purchase_units": [unit]}, 201)


def _pp_capture(cid: str) -> dict | None:
    for o in S["pp_orders"].values():
        for cap in (o["purchase_units"][0].get("payments") or {}).get("captures") or []:
            if cap["id"] == cid:
                return cap
    return None


@app.get("/paypal/{env}/v2/payments/captures/{cid}")
async def pp_get_capture(env: str, cid: str):
    cap = _pp_capture(cid)
    return cap if cap else JSONResponse({"name": "RESOURCE_NOT_FOUND"}, 404)


@app.post("/paypal/{env}/v2/payments/captures/{cid}/refund")
async def pp_refund(env: str, cid: str, request: Request):
    """As PayPal: no amount refunds what is left; an amount is in the capture's currency and no more than is left."""
    cap = _pp_capture(cid)
    if not cap:
        return JSONResponse({"name": "RESOURCE_NOT_FOUND"}, 404)
    b = await body_of(request)
    paid = round(float(cap["amount"]["value"]) * 100)
    done = cap.setdefault("refunded_minor", 0)
    want = round(float(b["amount"]["value"]) * 100) if b.get("amount") else paid - done
    if b.get("amount") and b["amount"].get("currency_code") != cap["amount"]["currency_code"]:
        return JSONResponse({"name": "UNPROCESSABLE_ENTITY", "details": [{"issue": "CURRENCY_MISMATCH"}]}, 422)
    if want <= 0 or done + want > paid:
        return JSONResponse({"name": "UNPROCESSABLE_ENTITY", "details": [{"issue": "REFUND_AMOUNT_EXCEEDED"}]}, 422)
    cap["refunded_minor"] = done + want
    record("paypal.refund", id=cid, amount=want, of=paid)
    return JSONResponse({"id": nid("RF"), "status": "COMPLETED", "amount": {"value": f"{want / 100:.2f}", "currency_code": cap["amount"]["currency_code"]}}, 201)


@app.get("/paypal/{env}/v2/checkout/orders/{oid}")
async def pp_get_order(env: str, oid: str):
    o = S["pp_orders"][oid]
    return {"id": oid, "status": o["status"], "purchase_units": o["purchase_units"]}


@app.post("/paypal/{env}/v1/catalogs/products")
async def pp_product(env: str, request: Request):
    b = await request.json()
    pid = nid("PROD-")
    S["pp_products"][pid] = {"id": pid, **b}
    return JSONResponse(S["pp_products"][pid], 201)


@app.post("/paypal/{env}/v1/billing/plans")
async def pp_plan(env: str, request: Request):
    b = await request.json()
    pid = nid("P-")
    S["pp_plans"][pid] = {"id": pid, **b}
    return JSONResponse(S["pp_plans"][pid], 201)


@app.post("/paypal/{env}/v1/billing/subscriptions")
async def pp_sub(env: str, request: Request):
    b = await request.json()
    if b.get("plan_id") not in S["pp_plans"]:
        return JSONResponse({"name": "RESOURCE_NOT_FOUND", "message": "The specified resource does not exist.",
                             "details": [{"field": "/plan_id", "issue": "INVALID_RESOURCE_ID", "description": "Requested resource ID was not found."}]}, 404)
    sid = nid("I-")
    S["pp_subs"][sid] = {"id": sid, "status": "APPROVAL_PENDING", "plan_id": b["plan_id"], "custom_id": b.get("custom_id"),
                         "ctx": b.get("application_context", {})}
    return JSONResponse({"id": sid, "status": "APPROVAL_PENDING", "links": [{"rel": "approve", "href": f"{BASE}/paypal/approve/{sid}"}]}, 201)


@app.get("/paypal/{env}/v1/billing/subscriptions/{sid}")
async def pp_get_sub(env: str, sid: str):
    if sid not in S["pp_subs"]:
        return pp_no_sub()
    s = S["pp_subs"][sid]
    return {k: v for k, v in s.items() if k != "ctx"}


@app.post("/paypal/{env}/v1/billing/subscriptions/{sid}/cancel")
async def pp_cancel(env: str, sid: str):
    if sid not in S["pp_subs"]:
        return pp_no_sub()
    if S["pp_subs"][sid]["status"] in ("CANCELLED", "EXPIRED"):
        return JSONResponse({"name": "UNPROCESSABLE_ENTITY", "details": [{"issue": "SUBSCRIPTION_STATUS_INVALID",
                             "description": "Invalid subscription status for cancel action."}]}, 422)
    S["pp_subs"][sid]["status"] = "CANCELLED"
    # As PayPal: a cancelled subscription has no next billing time.
    S["pp_subs"][sid].get("billing_info", {}).pop("next_billing_time", None)
    deliver("paypal", {"id": nid("WH-EVT-"), "event_type": "BILLING.SUBSCRIPTION.CANCELLED",
                       "resource": {"id": sid, "custom_id": S["pp_subs"][sid]["custom_id"]}})
    return Response(status_code=204)


# ------------------------------------------------------------------ Tamara ---

TAMARA_NOTIFY = os.environ.get("EMULATOR_TAMARA_NOTIFICATION_TOKEN", "emulated-tamara-notification")
TAMARA_CURRENCIES = {"SAR": "SA", "AED": "AE", "KWD": "KW", "BHD": "BH", "OMR": "OM"}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def tamara_token() -> str:
    """Tamara's notification token: a JWT, HS256, claims with no part of the body."""
    head = _b64(json.dumps({"typ": "JWT", "alg": "HS256"}).encode())
    body = _b64(json.dumps({"iss": "Tamara", "iat": now(), "exp": now() + 900}).encode())
    sig = _b64(hmac.new(TAMARA_NOTIFY.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


def tm_deny() -> JSONResponse:
    return JSONResponse({"message": "Invalid credentials"}, 401)


def tm_money(amount: float, currency: str) -> dict:
    return {"amount": round(amount, 3 if currency in ("KWD", "BHD", "OMR") else 2), "currency": currency}


def tm_view(oid: str) -> dict:
    o = S["tm_orders"][oid]
    cur = o["currency"]
    return {"order_id": oid, "order_reference_id": o["ref"], "order_number": o["ref"], "status": o["status"],
            "payment_type": "PAY_BY_INSTALMENTS", "total_amount": tm_money(o["total"], cur),
            "captured_amount": tm_money(o["captured"], cur), "refunded_amount": tm_money(o["refunded"], cur),
            "canceled_amount": tm_money(0, cur), "consumer": o["consumer"],
            "transactions": {"captures": [{"capture_id": c} for c in o["captures"]], "refunds": o["refunds"], "cancels": []}}


def tm_conflict(oid: str, new_state: str) -> JSONResponse:
    return JSONResponse({"message": "Not allowed", "errors": [{"error_code": "transition_not_allowed",
                         "data": {"order_id": oid, "old_state": S["tm_orders"][oid]["status"], "new_state": new_state}}]}, 409)


def tm_event(oid: str, event_type: str, data: Any = None) -> None:
    o = S["tm_orders"][oid]
    deliver("tamara", {"order_id": oid, "order_reference_id": o["ref"], "order_number": o["ref"], "event_type": event_type,
                       "data": data if data is not None else []})


@app.post("/tamara/{env}/checkout")
@app.post("/tamara/checkout")
async def tm_checkout(request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    b = await request.json()
    total = b.get("total_amount") or {}
    cur = str(total.get("currency") or "")
    consumer = b.get("consumer") or {}
    errors = []
    if not isinstance(total.get("amount"), (int, float)) or total["amount"] < 0.1:
        errors.append("total_amount is invalid")
    if cur not in TAMARA_CURRENCIES or b.get("country_code") != TAMARA_CURRENCIES.get(cur):
        errors.append("not_supported_country_currency")
    if not consumer.get("phone_number") or not consumer.get("first_name") or not consumer.get("last_name"):
        errors.append("consumer is incomplete")
    for f in ("order_reference_id", "items", "merchant_url", "shipping_amount", "tax_amount", "description", "locale"):
        if not b.get(f) and b.get(f) != 0:
            errors.append(f"{f} is required")
    if errors:
        return JSONResponse({"message": "Invalid request", "errors": [{"error_code": e} for e in errors]}, 400)
    oid = str(uuid.uuid4())
    S["tm_orders"][oid] = {"ref": str(b["order_reference_id"]), "status": "new", "total": float(total["amount"]), "currency": cur,
                           "captured": 0.0, "refunded": 0.0, "captures": [], "refunds": [], "urls": b["merchant_url"],
                           "consumer": consumer}
    record("tamara.checkout", id=oid, amount=total["amount"], currency=cur)
    return {"order_id": oid, "checkout_id": str(uuid.uuid4()), "checkout_url": f"{BASE}/tamara/pay/{oid}", "status": "new"}


#: Tamara's sandbox declines this Saudi mobile number (its test-data page); any other 5xxxxxxxx is approved.
TAMARA_DECLINE_PHONE = "536422337"


@app.get("/tamara/pay/{oid}", response_class=HTMLResponse)
async def tm_page(oid: str):
    o = S["tm_orders"][oid]
    phone = str((o.get("consumer") or {}).get("phone_number") or "")
    return f"""<html><body style="font-family:sans-serif;max-width:420px;margin:60px auto" data-emulator="tamara">
      <h2>Tamara (emulated sandbox)</h2><p data-amount>{o['total']} {o['currency']} — pay in instalments</p>
      <p>Mobile: <b data-phone>{phone}</b> (the sandbox declines {TAMARA_DECLINE_PHONE})</p>
      <form method="post" action="/tamara/pay/{oid}">
        <button name="action" value="approve" id="approve">Approve</button>
        <button name="action" value="decline" id="decline">Decline</button>
        <button name="action" value="cancel" id="cancel">Cancel</button></form></body></html>"""


@app.post("/tamara/pay/{oid}")
async def tm_decide(oid: str, request: Request):
    o = S["tm_orders"][oid]
    action = (await body_of(request)).get("action")
    digits = "".join(ch for ch in str((o.get("consumer") or {}).get("phone_number") or "") if ch.isdigit())
    if action == "approve" and digits.endswith(TAMARA_DECLINE_PHONE):
        action = "decline"
    if action == "approve" and o["status"] == "new":
        o["status"] = "approved"
        tm_event(oid, "order_approved")
        return RedirectResponse(o["urls"]["success"], 303)
    if action == "decline" and o["status"] == "new":
        o["status"] = "declined"
        tm_event(oid, "order_declined", {"declined_reason": "Emulated decline", "declined_code": "emulated", "decline_type": "soft"})
        return RedirectResponse(o["urls"]["failure"], 303)
    return RedirectResponse(o["urls"]["cancel"], 303)


@app.get("/tamara/{env}/orders/{oid}")
@app.get("/tamara/orders/{oid}")
async def tm_order(oid: str, request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    if oid not in S["tm_orders"]:
        return JSONResponse({"message": "Order not found"}, 404)
    return tm_view(oid)


@app.post("/tamara/{env}/orders/{oid}/authorise")
@app.post("/tamara/orders/{oid}/authorise")
async def tm_authorise(oid: str, request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    if oid not in S["tm_orders"]:
        return JSONResponse({"message": "Order not found"}, 404)
    o = S["tm_orders"][oid]
    if o["status"] != "approved":
        return tm_conflict(oid, "authorised")
    o["status"] = "authorised"
    tm_event(oid, "order_authorised")
    return {"order_id": oid, "status": "authorised", "auto_captured": False, "capture_id": "",
            "authorized_amount": tm_money(o["total"], o["currency"])}


@app.post("/tamara/{env}/payments/capture")
@app.post("/tamara/payments/capture")
async def tm_capture(request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    b = await request.json()
    oid = str(b.get("order_id") or "")
    if oid not in S["tm_orders"]:
        return JSONResponse({"message": "order_id is mandatory"}, 400)
    o = S["tm_orders"][oid]
    if not (b.get("shipping_info") or {}).get("shipped_at") or not (b.get("shipping_info") or {}).get("shipping_company"):
        return JSONResponse({"message": "shipping_info is required"}, 400)
    if o["status"] != "authorised":
        return tm_conflict(oid, "fully_captured")
    amount = float((b.get("total_amount") or {}).get("amount") or 0)
    if amount <= 0 or amount > o["total"]:
        return tm_conflict(oid, "fully_captured")
    cid = str(uuid.uuid4())
    o["captured"] += amount
    o["captures"].append(cid)
    o["status"] = "fully_captured" if o["captured"] >= o["total"] else "partially_captured"
    record("tamara.capture", id=oid, amount=amount)
    tm_event(oid, "order_captured", {"capture_id": cid, "captured_amount": tm_money(amount, o["currency"])})
    return {"capture_id": cid, "order_id": oid, "status": o["status"], "captured_amount": tm_money(amount, o["currency"])}


@app.post("/tamara/{env}/payments/simplified-refund/{oid}")
@app.post("/tamara/payments/simplified-refund/{oid}")
async def tm_refund(oid: str, request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    if oid not in S["tm_orders"]:
        return JSONResponse({"message": "Order not found"}, 404)
    o = S["tm_orders"][oid]
    b = await request.json()
    amount = float((b.get("total_amount") or {}).get("amount") or 0)
    if not b.get("comment"):
        return JSONResponse({"message": "comment is required"}, 400)
    if amount <= 0 or amount > round(o["captured"] - o["refunded"], 3) + 1e-9:
        return JSONResponse({"message": "refund_amount_greater_than_remaining_captured_amount"}, 400)
    rid = str(uuid.uuid4())
    o["refunded"] += amount
    o["refunds"].append({"refund_id": rid, "merchant_refund_id": b.get("merchant_refund_id")})
    o["status"] = "fully_refunded" if o["refunded"] >= o["captured"] - 1e-9 else "partially_refunded"
    record("tamara.refund", id=oid, amount=amount)
    tm_event(oid, "order_refunded", {"refund_id": rid, "capture_id": o["captures"][0] if o["captures"] else "",
                                     "refunded_amount": tm_money(amount, o["currency"]), "comment": b["comment"]})
    return {"order_id": oid, "comment": b["comment"], "refund_id": rid, "capture_id": o["captures"][0] if o["captures"] else "",
            "status": o["status"], "refunded_amount": tm_money(amount, o["currency"])}


@app.post("/tamara/{env}/webhooks")
@app.post("/tamara/webhooks")
async def tm_hook(request: Request, env: str = "live"):
    if refused(request):
        return tm_deny()
    b = await request.json()
    if not str(b.get("url") or "").startswith(("http://", "https://")):
        return JSONResponse({"message": "url is invalid"}, 400)
    wid = str(uuid.uuid4())
    S["hooks"][wid] = {"gateway": "tamara", "url": b["url"], "secret": TAMARA_NOTIFY}
    return {"merchant_id": "emulated-merchant", "webhook_id": wid, "url": b["url"], "events": b.get("events", []), "headers": {}}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("EMULATOR_PORT", "6599")), log_level="warning")
